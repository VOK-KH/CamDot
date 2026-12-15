package com.camdot.tools

import android.app.DownloadManager
import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/**
 * Resolves a pasted movie link to a video file and saves it with [DownloadManager]
 * under Movies/CamDot.
 */
class MovieDownloader(context: Context) {
    private val app = context.applicationContext
    private val manager = app.getSystemService(DownloadManager::class.java)
    private val io = Executors.newSingleThreadExecutor()
    private val localPrefs = app.getSharedPreferences("camdot_local_downloads", Context.MODE_PRIVATE)

    fun startKnown(mediaUrl: String, title: String, referer: String, onDone: (StartResult) -> Unit) {
        io.execute {
            val result = runCatching { enqueueKnown(mediaUrl, title, referer) }.getOrElse { error ->
                StartResult.Failed(
                    when (error) {
                        is BadUrlException -> Fail.BAD_URL
                        is NoVideoException -> Fail.NO_VIDEO
                        else -> Fail.NETWORK
                    },
                )
            }
            android.os.Handler(android.os.Looper.getMainLooper()).post { onDone(result) }
        }
    }

    fun start(rawUrl: String, onDone: (StartResult) -> Unit) {
        io.execute {
            val result = runCatching { enqueue(rawUrl.trim()) }.getOrElse { error ->
                StartResult.Failed(
                    when (error) {
                        is BadUrlException -> Fail.BAD_URL
                        is NoVideoException -> Fail.NO_VIDEO
                        else -> Fail.NETWORK
                    },
                )
            }
            android.os.Handler(android.os.Looper.getMainLooper()).post { onDone(result) }
        }
    }

    fun snapshot(ids: List<Long>): List<DownloadRow> {
        if (ids.isEmpty()) return emptyList()
        val rows = mutableListOf<DownloadRow>()
        val query = DownloadManager.Query().setFilterById(*ids.toLongArray())
        manager.query(query)?.use { cursor ->
            val idCol = cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_ID)
            val titleCol = cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_TITLE)
            val statusCol = cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS)
            val soFarCol = cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_BYTES_DOWNLOADED_SO_FAR)
            val totalCol = cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_TOTAL_SIZE_BYTES)
            while (cursor.moveToNext()) {
                val id = cursor.getLong(idCol)
                val total = cursor.getLong(totalCol)
                val soFar = cursor.getLong(soFarCol)
                val progress = if (total > 0) ((soFar * 100) / total).toInt().coerceIn(0, 100) else 0
                rows += DownloadRow(
                    id = id,
                    title = cursor.getString(titleCol).orEmpty().ifBlank { "Movie" },
                    status = cursor.getInt(statusCol),
                    progress = progress,
                    knownSize = total > 0,
                )
            }
        }
        val order = ids.withIndex().associate { it.value to it.index }
        val known = rows.map { it.id }.toSet()
        for (saved in localRows()) {
            if (saved.id in order && saved.id !in known) rows += saved
        }
        return rows.sortedBy { order[it.id] ?: Int.MAX_VALUE }
    }

    private fun enqueueKnown(mediaUrl: String, title: String, referer: String): StartResult {
        if (!mediaUrl.startsWith("http://") && !mediaUrl.startsWith("https://")) {
            throw BadUrlException()
        }
        val peeked = peekWithRetry(mediaUrl, referer)
        return when (peeked.kind) {
            Peek.HTML -> throw NoVideoException()
            Peek.HLS -> downloadClearHls(mediaUrl, title, peeked.referer)
            Peek.VIDEO -> enqueueRequest(mediaUrl, fileName(mediaUrl, title), peeked.referer)
        }
    }

    /**
     * CDN files often 403 when the first request carries a website Referer.
     * Try a bare request, then the novelquick Referer, and run that set once more
     * when every attempt is an error page or a network failure.
     */
    private fun peekWithRetry(url: String, pageReferer: String): Peeked {
        var sawHtml = false
        var sawNetwork = false
        repeat(2) { round ->
            for (attemptReferer in refererAttempts(url, pageReferer)) {
                try {
                    when (val kind = peek(url, attemptReferer)) {
                        Peek.HTML -> sawHtml = true
                        else -> return Peeked(kind, attemptReferer)
                    }
                } catch (_: Exception) {
                    sawNetwork = true
                }
            }
            if (round == 0) Thread.sleep(400)
        }
        if (sawHtml) throw NoVideoException()
        if (sawNetwork) throw NetworkException()
        throw NoVideoException()
    }

    private fun refererAttempts(url: String, pageReferer: String): List<String> {
        val host = runCatching { URL(url).host.lowercase() }.getOrDefault("")
        val cdn = host.isNotEmpty() &&
            !host.contains("hongguoduanju.com") &&
            !host.contains("novelquickapp.com")
        val ordered = if (cdn) {
            listOf("", NOVEL_REFERER, pageReferer)
        } else {
            listOf(pageReferer, "")
        }
        return ordered.map { it.trim() }.distinct()
    }

    private fun peek(url: String, referer: String): Peek {
        val connection = openGet(url, referer)
        connection.setRequestProperty("Range", "bytes=0-511")
        try {
            if (connection.responseCode !in 200..299 && connection.responseCode != 206) {
                throw NetworkException()
            }
            val type = connection.contentType.orEmpty().substringBefore(';').lowercase()
            val head = connection.inputStream.use { input ->
                val buf = ByteArray(512)
                val n = input.read(buf)
                if (n <= 0) ByteArray(0) else buf.copyOf(n)
            }
            val text = head.toString(Charsets.UTF_8).trimStart()
            if (type.contains("mpegurl") || text.startsWith("#EXTM3U")) return Peek.HLS
            if (
                type.contains("html") || type.contains("json") || type.contains("xml") ||
                text.startsWith("<!DOCTYPE", true) || text.startsWith("<html", true) ||
                text.startsWith("{") || text.startsWith("[")
            ) {
                return Peek.HTML
            }
            if (type.startsWith("video/") || type == "application/octet-stream") return Peek.VIDEO
            val mark = if (head.size >= 8) String(head, 4, 4, Charsets.ISO_8859_1) else ""
            return if (mark == "ftyp") Peek.VIDEO else Peek.HTML
        } finally {
            connection.disconnect()
        }
    }

    private fun downloadClearHls(playlistUrl: String, title: String, referer: String): StartResult {
        val playlist = httpText(playlistUrl, referer)
        if (playlist.contains("#EXT-X-KEY")) throw NoVideoException()
        val mediaBase: String
        val mediaBody: String
        if (playlist.contains("#EXT-X-STREAM-INF")) {
            val variant = bestVariant(playlist, playlistUrl)
            if (variant.isEmpty()) throw NoVideoException()
            val nested = httpText(variant, referer)
            if (nested.contains("#EXT-X-KEY")) throw NoVideoException()
            mediaBase = variant
            mediaBody = nested
        } else {
            mediaBase = playlistUrl
            mediaBody = playlist
        }
        val segments = segmentUrls(mediaBody, mediaBase)
        if (segments.isEmpty()) throw NoVideoException()
        val name = fileName(playlistUrl, title).replace(Regex("""(?i)\.mp4$"""), ".ts")
        val saved = writeSegments(name, segments, referer)
        val id = -System.currentTimeMillis()
        val prior = localPrefs.getString(LOCAL_KEY, "").orEmpty()
        localPrefs.edit().putString(LOCAL_KEY, prior + "$id\t$title\t$saved\n").apply()
        return StartResult.Queued(id)
    }

    private fun bestVariant(playlist: String, base: String): String {
        var bestBw = -1
        var best = ""
        val lines = playlist.lines()
        for (i in lines.indices) {
            val line = lines[i].trim()
            if (!line.startsWith("#EXT-X-STREAM-INF")) continue
            val bw = Regex("""BANDWIDTH=(\d+)""").find(line)?.groupValues?.get(1)?.toIntOrNull() ?: 0
            val uri = lines.getOrNull(i + 1)?.trim().orEmpty()
            if (uri.isEmpty() || uri.startsWith("#")) continue
            if (bw >= bestBw) {
                bestBw = bw
                best = URL(URL(base), uri).toString()
            }
        }
        return best
    }

    private fun segmentUrls(playlist: String, base: String): List<String> {
        val urls = mutableListOf<String>()
        for (raw in playlist.lines()) {
            val line = raw.trim()
            if (line.isEmpty() || line.startsWith("#")) continue
            urls += URL(URL(base), line).toString()
        }
        return urls
    }

    private fun writeSegments(name: String, segments: List<String>, referer: String): String {
        val relative = "Movies/CamDot/$name"
        if (Build.VERSION.SDK_INT >= 29) {
            val values = ContentValues().apply {
                put(MediaStore.Video.Media.DISPLAY_NAME, name)
                put(MediaStore.Video.Media.MIME_TYPE, "video/mp2t")
                put(MediaStore.Video.Media.RELATIVE_PATH, "${Environment.DIRECTORY_MOVIES}/CamDot")
                put(MediaStore.Video.Media.IS_PENDING, 1)
            }
            val uri = app.contentResolver.insert(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, values)
                ?: throw NetworkException()
            app.contentResolver.openOutputStream(uri)?.use { out ->
                copySegments(out, segments, referer)
            } ?: throw NetworkException()
            values.clear()
            values.put(MediaStore.Video.Media.IS_PENDING, 0)
            app.contentResolver.update(uri, values, null, null)
        } else {
            val dir = File(
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MOVIES),
                "CamDot",
            )
            if (!dir.exists() && !dir.mkdirs()) throw NetworkException()
            File(dir, name).outputStream().use { out -> copySegments(out, segments, referer) }
        }
        return relative
    }

    private fun copySegments(out: OutputStream, segments: List<String>, referer: String) {
        for (segment in segments) {
            copyOneSegment(out, segment, referer)
        }
    }

    private fun copyOneSegment(out: OutputStream, segment: String, referer: String) {
        var last: Exception? = null
        for (attemptReferer in refererAttempts(segment, referer)) {
            repeat(2) {
                val connection = openGet(segment, attemptReferer)
                var wrote = false
                try {
                    if (connection.responseCode !in 200..299) throw NetworkException()
                    connection.inputStream.use { input ->
                        val buf = ByteArray(8192)
                        val n = input.read(buf)
                        if (n <= 0 || isErrorBody(buf, n)) throw NetworkException()
                        out.write(buf, 0, n)
                        wrote = true
                        input.copyTo(out)
                    }
                    return
                } catch (error: Exception) {
                    last = error
                    if (wrote) throw error
                } finally {
                    connection.disconnect()
                }
            }
        }
        throw last ?: NetworkException()
    }

    private fun isErrorBody(buf: ByteArray, length: Int): Boolean {
        val text = buf.copyOf(length).toString(Charsets.UTF_8).trimStart()
        return text.startsWith("<!DOCTYPE", true) ||
            text.startsWith("<html", true) ||
            text.startsWith("<?xml", true) ||
            text.startsWith("{") ||
            text.startsWith("[")
    }

    private fun httpText(url: String, referer: String): String {
        var last: Exception? = null
        for (attemptReferer in refererAttempts(url, referer)) {
            repeat(2) {
                val connection = openGet(url, attemptReferer)
                try {
                    if (connection.responseCode !in 200..299) throw NetworkException()
                    val text = connection.inputStream.bufferedReader().use { it.readText() }
                    val trimmed = text.trimStart()
                    if (
                        trimmed.startsWith("<!DOCTYPE", true) ||
                        trimmed.startsWith("<html", true) ||
                        trimmed.startsWith("{") ||
                        trimmed.startsWith("[")
                    ) {
                        throw NetworkException()
                    }
                    return text
                } catch (error: Exception) {
                    last = error
                } finally {
                    connection.disconnect()
                }
            }
        }
        throw last ?: NetworkException()
    }

    private fun openGet(url: String, referer: String): HttpURLConnection {
        val connection = URL(url).openConnection() as HttpURLConnection
        connection.instanceFollowRedirects = true
        connection.connectTimeout = 15_000
        connection.readTimeout = 20_000
        connection.setRequestProperty("User-Agent", USER_AGENT)
        connection.setRequestProperty("Accept", "*/*")
        if (referer.isNotBlank()) connection.setRequestProperty("Referer", referer)
        return connection
    }

    private fun localRows(): List<DownloadRow> {
        return localPrefs.getString(LOCAL_KEY, "").orEmpty().lineSequence().mapNotNull { line ->
            val parts = line.split('\t')
            val id = parts.getOrNull(0)?.toLongOrNull() ?: return@mapNotNull null
            DownloadRow(
                id = id,
                title = parts.getOrNull(1).orEmpty().ifBlank { "Movie" },
                status = DownloadManager.STATUS_SUCCESSFUL,
                progress = 100,
                knownSize = true,
            )
        }.toList()
    }

    private fun enqueue(rawUrl: String): StartResult {
        if (!rawUrl.startsWith("http://") && !rawUrl.startsWith("https://")) {
            throw BadUrlException()
        }
        val resolved = resolveWithRetry(rawUrl)
        val peeked = peekWithRetry(resolved.mediaUrl, resolved.referer)
        return when (peeked.kind) {
            Peek.HTML -> throw NoVideoException()
            Peek.HLS -> downloadClearHls(resolved.mediaUrl, resolved.fileName ?: "movie", peeked.referer)
            Peek.VIDEO -> enqueueRequest(
                resolved.mediaUrl,
                fileName(resolved.mediaUrl, resolved.fileName),
                peeked.referer,
            )
        }
    }

    private fun resolveWithRetry(pageUrl: String): Resolved {
        var last: Exception? = null
        repeat(2) { round ->
            try {
                return resolve(pageUrl)
            } catch (error: Exception) {
                last = error
                if (round == 0) Thread.sleep(400) else throw error
            }
        }
        throw last ?: NoVideoException()
    }

    private fun enqueueRequest(mediaUrl: String, fileName: String, referer: String): StartResult {
        val request = DownloadManager.Request(Uri.parse(mediaUrl))
            .setTitle(fileName)
            .setDescription(app.getString(R.string.app_name))
            .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
            .setDestinationInExternalPublicDir(Environment.DIRECTORY_MOVIES, "CamDot/$fileName")
            .setAllowedOverMetered(true)
            .setAllowedOverRoaming(true)
            .addRequestHeader("User-Agent", USER_AGENT)
        if (referer.isNotBlank()) {
            request.addRequestHeader("Referer", referer)
        }
        val id = manager.enqueue(request)
        return StartResult.Queued(id)
    }

    private fun resolve(pageUrl: String): Resolved {
        val connection = open(pageUrl)
        try {
            val finalUrl = connection.url.toString()
            val type = connection.contentType.orEmpty()
            if (isDirectVideo(finalUrl, type)) {
                val name = fileNameFromHeader(connection.getHeaderField("Content-Disposition"))
                return Resolved(finalUrl, name, pageUrl)
            }
            if (!looksLikeDocument(type)) throw NoVideoException()
            val body = readHead(connection)
            val media = findVideoUrl(body, finalUrl) ?: throw NoVideoException()
            return Resolved(media, null, finalUrl)
        } finally {
            connection.disconnect()
        }
    }

    private fun open(url: String): HttpURLConnection {
        val connection = URL(url).openConnection() as HttpURLConnection
        connection.instanceFollowRedirects = true
        connection.connectTimeout = 15_000
        connection.readTimeout = 20_000
        connection.setRequestProperty("User-Agent", USER_AGENT)
        connection.setRequestProperty("Accept", "*/*")
        connection.connect()
        if (connection.responseCode !in 200..299) throw NetworkException()
        return connection
    }

    private fun readHead(connection: HttpURLConnection): String {
        val charset = connection.contentType
            ?.substringAfter("charset=", "")
            ?.substringBefore(';')
            ?.trim()
            ?.ifBlank { "UTF-8" }
            ?: "UTF-8"
        connection.inputStream.use { input ->
            val out = ByteArrayOutputStream()
            val buf = ByteArray(8192)
            var total = 0
            while (total < MAX_PAGE_BYTES) {
                val n = input.read(buf)
                if (n < 0) break
                out.write(buf, 0, n)
                total += n
            }
            return out.toString(charset)
        }
    }

    private fun findVideoUrl(body: String, base: String): String? {
        val patterns = listOf(
            Regex("""(?is)<meta[^>]+property=["']og:video(?::url)?["'][^>]*content=["']([^"']+)"""),
            Regex("""(?is)<meta[^>]+content=["']([^"']+)["'][^>]*property=["']og:video(?::url)?["']"""),
            Regex("""(?is)<video[^>]+src=["']([^"']+)"""),
            Regex("""(?is)<source[^>]+src=["']([^"']+\.(?:mp4|mkv|webm|mov|m4v)[^"']*)"""),
            Regex("""(?i)https?://[^\s"'<>\\]+\.(?:mp4|mkv|webm|mov|m4v)(?:\?[^\s"'<>\\]*)?"""),
        )
        for (pattern in patterns) {
            val match = pattern.find(body) ?: continue
            val captured = match.groupValues.getOrNull(1)?.takeIf { it.isNotBlank() }
            val raw = unescape(captured ?: match.value)
            val absolute = toAbsolute(base, raw) ?: continue
            if (isDirectVideo(absolute, null) || VIDEO_EXT.containsMatchIn(absolute)) return absolute
        }
        return null
    }

    private fun toAbsolute(base: String, raw: String): String? {
        val value = raw.trim()
        if (value.startsWith("blob:") || value.startsWith("data:") || value.startsWith("javascript:")) {
            return null
        }
        return try {
            URL(URL(base), value).toString()
        } catch (_: Exception) {
            null
        }
    }

    private fun isDirectVideo(url: String, contentType: String?): Boolean {
        val type = contentType?.substringBefore(';')?.trim()?.lowercase().orEmpty()
        if (type.startsWith("video/")) return true
        if ((type.isEmpty() || type == "application/octet-stream") && VIDEO_EXT.containsMatchIn(url)) {
            return true
        }
        return false
    }

    private fun looksLikeDocument(contentType: String): Boolean {
        val type = contentType.substringBefore(';').lowercase()
        return type.isEmpty() ||
            type.startsWith("text/") ||
            type.contains("html") ||
            type.contains("json") ||
            type.contains("xml")
    }

    private fun fileNameFromHeader(header: String?): String? {
        if (header.isNullOrBlank()) return null
        val match = Regex("""filename\*?=(?:UTF-8''|"?)([^";]+)""", RegexOption.IGNORE_CASE)
            .find(header) ?: return null
        return match.groupValues[1].trim().trim('"')
    }

    private fun fileName(url: String, headerName: String?): String {
        val fromUrl = Uri.parse(url).lastPathSegment
        val raw = sanitize(headerName ?: fromUrl ?: "movie")
        val named = if (VIDEO_EXT.containsMatchIn(raw)) raw else "$raw.mp4"
        return "${System.currentTimeMillis()}-$named"
    }

    private fun sanitize(name: String): String {
        val cleaned = name.substringAfterLast('/')
            .substringBefore('?')
            .replace(Regex("""[^\p{L}\p{N}.\- ]"""), "_")
            .trim(' ', '_', '.')
        return cleaned.take(80).ifEmpty { "movie" }
    }

    private fun unescape(value: String): String =
        value.replace("&amp;", "&").replace("&quot;", "\"").replace("&#39;", "'")

    private data class Resolved(
        val mediaUrl: String,
        val fileName: String?,
        val referer: String,
    )

    private data class Peeked(val kind: Peek, val referer: String)

    data class DownloadRow(
        val id: Long,
        val title: String,
        val status: Int,
        val progress: Int,
        val knownSize: Boolean,
    )

    sealed class StartResult {
        data class Queued(val id: Long) : StartResult()
        data class Failed(val reason: Fail) : StartResult()
    }

    enum class Fail { BAD_URL, NO_VIDEO, NETWORK }

    private class BadUrlException : Exception()
    private class NoVideoException : Exception()
    private class NetworkException : Exception()

    private enum class Peek { VIDEO, HLS, HTML }

    companion object {
        private const val LOCAL_KEY = "rows"
        private const val USER_AGENT =
            "Mozilla/5.0 (Linux; Android 12; CamDot) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
        private const val NOVEL_REFERER = "https://novelquickapp.com/"
        private const val MAX_PAGE_BYTES = 2_000_000
        private val VIDEO_EXT = Regex("""(?i)\.(mp4|mkv|webm|mov|m4v)(?:$|\?)""")
    }
}
