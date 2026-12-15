package com.camdot.tools

import com.camdot.tools.engine.Found
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.util.concurrent.Executors

/**
 * Hongguo (红果 / hongguoduanju) search, episode list, and play URL.
 * Everything comes from the public website, so only the episodes it offers are shown.
 */
class HongguoCatalog {
    private val io = Executors.newSingleThreadExecutor()

    fun lookup(text: String, categoryId: String = "all", onDone: (Lookup) -> Unit) {
        io.execute {
            val result = runCatching { lookupNow(text.trim(), categoryId) }.getOrElse { Lookup.Failed }
            main { onDone(result) }
        }
    }

    fun browse(categoryId: String, page: Int = 1, onDone: (Lookup) -> Unit) {
        io.execute {
            val result = runCatching { browseNow(categoryId, page.coerceAtLeast(1)) }.getOrElse { Lookup.Failed }
            main { onDone(result) }
        }
    }

    fun discover(onDone: (DiscoverBoard) -> Unit) {
        io.execute {
            val board = runCatching { discoverNow() }.getOrElse { DiscoverBoard(emptyList(), emptyList()) }
            main { onDone(board) }
        }
    }

    fun playUrl(seriesId: String, vid: String, onDone: (String?) -> Unit) {
        io.execute {
            val url = runCatching { playUrlNow(seriesId, vid) }.getOrNull()
                ?: runCatching {
                    Thread.sleep(400)
                    playUrlNow(seriesId, vid)
                }.getOrNull()
            main { onDone(url?.takeIf { it.startsWith("http") }) }
        }
    }

    private fun lookupNow(text: String, categoryId: String): Lookup {
        if (text.isEmpty()) return browseNow(categoryId, 1)
        val seriesId = seriesIdOf(text)
        if (seriesId != null) return Lookup.SeriesReady(loadSeries(seriesId))
        val hits = search(text.take(30), categoryId)
        if (hits.isEmpty()) return Lookup.Empty
        return Lookup.Results(hits)
    }

    private fun browseNow(categoryId: String, page: Int): Lookup {
        val pageQuery = if (page > 1) "?page=$page" else ""
        val listed = when (categoryId) {
            "real" -> categoryPage("/category/real-drama$pageQuery", "real-drama")
            "comic" -> categoryPage("/category/comic-drama$pageQuery", "comic-drama")
            "ai" -> categoryPage("/category/ai-drama$pageQuery", "ai-drama")
            "motion" -> categoryPage("/category/comic$pageQuery", "comic")
            else -> homeHits()?.let { CatalogPage(it, page, false) }
        } ?: return Lookup.Failed
        if (listed.hits.isEmpty()) return Lookup.Empty
        return Lookup.Results(listed.hits, listed.page, listed.hasMore)
    }

    private var guessStart = 0

    private fun discoverNow(): DiscoverBoard {
        val home = homeHits().orEmpty()
        val guesses = if (home.isEmpty()) {
            emptyList()
        } else {
            val start = guessStart % home.size
            guessStart = (start + 3) % home.size
            (home + home).drop(start).take(6)
        }
        return DiscoverBoard(guesses, hotRank())
    }

    private fun hotRank(): List<SeriesHit> {
        val html = getText("$WEB/rank/hot-search-drama") ?: return emptyList()
        return parseRank(extractArray(html, "rankList")).take(12)
    }

    private fun homeHits(): List<SeriesHit>? {
        val html = getText("$WEB/") ?: return null
        val sections = extractArray(html, "homeSections") ?: return emptyList()
        for (i in 0 until sections.length()) {
            val section = sections.optJSONObject(i) ?: continue
            if (section.optString("tab_type") == "all") {
                return parseHits(section.optJSONArray("video_list"))
            }
        }
        return emptyList()
    }

    private data class CatalogPage(val hits: List<SeriesHit>, val page: Int, val hasMore: Boolean)

    private fun categoryPage(path: String, contentType: String): CatalogPage? {
        val html = getText("$WEB$path") ?: return null
        categoryFromRouter(html, contentType)?.let { return it }
        val hits = parseHits(extractArray(html, "recommendList"))
        return CatalogPage(hits, 1, false)
    }

    /** Official category page: ``loaderData`` row whose ``categoryRoute.contentType`` matches. */
    private fun categoryFromRouter(html: String, contentType: String): CatalogPage? {
        val loader = routerObject(html)?.optJSONObject("loaderData") ?: return null
        val keys = loader.keys()
        while (keys.hasNext()) {
            val data = loader.optJSONObject(keys.next()) ?: continue
            val route = data.optJSONObject("categoryRoute") ?: continue
            if (route.optString("contentType") != contentType) continue
            if (data.has("isSuccess") && !data.optBoolean("isSuccess", true)) return null
            val hits = parseHits(data.optJSONArray("recommendList"))
            val pagination = data.optJSONObject("pagination")
            val pageNum = pagination?.optInt("pageNum", 1) ?: 1
            val totalPages = pagination?.optInt("totalPages", 1) ?: 1
            return CatalogPage(hits, pageNum, pageNum < totalPages)
        }
        return null
    }

    fun search(query: String, categoryId: String = "all"): List<SeriesHit> {
        val encoded = URLEncoder.encode(query, "UTF-8")
        val result = getJson("$WEB/api/search/result?query=$encoded")
        val fromResult = filterCategory(parseHits(result?.optJSONArray("searchList")), categoryId)
        if (fromResult.isNotEmpty()) return fromResult
        val suggest = getJson("$WEB/api/search/suggestion?query=$encoded")
        return filterCategory(parseHits(suggest?.optJSONArray("suggestionList")), categoryId)
    }

    private fun filterCategory(hits: List<SeriesHit>, categoryId: String): List<SeriesHit> = when (categoryId) {
        "real" -> hits.filter { it.genre == "203" }
        "comic", "motion" -> hits.filter { it.genre == "205" }
        "ai" -> hits.filter { hit ->
            hit.title.contains("AI", ignoreCase = true) ||
                hit.intro.contains("AI", ignoreCase = true) ||
                hit.categories.any { it.contains("AI", ignoreCase = true) }
        }
        else -> hits
    }

    fun loadSeries(seriesId: String): SeriesInfo {
        val page = loadPlayer(seriesId) ?: loadPage(seriesId)
        val source = when {
            page.episodes.isEmpty() -> "none"
            page.total > page.episodes.size -> "web-short"
            else -> "web"
        }
        return SeriesInfo(
            id = seriesId,
            title = page.title.ifBlank { seriesId },
            total = maxOf(page.total, page.episodes.size),
            episodes = page.episodes,
            source = source,
            intro = page.intro,
            cover = page.cover,
        )
    }

    /**
     * Player page ``vid_list`` is the full numeric episode set. A detail-page
     * preview is the short ``v1_`` list and is used only when the player page has none.
     */
    private fun loadPlayer(seriesId: String): SeriesInfo? {
        val html = getText("$WEB/player/$seriesId") ?: return null
        val loader = routerObject(html)?.optJSONObject("loaderData") ?: return null
        var bestDetail: JSONObject? = null
        var bestVids = emptyList<String>()
        val keys = loader.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            if (!key.startsWith("player_")) continue
            val data = loader.optJSONObject(key) ?: continue
            if (data.has("isSuccess") && !data.optBoolean("isSuccess", true)) continue
            val detail = data.optJSONObject("seriesDetail") ?: continue
            val owner = detail.optString("series_id").ifBlank { data.optString("series_id") }
            if (owner.isNotEmpty() && owner != seriesId) continue
            val vids = numericVids(detail.optJSONArray("vid_list"))
            if (vids.size > bestVids.size) {
                bestDetail = detail
                bestVids = vids
            }
        }
        val detail = bestDetail ?: return null
        if (bestVids.isEmpty()) return null
        val episodes = bestVids.mapIndexed { index, vid -> Episode(index + 1, vid, "") }
        val title = detail.optString("series_name").ifBlank { detail.optString("series_title") }
        val total = detail.optInt(
            "episode_cnt",
            detail.optJSONObject("series_episode_info")?.optInt("episode_cnt") ?: episodes.size,
        )
        return SeriesInfo(
            id = seriesId,
            title = title,
            total = maxOf(total, episodes.size),
            episodes = episodes,
            source = "player",
            intro = detail.optString("series_intro"),
            cover = unescape(detail.optString("series_cover")),
        )
    }

    private fun numericVids(array: JSONArray?): List<String> {
        if (array == null || array.length() == 0 || array.length() > 2000) return emptyList()
        val vids = mutableListOf<String>()
        val seen = mutableSetOf<String>()
        for (i in 0 until array.length()) {
            val vid = array.optString(i).trim()
            if (!vid.matches(Regex("""\d{1,30}"""))) return emptyList()
            if (!seen.add(vid)) return emptyList()
            vids += vid
        }
        return vids
    }

    private fun routerObject(html: String): JSONObject? {
        val at = html.indexOf("_ROUTER_DATA")
        if (at < 0) return null
        val start = html.indexOf('{', at)
        if (start < 0) return null
        var depth = 0
        var quoted = false
        var escaped = false
        for (i in start until html.length) {
            val ch = html[i]
            if (quoted) {
                if (escaped) escaped = false
                else if (ch == '\\') escaped = true
                else if (ch == '"') quoted = false
            } else when (ch) {
                '"' -> quoted = true
                '{' -> depth++
                '}' -> {
                    depth--
                    if (depth == 0) {
                        return try {
                            JSONObject(html.substring(start, i + 1))
                        } catch (_: Exception) {
                            null
                        }
                    }
                }
            }
        }
        return null
    }

    private fun loadPage(seriesId: String): SeriesInfo {
        val html = getText("$WEB/detail?series_id=$seriesId") ?: return SeriesInfo(seriesId, "", 0, emptyList(), "none")
        val detail = extractObject(html, "seriesDetail") ?: return SeriesInfo(seriesId, "", 0, emptyList(), "none")
        val title = detail.optString("series_name").ifBlank { detail.optString("series_title") }
        val intro = detail.optString("series_intro")
        val cover = unescape(detail.optString("series_cover"))
        val total = detail.optInt("episode_cnt", detail.optJSONObject("series_episode_info")?.optInt("episode_cnt") ?: 0)
        val vids = detail.optJSONArray("vid_list")
        val episodes = mutableListOf<Episode>()
        if (vids != null) {
            for (i in 0 until vids.length()) {
                val vid = vids.optString(i).trim()
                if (vid.isNotEmpty()) episodes += Episode(i + 1, vid, "")
            }
        }
        return SeriesInfo(seriesId, title, total, episodes, "web", intro, cover)
    }

    /** The site's file link for one episode, or blank when it offers none. Slow: not for the UI thread. */
    fun playUrlNow(seriesId: String, vid: String): String {
        val payload = """{"item_id":"$vid"}""".toByteArray()
        val play = postJson(
            "$WEB/api/video/protected/fallback-play-info",
            payload,
            referer = "$WEB/player/$seriesId/$vid",
        )
        val direct = firstPlayUrl(play)
        if (direct.startsWith("http")) return direct
        val html = getText("$WEB/player/$seriesId/$vid") ?: run {
            Thread.sleep(400)
            getText("$WEB/player/$seriesId/$vid")
        }
        val scraped = html?.let { MAIN_URL.find(it) }?.groupValues?.getOrNull(1).orEmpty()
        val fromPage = unescape(scraped)
        if (fromPage.startsWith("http")) return fromPage
        publicMp4(vid)?.let { return it }
        return ""
    }

    private fun firstPlayUrl(play: JSONObject?): String {
        if (play == null) return ""
        for (key in listOf("main_url", "backup_url", "url")) {
            val value = unescape(play.optString(key))
            if (value.startsWith("http")) return value
        }
        val list = play.optJSONArray("video_list")
        if (list != null) {
            for (i in 0 until list.length()) {
                val entry = list.optJSONObject(i) ?: continue
                val main = unescape(entry.optString("main_url"))
                if (main.startsWith("http")) return main
                val backup = unescape(entry.optString("backup_url"))
                if (backup.startsWith("http")) return backup
            }
        }
        return ""
    }

    private fun publicMp4(vid: String): String? {
        for (quality in listOf("720p", "480p", "360p")) {
            val candidate = "$WEB/video/public/$vid/$quality.mp4"
            if (headOk(candidate)) return candidate
        }
        return null
    }

    private fun headOk(url: String): Boolean {
        repeat(2) { round ->
            val connection = open(url, "HEAD")
            connection.setRequestProperty("User-Agent", WEB_UA)
            if (round == 0) connection.setRequestProperty("Referer", "$WEB/")
            val ok = try {
                connection.responseCode in 200..299
            } catch (_: Exception) {
                false
            } finally {
                connection.disconnect()
            }
            if (ok) return true
        }
        return false
    }

    private fun parseHits(array: JSONArray?): List<SeriesHit> {
        if (array == null) return emptyList()
        val hits = mutableListOf<SeriesHit>()
        val seen = mutableSetOf<String>()
        for (i in 0 until array.length()) {
            val item = array.optJSONObject(i) ?: continue
            val source = item.optJSONObject("video_data") ?: item
            val id = source.optString("series_id").ifBlank { item.optString("keyword") }
            if (!id.all { it.isDigit() } || id.length < 8 || !seen.add(id)) continue
            val title = source.optString("series_title")
                .ifBlank { source.optString("series_name") }
                .ifBlank { item.optString("name") }
                .ifBlank { id }
            val categories = mutableListOf<String>()
            val categoryArray = source.optJSONArray("category_list")
            if (categoryArray != null) {
                for (c in 0 until categoryArray.length()) {
                    val name = categoryArray.optJSONObject(c)?.optString("name").orEmpty()
                    if (name.isNotEmpty()) categories += name
                }
            }
            hits += SeriesHit(
                id = id,
                title = title,
                episodeCount = source.optInt("episode_cnt"),
                intro = source.optString("series_intro"),
                cover = unescape(source.optString("series_cover")),
                genre = source.optString("genre"),
                categories = categories,
            )
        }
        return hits
    }

    private fun parseRank(array: JSONArray?): List<SeriesHit> {
        if (array == null) return emptyList()
        val hits = mutableListOf<SeriesHit>()
        val seen = mutableSetOf<String>()
        for (i in 0 until array.length()) {
            val item = array.optJSONObject(i) ?: continue
            val id = item.optString("seriesId").ifBlank { item.optString("series_id") }
            if (!id.all { it.isDigit() } || id.length < 8 || !seen.add(id)) continue
            hits += SeriesHit(
                id = id,
                title = item.optString("title").ifBlank { id },
                episodeCount = item.optInt("episodeCount"),
                intro = item.optString("heatText").ifBlank { item.optString("primaryMetricText") },
                cover = unescape(item.optString("cover")),
            )
        }
        return hits
    }

    private fun getJson(url: String): JSONObject? = parseJson(getText(url))

    private fun getText(url: String): String? {
        val connection = open(url, "GET")
        connection.setRequestProperty("User-Agent", WEB_UA)
        connection.setRequestProperty("Referer", "$WEB/")
        return readOk(connection)
    }

    private fun postJson(url: String, body: ByteArray, headers: Map<String, String> = emptyMap(), referer: String = "$WEB/"): JSONObject? {
        val connection = open(url, "POST")
        connection.doOutput = true
        connection.setRequestProperty("User-Agent", headers["User-Agent"] ?: WEB_UA)
        connection.setRequestProperty("Content-Type", "application/json")
        connection.setRequestProperty("Accept", "application/json")
        connection.setRequestProperty("Origin", WEB)
        connection.setRequestProperty("Referer", referer)
        headers.forEach { (key, value) -> connection.setRequestProperty(key, value) }
        connection.outputStream.use { it.write(body) }
        return parseJson(readOk(connection))
    }

    private fun open(url: String, method: String): HttpURLConnection {
        val connection = URL(url).openConnection() as HttpURLConnection
        connection.requestMethod = method
        connection.instanceFollowRedirects = true
        connection.connectTimeout = 15_000
        connection.readTimeout = 20_000
        return connection
    }

    private fun readOk(connection: HttpURLConnection): String? {
        try {
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else return null
            stream.use { input ->
                val out = ByteArrayOutputStream()
                val buf = ByteArray(8192)
                var total = 0
                while (total < 2_000_000) {
                    val n = input.read(buf)
                    if (n < 0) break
                    out.write(buf, 0, n)
                    total += n
                }
                if (out.size() == 0) return null
                return out.toString(Charsets.UTF_8.name())
            }
        } catch (_: Exception) {
            return null
        } finally {
            connection.disconnect()
        }
    }

    private fun parseJson(text: String?): JSONObject? {
        if (text.isNullOrBlank() || !text.trimStart().startsWith("{")) return null
        return try {
            JSONObject(text)
        } catch (_: Exception) {
            null
        }
    }

    private fun extractArray(html: String, key: String): JSONArray? {
        val at = html.indexOf("\"$key\":")
        if (at < 0) return null
        val start = html.indexOf('[', at)
        if (start < 0) return null
        var depth = 0
        var inString = false
        var escape = false
        for (i in start until html.length) {
            val c = html[i]
            if (inString) {
                if (escape) escape = false
                else if (c == '\\') escape = true
                else if (c == '"') inString = false
                continue
            }
            when (c) {
                '"' -> inString = true
                '[' -> depth++
                ']' -> {
                    depth--
                    if (depth == 0) {
                        return try {
                            JSONArray(html.substring(start, i + 1))
                        } catch (_: Exception) {
                            null
                        }
                    }
                }
            }
        }
        return null
    }

    private fun extractObject(html: String, key: String): JSONObject? {
        val marker = "\"$key\":"
        val at = html.indexOf(marker)
        if (at < 0) return null
        val start = html.indexOf('{', at)
        if (start < 0) return null
        var depth = 0
        for (i in start until html.length) {
            when (html[i]) {
                '{' -> depth++
                '}' -> {
                    depth--
                    if (depth == 0) {
                        return try {
                            JSONObject(html.substring(start, i + 1))
                        } catch (_: Exception) {
                            null
                        }
                    }
                }
            }
        }
        return null
    }

    private fun unescape(value: String): String =
        value.replace("\\u002F", "/").replace("\\u002f", "/").replace("\\/", "/")

    private fun main(block: () -> Unit) {
        android.os.Handler(android.os.Looper.getMainLooper()).post(block)
    }

    data class SeriesHit(
        val id: String,
        val title: String,
        val episodeCount: Int,
        val intro: String = "",
        val cover: String = "",
        val genre: String = "",
        val categories: List<String> = emptyList(),
    )

    data class Episode(val index: Int, val vid: String, val title: String)

    data class SeriesInfo(
        val id: String,
        val title: String,
        val total: Int,
        val episodes: List<Episode>,
        val source: String,
        val intro: String = "",
        val cover: String = "",
    ) {
        /** The next listed episode, if there is one. */
        fun after(episode: Episode): Episode? = episodes.firstOrNull { it.index > episode.index }

        /** Every listed episode, as links the download list understands. */
        fun found(): List<Found> = episodes.map {
            Found(url = "$WEB/player/$id/${it.vid}", title = "$title E${it.index}", uploader = title, thumb = cover)
        }
    }

    data class DiscoverBoard(val guesses: List<SeriesHit>, val hot: List<SeriesHit>)

    sealed class Lookup {
        data class Results(val hits: List<SeriesHit>, val page: Int = 1, val hasMore: Boolean = false) : Lookup()
        data class SeriesReady(val series: SeriesInfo) : Lookup()
        data object Empty : Lookup()
        data object Failed : Lookup()
    }

    companion object {
        private const val WEB = "https://hongguoduanju.com"
        private const val WEB_UA =
            "Mozilla/5.0 (Linux; Android 12; SM-N976N) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
        private val MAIN_URL = Regex(""""main_url"\s*:\s*"([^"]+)"""")
        private val SERIES_ID = Regex("""series_id=(\d{8,})""", RegexOption.IGNORE_CASE)
        private val PLAYER = Regex("""/player/(\d{8,})""")

        private val HOSTS = listOf("hongguoduanju.com", "novelquickapp.com")
        private val EPISODE = Regex("""^https://hongguoduanju\.com/player/(\d{8,})/([\w-]+)""")

        /** (series id, episode id) of an episode link made by [SeriesInfo.found]. */
        fun episodeOf(url: String): Pair<String, String>? =
            EPISODE.find(url)?.let { it.groupValues[1] to it.groupValues[2] }

        fun seriesIdOf(text: String): String? {
            val raw = text.trim()
            if ("://" in raw && HOSTS.none { it in raw }) return null
            if (raw.length >= 8 && raw.all { it.isDigit() }) return raw
            SERIES_ID.find(raw)?.let { return it.groupValues[1] }
            PLAYER.find(raw)?.let { return it.groupValues[1] }
            return null
        }
    }
}
