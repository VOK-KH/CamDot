package com.camdot.tools

import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.concurrent.Executors

/** One drama the user starred or started. [episode] 0 means there is nothing to continue. */
data class WatchEntry(
    val id: String,
    val title: String,
    val cover: String = "",
    val total: Int = 0,
    val favorite: Boolean = false,
    val episode: Int = 0,
    val position: Long = 0,
    val duration: Long = 0,
    val at: Long = 0,
) {
    val percent: Int get() = if (duration > 0) (position * 100 / duration).toInt().coerceIn(0, 100) else 0
}

/** Favourites and where the user stopped watching, kept in [file]. Use it from the UI thread. */
class WatchLibrary(private val file: File) {
    private val rows = LinkedHashMap<String, WatchEntry>()
    private val disk = Executors.newSingleThreadExecutor()
    private var changedAt = 0L // Only grows, so the newest change always sorts first.

    init {
        val saved = runCatching { JSONArray(file.readText()) }.getOrNull() ?: JSONArray()
        for (index in 0 until saved.length()) {
            val row = saved.optJSONObject(index)?.let(::read) ?: continue
            rows[row.id] = row
            changedAt = maxOf(changedAt, row.at)
        }
    }

    fun entry(id: String): WatchEntry? = rows[id]

    /** Started dramas, the last one watched first. */
    fun continuing(): List<WatchEntry> = rows.values.filter { it.episode > 0 }.sortedByDescending { it.at }

    /** Starred dramas, the newest star first. */
    fun favorites(): List<WatchEntry> = rows.values.filter { it.favorite }.reversed()

    /** Star or unstar; returns whether it is a favourite now. */
    fun toggleFavorite(series: HongguoCatalog.SeriesInfo): Boolean {
        val row = about(series)
        rows.remove(row.id) // Goes back in at the end: the newest star.
        put(row.copy(favorite = !row.favorite))
        return !row.favorite
    }

    fun removeFavorite(id: String) = change(id) { it.copy(favorite = false) }

    fun forget(id: String) = change(id) { it.copy(episode = 0, position = 0, duration = 0) }

    /** Keep name and picture current: the site's picture links can change. */
    fun refresh(series: HongguoCatalog.SeriesInfo) {
        if (series.id in rows && series.episodes.isNotEmpty()) put(about(series))
    }

    /** Remember the place in [episode]. Near its end, the next episode is the place to continue. */
    fun watched(
        series: HongguoCatalog.SeriesInfo,
        episode: HongguoCatalog.Episode,
        position: Long,
        duration: Long,
    ) {
        val finished = duration > 0 && position >= duration - END_MS
        if (!finished && position < START_MS && entry(series.id)?.episode != episode.index) return
        val row = about(series).copy(at = maxOf(System.currentTimeMillis(), changedAt + 1))
        changedAt = row.at
        val next = series.after(episode)
        put(
            when {
                !finished -> row.copy(episode = episode.index, position = position, duration = duration)
                next != null -> row.copy(episode = next.index, position = 0, duration = 0)
                else -> row.copy(episode = 0, position = 0, duration = 0)
            },
        )
    }

    private fun about(series: HongguoCatalog.SeriesInfo): WatchEntry =
        (rows[series.id] ?: WatchEntry(series.id, series.title)).let {
            it.copy(title = series.title, cover = series.cover.ifBlank { it.cover }, total = series.total)
        }

    private fun change(id: String, edit: (WatchEntry) -> WatchEntry) {
        rows[id]?.let { put(edit(it)) }
    }

    private fun put(row: WatchEntry) {
        if (row == rows[row.id]) return
        if (row.favorite || row.episode > 0) rows[row.id] = row else rows.remove(row.id)
        continuing().drop(HISTORY).forEach {
            if (it.favorite) rows[it.id] = it.copy(episode = 0, position = 0, duration = 0) else rows.remove(it.id)
        }
        val text = JSONArray(rows.values.map(::write)).toString()
        disk.execute {
            val draft = File(file.path + ".tmp")
            runCatching {
                draft.writeText(text)
                Files.move(draft.toPath(), file.toPath(), StandardCopyOption.REPLACE_EXISTING)
            }.onFailure { Log.w("CamDot", "the watch list was not saved") }
        }
    }

    private fun write(row: WatchEntry) = JSONObject()
        .put("id", row.id).put("title", row.title).put("cover", row.cover).put("total", row.total)
        .put("favorite", row.favorite).put("episode", row.episode)
        .put("position", row.position).put("duration", row.duration).put("at", row.at)

    private fun read(json: JSONObject): WatchEntry? {
        val id = json.optString("id").ifEmpty { return null }
        return WatchEntry(
            id = id,
            title = json.optString("title").ifBlank { id },
            cover = json.optString("cover"),
            total = json.optInt("total"),
            favorite = json.optBoolean("favorite"),
            episode = json.optInt("episode"),
            position = json.optLong("position"),
            duration = json.optLong("duration"),
            at = json.optLong("at"),
        )
    }

    private companion object {
        const val START_MS = 3_000L // Opening an episode by mistake is not watching it.
        const val END_MS = 5_000L
        const val HISTORY = 50
    }
}
