package com.camdot.tools.engine

import android.content.Context
import com.camdot.tools.HongguoCatalog
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException

/** Carries a message that is fit to show the user. */
class EngineException(message: String) : IOException(message)

/** Called from Python for every block of data; return true to stop. */
interface Watcher {
    fun progress(done: Long, total: Long, speed: Long, eta: Long): Boolean
}

/** The yt-dlp side of the app (src/main/python/camdot_engine.py). Call it off the UI thread. */
class MediaEngine(context: Context) {
    private val app = context.applicationContext
    private val catalog = HongguoCatalog()

    private val module: PyObject by lazy {
        if (!Python.isStarted()) Python.start(AndroidPlatform(app))
        Python.getInstance().getModule("camdot_engine")
    }

    class Fetched(val files: List<File>, val title: String, val height: Int)

    /** The videos behind a link: one for a video, many for a playlist or profile. */
    fun probe(url: String): List<Found> {
        HongguoCatalog.seriesIdOf(url)?.let { return hongguoEpisodes(it) }
        val rows = answer(module.callAttr("probe", url)).getJSONArray("rows")
        return (0 until rows.length()).map { index ->
            val row = rows.getJSONObject(index)
            Found(
                url = row.getString("url"),
                title = row.optString("title"),
                uploader = row.optString("uploader"),
                duration = row.optInt("duration"),
                thumb = row.optString("thumb"),
                variants = variants(row.optJSONArray("variants")),
            )
        }
    }

    private fun variants(list: JSONArray?): List<Variant> = (0 until (list?.length() ?: 0)).map { index ->
        val variant = list!!.getJSONObject(index)
        Variant(variant.getString("quality"), variant.optLong("size"))
    }

    private fun hongguoEpisodes(seriesId: String): List<Found> {
        val series = catalog.loadSeries(seriesId)
        if (series.episodes.isEmpty()) throw EngineException("Hongguo listed no episodes for this series.")
        return series.found()
    }

    /** Download into [folder]; null when [watcher] asked to stop. */
    fun fetch(item: DownloadItem, folder: File, watcher: Watcher): Fetched? {
        var url = item.url
        var referer = ""
        HongguoCatalog.episodeOf(item.url)?.let { (series, vid) ->
            // The site hands out short-lived file links, so ask for one just before using it.
            url = catalog.playUrlNow(series, vid).takeIf { it.startsWith("http") }
                ?: throw EngineException("Hongguo's website does not offer this episode.")
            referer = "https://hongguoduanju.com/"
        }
        val result = answer(
            module.callAttr("download", url, folder.path, item.quality, referer, watcher),
        )
        if (result.optBoolean("stopped")) return null
        val files = result.getJSONArray("files")
        return Fetched(
            files = (0 until files.length()).map { File(files.getString(it)) },
            title = if (referer.isEmpty()) result.optString("title") else "",
            height = result.optInt("height"),
        )
    }

    private fun answer(raw: PyObject): JSONObject {
        val json = JSONObject(raw.toString())
        if (json.has("error")) throw EngineException(json.getString("error"))
        return json
    }
}
