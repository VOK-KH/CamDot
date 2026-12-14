package com.camdot.tools.engine

import org.json.JSONArray
import org.json.JSONObject

enum class Status { QUEUED, RUNNING, PAUSED, DONE, FAILED }

/** One row of the download list. Changed only by [DownloadEngine], through `copy`. */
data class DownloadItem(
    val id: String,
    val url: String,
    val title: String,
    val quality: String = Quality.BEST,
    val thumb: String = "",
    val uploader: String = "",
    val duration: Int = 0,
    val status: Status = Status.QUEUED,
    val done: Long = 0,
    val total: Long = 0,
    val speed: Long = 0,
    val eta: Int = 0,
    val joining: Boolean = false,
    val height: Int = 0,
    val error: String = "",
    val file: String = "",
    val mime: String = "",
    val savedAt: Long = 0,
) {
    val percent: Int
        get() = when {
            status == Status.DONE -> 100
            total > 0 -> (done * 100 / total).toInt().coerceIn(0, 100)
            else -> 0
        }

    /** Waiting or moving: what "Pause all" acts on. */
    val active: Boolean get() = status == Status.QUEUED || status == Status.RUNNING

    fun toJson(): JSONObject = JSONObject()
        .put("id", id).put("url", url).put("title", title).put("quality", quality)
        .put("thumb", thumb).put("uploader", uploader).put("duration", duration)
        .put("status", status.name).put("done", done).put("total", total)
        .put("height", height).put("error", error).put("file", file).put("mime", mime)
        .put("joining", joining).put("savedAt", savedAt)

    companion object {
        fun fromJson(json: JSONObject): DownloadItem? {
            val id = json.optString("id")
            val url = json.optString("url")
            if (id.isEmpty() || url.isEmpty()) return null
            // The app went down while finishing this file. Trying again on its own could repeat that forever.
            val stuck = json.optBoolean("joining")
            val saved = runCatching { Status.valueOf(json.optString("status")) }.getOrDefault(Status.PAUSED)
            return DownloadItem(
                id = id,
                url = url,
                title = json.optString("title").ifBlank { url },
                quality = json.optString("quality").ifBlank { Quality.BEST },
                thumb = json.optString("thumb"),
                uploader = json.optString("uploader"),
                duration = json.optInt("duration"),
                // The app was closed in the middle: wait in line again.
                status = if (stuck) Status.FAILED else if (saved == Status.RUNNING) Status.QUEUED else saved,
                done = json.optLong("done"),
                total = json.optLong("total"),
                height = json.optInt("height"),
                error = if (stuck) "CamDot closed while finishing this file. Press Retry." else json.optString("error"),
                file = json.optString("file"),
                mime = json.optString("mime"),
                savedAt = json.optLong("savedAt"),
            )
        }

        fun listToJson(items: List<DownloadItem>): String =
            JSONArray().apply { items.forEach { put(it.toJson()) } }.toString()

        fun listFromJson(text: String): List<DownloadItem> {
            val array = runCatching { JSONArray(text) }.getOrNull() ?: return emptyList()
            return (0 until array.length()).mapNotNull { array.optJSONObject(it)?.let(::fromJson) }
        }
    }
}

/** What the engine understands: "best", a height, or "audio". */
object Quality {
    const val BEST = "best"
    const val AUDIO = "audio"
    val ALL = listOf(BEST, "1080", "720", "480", AUDIO)

    /** The one of [offered] (largest first) closest to [wanted] without going over it. */
    fun nearest(wanted: String, offered: List<String>): String {
        if (wanted in offered) return wanted
        val limit = wanted.toIntOrNull() ?: Int.MAX_VALUE
        val sizes = offered.filter { it.toIntOrNull() != null }
        return sizes.firstOrNull { it.toInt() <= limit } ?: sizes.lastOrNull() ?: offered.first()
    }
}

/** Something found behind a link, not downloaded yet: one row of the Download page. */
data class Found(
    val url: String,
    val title: String,
    val uploader: String = "",
    val duration: Int = 0,
    val thumb: String = "",
    /** The qualities this video really comes in; empty when the site does not tell. */
    val variants: List<Variant> = emptyList(),
)

/** One quality of a video and its size in bytes, 0 when unknown. */
data class Variant(val quality: String, val size: Long)
