package com.camdot.tools.engine

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Handler
import android.os.Looper
import android.util.Log
import java.io.File
import java.util.UUID
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * The download queue: keeps the list, runs a few transfers at once, and remembers the list
 * across restarts. Screens read [items] and listen for changes; they never touch a transfer.
 */
object DownloadEngine {
    fun interface Listener {
        fun onDownloadsChanged()
    }

    private const val TAG = "CamDotEngine"
    private const val NOTIFY_MS = 300L

    private lateinit var app: Context
    private lateinit var media: MediaEngine
    lateinit var settings: EngineSettings
        private set

    private val lock = Any()
    private val rows = LinkedHashMap<String, DownloadItem>()
    private val stops = HashMap<String, AtomicBoolean>() // One for each transfer still running.
    private val workers = Executors.newCachedThreadPool()
    private val disk = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<Listener>()
    private val notifying = AtomicBoolean(false)
    private var ready = false

    fun init(context: Context) = synchronized(lock) {
        if (ready) return@synchronized
        app = context.applicationContext
        media = MediaEngine(app)
        settings = EngineSettings(app)
        val saved = runCatching { listFile().readText() }.getOrDefault("")
        for (item in DownloadItem.listFromJson(saved)) rows[item.id] = item
        ready = true
        watchNetwork()
    }

    // --- The list -------------------------------------------------------------------

    fun items(): List<DownloadItem> = synchronized(lock) { rows.values.toList() }

    fun addListener(listener: Listener) = listeners.add(listener)

    fun removeListener(listener: Listener) = listeners.remove(listener)

    /** Look behind a link. Slow: never call it on the UI thread. */
    fun probe(url: String): List<Found> = media.probe(url)

    /** Queue what is not in the list yet, newest batch on top; returns how many were new. */
    fun add(found: List<Found>, quality: String): Int {
        val fresh = synchronized(lock) {
            val known = rows.values.mapTo(HashSet()) { it.url to it.quality }
            val added = found.filter { known.add(it.url to quality) }.map {
                DownloadItem(
                    id = UUID.randomUUID().toString(), url = it.url, title = it.title,
                    quality = quality, thumb = it.thumb, uploader = it.uploader, duration = it.duration,
                )
            }
            val old = rows.values.toList()
            rows.clear()
            (added + old).forEach { rows[it.id] = it }
            added.size
        }
        if (fresh > 0) changed()
        return fresh
    }

    fun pause(id: String) = stopRows(Status.PAUSED) { it.id == id }

    fun pauseAll() = stopRows(Status.PAUSED) { true }

    fun resume(id: String) = queue { it.id == id && it.status != Status.DONE }

    /** Fetch a finished one once more; the saved file is left alone. */
    fun again(id: String) = queue { it.id == id }

    fun resumeAll() = queue { it.status == Status.PAUSED }

    fun retryFailed() = queue { it.status == Status.FAILED }

    /** Take rows off the list; a saved file stays unless [deleteFiles]. */
    fun remove(ids: Collection<String>, deleteFiles: Boolean = false) {
        val gone = synchronized(lock) {
            ids.forEach { stops[it]?.set(true) }
            ids.mapNotNull { rows.remove(it) }
        }
        if (gone.isEmpty()) return
        changed()
        disk.execute {
            for (item in gone) {
                if (deleteFiles && item.file.isNotEmpty()) MediaFiles.delete(app, item.file)
                // A transfer that is still letting go cleans up after itself.
                if (synchronized(lock) { item.id !in stops }) folder(item.id).deleteRecursively()
            }
        }
    }

    fun clearDone() = remove(items().filter { it.status == Status.DONE }.map { it.id })

    /** Start whatever is waiting. Call it when the app opens, or a setting or the network changes. */
    fun wake() {
        if (!networkAllowed()) stopRows(Status.QUEUED) { it.status == Status.RUNNING }
        pump()
        notifyListeners()
    }

    /** Downloads are in line, but there is no connection they may use. */
    val waitingForNetwork: Boolean
        get() = !networkAllowed() && items().any { it.status == Status.QUEUED }

    // --- Running transfers -----------------------------------------------------------

    private fun stopRows(next: Status, match: (DownloadItem) -> Boolean) {
        val touched = synchronized(lock) {
            val hit = rows.values.filter { it.active && match(it) }
            for (item in hit) {
                stops[item.id]?.set(true)
                rows[item.id] = item.copy(status = next, speed = 0, eta = 0, joining = false)
            }
            hit.isNotEmpty()
        }
        if (touched) changed()
    }

    private fun queue(match: (DownloadItem) -> Boolean) {
        val touched = synchronized(lock) {
            val hit = rows.values.filter { !it.active && match(it) }
            hit.forEach { rows[it.id] = it.copy(status = Status.QUEUED, error = "") }
            hit.isNotEmpty()
        }
        if (touched) changed()
    }

    private fun pump() {
        if (!networkAllowed()) return
        val started = synchronized(lock) {
            // A row paused and resumed quickly still has its old worker: wait for that one.
            val next = rows.values.filter { it.status == Status.QUEUED && it.id !in stops }
                .take((settings.parallel - stops.size).coerceAtLeast(0))
            next.map { item ->
                rows[item.id] = item.copy(status = Status.RUNNING, error = "")
                item to AtomicBoolean(false).also { stops[item.id] = it }
            }
        }
        if (started.isEmpty()) return
        DownloadService.start(app)
        for ((item, stop) in started) workers.execute { run(item, stop) }
        notifyListeners()
    }

    private fun run(item: DownloadItem, stop: AtomicBoolean) {
        val folder = folder(item.id)
        try {
            if (!folder.isDirectory && !folder.mkdirs()) {
                throw EngineException("No room on this phone to start the download.")
            }
            val watcher = object : Watcher {
                override fun progress(done: Long, total: Long, speed: Long, eta: Long): Boolean {
                    update(item.id, stop) { it.copy(done = done, total = total, speed = speed, eta = eta.toInt()) }
                    return stop.get()
                }
            }
            val fetched = media.fetch(item, folder, watcher) ?: return
            update(item.id, stop) { it.copy(joining = true, speed = 0, eta = 0) }
            save()
            val whole = try {
                MediaFiles.assemble(app, fetched.files, folder)
            } catch (error: Exception) {
                // Keeping unusable data would make every retry fail the same way.
                folder.deleteRecursively()
                throw error
            }
            if (stop.get()) return
            val title = item.title.takeUnless { it.isBlank() || it == item.url } ?: fetched.title
            val saved = MediaFiles.publish(app, whole, title)
            val kept = update(item.id, stop) {
                it.copy(
                    status = Status.DONE, title = title.ifBlank { it.title }, joining = false,
                    done = saved.size, total = saved.size, height = fetched.height,
                    file = saved.uri, mime = saved.mime, savedAt = System.currentTimeMillis(),
                )
            }
            if (kept) folder.deleteRecursively() else MediaFiles.delete(app, saved.uri)
        } catch (error: Exception) {
            Log.w(TAG, "download failed: ${error.javaClass.simpleName}")
            val message = (error as? EngineException)?.message ?: "Something went wrong. Press Retry."
            // No connection is not the site's fault: wait for it instead of giving up.
            val offline = !networkAllowed()
            update(item.id, stop) {
                it.copy(
                    status = if (offline) Status.QUEUED else Status.FAILED,
                    error = if (offline) "" else message, joining = false, speed = 0, eta = 0,
                )
            }
        } finally {
            val removed = synchronized(lock) {
                stops.remove(item.id)
                item.id !in rows
            }
            if (removed) folder.deleteRecursively()
            changed()
        }
    }

    /** Change a row for the worker holding [stop]; false when it was stopped or removed meanwhile. */
    private fun update(id: String, stop: AtomicBoolean, change: (DownloadItem) -> DownloadItem): Boolean {
        synchronized(lock) {
            val current = rows[id]
            if (current == null || stop.get()) return false
            rows[id] = change(current)
        }
        notifyListeners()
        return true
    }

    // --- Saving, telling, network ------------------------------------------------------

    private fun changed() {
        save()
        pump()
        notifyListeners()
    }

    private fun save() {
        disk.execute {
            val draft = File(listFile().path + ".tmp")
            runCatching {
                draft.writeText(DownloadItem.listToJson(items()))
                check(draft.renameTo(listFile()))
            }.onFailure { Log.w(TAG, "the download list was not saved") }
        }
    }

    /** Progress arrives far faster than a screen can draw, so tell listeners a few times a second. */
    private fun notifyListeners() {
        if (!notifying.compareAndSet(false, true)) return
        main.postDelayed({
            notifying.set(false)
            listeners.forEach { it.onDownloadsChanged() }
        }, NOTIFY_MS)
    }

    private fun listFile() = File(app.filesDir, "downloads.json")

    private fun folder(id: String) = File(app.getExternalFilesDir(null) ?: app.filesDir, "parts/$id")

    private fun networkAllowed(): Boolean {
        val manager = app.getSystemService(ConnectivityManager::class.java)
        val now = manager.getNetworkCapabilities(manager.activeNetwork) ?: return false
        return !settings.wifiOnly || now.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
    }

    private fun watchNetwork() {
        app.getSystemService(ConnectivityManager::class.java)
            .registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
                private var free: Boolean? = null

                override fun onCapabilitiesChanged(network: Network, now: NetworkCapabilities) {
                    val unmetered = now.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
                    if (unmetered == free) return
                    free = unmetered
                    main.post { wake() }
                }

                override fun onLost(network: Network) {
                    free = null
                    main.post { wake() }
                }
            })
    }
}

/** The choices on the Settings screen that the queue follows. */
class EngineSettings(context: Context) {
    private val prefs = context.getSharedPreferences("camdot_settings", Context.MODE_PRIVATE)

    var parallel: Int
        get() = prefs.getInt("parallel", 2).coerceIn(PARALLEL)
        set(value) = prefs.edit().putInt("parallel", value).apply()

    var wifiOnly: Boolean
        get() = prefs.getBoolean("wifi_only", false)
        set(value) = prefs.edit().putBoolean("wifi_only", value).apply()

    /** Not about downloads: the player goes on to the next episode by itself. */
    var autoNext: Boolean
        get() = prefs.getBoolean("auto_next", true)
        set(value) = prefs.edit().putBoolean("auto_next", value).apply()

    var quality: String
        get() = prefs.getString("quality", null)?.takeIf { it in Quality.ALL } ?: Quality.BEST
        set(value) = prefs.edit().putString("quality", value).apply()

    companion object {
        val PARALLEL = 1..5
    }
}
