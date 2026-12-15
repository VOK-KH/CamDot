package com.camdot.tools.ui

import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import com.camdot.tools.CoverLoader
import com.camdot.tools.HongguoCatalog
import com.camdot.tools.MainActivity
import com.camdot.tools.R
import com.camdot.tools.ShimmerView
import com.camdot.tools.WatchEntry
import com.camdot.tools.WatchLibrary
import com.camdot.tools.databinding.ActivityMainBinding
import com.camdot.tools.databinding.ItemEpisodeBinding
import com.camdot.tools.databinding.ItemRankBinding
import com.camdot.tools.databinding.ItemSeriesBinding
import java.io.File

/** Browse, search and drama page: the Hongguo side of the app. [PlayerScreen] plays the episodes. */
class HongguoScreen(private val activity: MainActivity, private val binding: ActivityMainBinding) {
    private val catalog = HongguoCatalog()
    private var selectedCategory = "all"
    private var page = 1
    private var currentSeries: HongguoCatalog.SeriesInfo? = null
    private var detailOpen = false
    private var searchOpen = false
    private var wanted = "" // The drama being opened; answers for any other one are too late.
    private val library = WatchLibrary(File(activity.filesDir, "library.json"))
    private val player = PlayerScreen(activity, binding.pagePlayer, catalog, library, ::playerClosed)
    private val continuing = Shelf(
        binding.pageList.continueTitle, binding.pageList.continueList, showProgress = true,
        onOpen = { openDetail(it.id, preview(it), play = true) },
        onRemove = { row ->
            library.forget(row.id)
            showShelves()
        },
    )
    private val favorites = Shelf(
        binding.pageList.favoriteTitle, binding.pageList.favoriteList, showProgress = false,
        onOpen = { openDetail(it.id, preview(it)) },
        onRemove = { row ->
            library.removeFavorite(row.id)
            showShelves()
        },
    )

    init {
        setupCategories()
        binding.pageList.openSearch.setOnClickListener { openSearch() }
        binding.pageList.pullRefresh.onRefresh = { loadHome(quiet = true) }
        binding.pageList.btnMore.setOnClickListener { loadMore() }
        binding.pageSearch.pullRefresh.onRefresh = { refreshSearch() }
        binding.pageSearch.btnSearchBack.setOnClickListener { closeSearch() }
        binding.pageSearch.btnRefresh.setOnClickListener { showDiscover() }
        binding.pageSearch.btnSearch.setOnClickListener { runSearch() }
        binding.pageSearch.queryInput.setOnEditorActionListener { _, action, _ ->
            (action == android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH).also { if (it) runSearch() }
        }
        binding.pageList.btnDetailBack.setOnClickListener { showBrowse() }
        binding.pageList.btnPlay.setOnClickListener { currentSeries?.let(::playFromSavedPlace) }
        binding.pageList.btnFavorite.setOnClickListener {
            currentSeries?.let { series ->
                val on = library.toggleFavorite(series)
                activity.toast(if (on) R.string.favorite_added else R.string.favorite_removed)
                showWatchState(series)
            }
        }
        showShelves()
        binding.pageList.btnDownloadFooter.setOnClickListener {
            currentSeries?.let { series -> activity.download(series.found()) }
        }
        binding.pageList.btnChoose.setOnClickListener {
            currentSeries?.let { series -> activity.choose(series.found()) }
        }
    }

    /** The drama page that is open, to open it again if Android restarts the screen. */
    val openDrama: String? get() = wanted.takeIf { detailOpen }

    /** Step back one level; false when there was nothing open. */
    fun back(): Boolean {
        when {
            player.isOpen -> player.close()
            detailOpen -> showBrowse()
            searchOpen -> closeSearch()
            else -> return false
        }
        return true
    }

    /** Close everything on top of the browse list. */
    fun reset() {
        player.close()
        detailOpen = false
        showShelves()
        searchOpen = false
        binding.pageList.detailPanel.visibility = View.GONE
        binding.pageList.browseGroup.visibility = View.VISIBLE
        binding.pageSearch.root.visibility = View.GONE
        binding.nav.visibility = View.VISIBLE
    }

    private fun setupCategories() {
        val channels = listOf(
            "all" to R.string.cat_find,
            "real" to R.string.cat_real,
            "comic" to R.string.cat_comic,
            "ai" to R.string.cat_ai,
            "motion" to R.string.cat_motion,
        )
        val channelRow = binding.pageList.channelTabs
        channels.forEach { (id, label) ->
            val tab = TextView(activity)
            tab.text = activity.getString(label)
            tab.tag = id
            val pad = (12 * activity.resources.displayMetrics.density).toInt()
            tab.setPadding(pad, pad / 3, pad, pad / 2)
            tab.setOnClickListener { selectCategory(id) }
            channelRow.addView(tab)
        }
        styleChannels()
    }

    private fun loadMore() {
        val next = page + 1
        binding.pageList.btnMore.isEnabled = false
        catalog.browse(selectedCategory, next) { result ->
            if (activity.isDestroyed) return@browse
            binding.pageList.btnMore.isEnabled = true
            if (result is HongguoCatalog.Lookup.Results) {
                page = next
                fillGrid(binding.pageList.seriesList, result.hits, append = true)
            } else {
                activity.toast(R.string.list_failed)
            }
        }
    }

    private fun selectCategory(id: String) {
        if (id == selectedCategory) return
        selectedCategory = id
        styleChannels()
        showShelves()
        loadHome()
    }

    private fun styleChannels() {
        val row = binding.pageList.channelTabs
        for (i in 0 until row.childCount) {
            val tab = row.getChildAt(i) as? TextView ?: continue
            val on = tab.tag == selectedCategory
            tab.setTextColor(if (on) Color.WHITE else activity.getColor(R.color.muted))
            tab.textSize = if (on) 22f else 16f
            tab.setTypeface(null, if (on) Typeface.BOLD else Typeface.NORMAL)
        }
    }

    private fun openSearch() {
        searchOpen = true
        detailOpen = false
        binding.pageList.detailPanel.visibility = View.GONE
        binding.pageList.root.visibility = View.GONE
        binding.nav.visibility = View.GONE
        binding.pageSearch.root.visibility = View.VISIBLE
        binding.pageSearch.queryInput.requestFocus()
        showDiscover()
    }

    private fun closeSearch() {
        searchOpen = false
        binding.pageSearch.root.visibility = View.GONE
        binding.pageList.root.visibility = View.VISIBLE
        binding.nav.visibility = View.VISIBLE
    }

    fun loadHome(quiet: Boolean = false) {
        if (!quiet) showPosterSkeleton(binding.pageList.seriesList)
        binding.pageList.pullRefresh.isRefreshing = true
        catalog.browse(selectedCategory) { result ->
            if (activity.isDestroyed) return@browse
            binding.pageList.pullRefresh.isRefreshing = false
            when (result) {
                is HongguoCatalog.Lookup.Results -> showSeries(result.hits)
                is HongguoCatalog.Lookup.SeriesReady -> showEpisodes(result.series)
                HongguoCatalog.Lookup.Empty -> {
                    showSeries(emptyList())
                    activity.toast(R.string.search_empty)
                }
                HongguoCatalog.Lookup.Failed -> {
                    showSeries(emptyList())
                    activity.toast(R.string.list_failed)
                }
            }
        }
    }

    private fun refreshSearch() {
        val text = binding.pageSearch.queryInput.text?.toString()?.trim().orEmpty()
        if (text.isEmpty() || HongguoCatalog.seriesIdOf(text) != null) showDiscover(quiet = true)
        else runSearch(quiet = true)
    }

    private fun showDiscover(quiet: Boolean = false) {
        binding.pageSearch.guessHeader.visibility = View.VISIBLE
        binding.pageSearch.guessList.visibility = View.VISIBLE
        binding.pageSearch.hotTitle.visibility = View.VISIBLE
        binding.pageSearch.hotList.visibility = View.VISIBLE
        binding.pageSearch.resultList.visibility = View.GONE
        binding.pageSearch.searchStatus.visibility = View.GONE
        if (!quiet) {
            showPosterSkeleton(binding.pageSearch.guessList)
            showRankSkeleton(binding.pageSearch.hotList)
        }
        binding.pageSearch.pullRefresh.isRefreshing = true
        catalog.discover { board ->
            if (activity.isDestroyed) return@discover
            binding.pageSearch.pullRefresh.isRefreshing = false
            fillGrid(binding.pageSearch.guessList, board.guesses)
            fillHot(board.hot)
            if (board.guesses.isEmpty() && board.hot.isEmpty()) {
                binding.pageSearch.searchStatus.visibility = View.VISIBLE
                binding.pageSearch.searchStatus.text = activity.getString(R.string.list_failed)
            }
        }
    }

    private fun showSearchResults() {
        binding.pageSearch.guessHeader.visibility = View.GONE
        binding.pageSearch.guessList.visibility = View.GONE
        binding.pageSearch.hotTitle.visibility = View.GONE
        binding.pageSearch.hotList.visibility = View.GONE
        binding.pageSearch.resultList.visibility = View.VISIBLE
    }

    private fun runSearch(quiet: Boolean = false) {
        val text = binding.pageSearch.queryInput.text?.toString()?.trim().orEmpty()
        if (text.isEmpty()) {
            showDiscover()
            return
        }
        if (HongguoCatalog.seriesIdOf(text) != null) {
            openDetail(text)
            return
        }
        val input = activity.getSystemService(android.view.inputmethod.InputMethodManager::class.java)
        input?.hideSoftInputFromWindow(binding.pageSearch.queryInput.windowToken, 0)
        showSearchResults()
        if (!quiet) showPosterSkeleton(binding.pageSearch.resultList)
        binding.pageSearch.pullRefresh.isRefreshing = true
        binding.pageSearch.btnSearch.isEnabled = false
        binding.pageSearch.searchStatus.visibility = View.GONE
        catalog.lookup(text, selectedCategory) { result ->
            if (activity.isDestroyed) return@lookup
            binding.pageSearch.pullRefresh.isRefreshing = false
            binding.pageSearch.btnSearch.isEnabled = true
            when (result) {
                is HongguoCatalog.Lookup.Results -> fillGrid(binding.pageSearch.resultList, result.hits)
                is HongguoCatalog.Lookup.SeriesReady -> showEpisodes(result.series)
                HongguoCatalog.Lookup.Empty -> {
                    binding.pageSearch.resultList.removeAllViews()
                    binding.pageSearch.searchStatus.visibility = View.VISIBLE
                    binding.pageSearch.searchStatus.text = activity.getString(R.string.search_empty)
                }
                HongguoCatalog.Lookup.Failed -> {
                    binding.pageSearch.resultList.removeAllViews()
                    binding.pageSearch.searchStatus.visibility = View.VISIBLE
                    binding.pageSearch.searchStatus.text = activity.getString(R.string.list_failed)
                }
            }
        }
    }

    private fun fillHot(hits: List<HongguoCatalog.SeriesHit>) {
        val list = binding.pageSearch.hotList
        list.removeAllViews()
        val inflater = activity.layoutInflater
        hits.forEachIndexed { index, hit ->
            val row = ItemRankBinding.inflate(inflater, list, true)
            row.rank.text = (index + 1).toString()
            row.rank.setTextColor(if (index < 3) activity.getColor(R.color.accent) else activity.getColor(R.color.muted))
            row.cover.clipToOutline = true
            CoverLoader.load(hit.cover, row.cover, row.shimmer)
            row.title.text = hit.title
            row.meta.text = hit.intro.ifBlank {
                if (hit.episodeCount > 0) activity.getString(R.string.series_meta, hit.episodeCount) else ""
            }
            row.root.setOnClickListener { openDetail(hit.id, hit) }
        }
    }

    private fun showPosterSkeleton(container: LinearLayout, rows: Int = 2) {
        container.removeAllViews()
        repeat(rows) {
            val line = LinearLayout(activity)
            line.orientation = LinearLayout.HORIZONTAL
            container.addView(
                line,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            repeat(3) {
                val col = LinearLayout(activity)
                col.orientation = LinearLayout.VERTICAL
                val pad = dp(4)
                col.setPadding(pad, pad, pad, pad)
                line.addView(
                    col,
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                )
                col.addView(shimmerBar(ViewGroup.LayoutParams.MATCH_PARENT, dp(220)))
                col.addView(shimmerBar(ViewGroup.LayoutParams.MATCH_PARENT, dp(12), dp(8)))
                col.addView(shimmerBar(dp(72), dp(10), dp(6)))
            }
        }
    }

    private fun showRankSkeleton(container: LinearLayout, count: Int = 4) {
        container.removeAllViews()
        repeat(count) {
            val row = LinearLayout(activity)
            row.orientation = LinearLayout.HORIZONTAL
            row.gravity = android.view.Gravity.CENTER_VERTICAL
            val pad = dp(8)
            row.setPadding(pad, pad, pad, pad)
            container.addView(
                row,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            row.addView(shimmerBar(dp(18), dp(18)))
            row.addView(shimmerBar(dp(64), dp(86), start = dp(8)))
            val text = LinearLayout(activity)
            text.orientation = LinearLayout.VERTICAL
            row.addView(
                text,
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                    marginStart = dp(12)
                },
            )
            text.addView(shimmerBar(ViewGroup.LayoutParams.MATCH_PARENT, dp(14)))
            text.addView(shimmerBar(dp(96), dp(10), dp(8)))
        }
    }

    private fun shimmerBar(width: Int, height: Int, top: Int = 0, start: Int = 0): ShimmerView {
        val view = ShimmerView(activity)
        view.layoutParams = LinearLayout.LayoutParams(width, height).apply {
            topMargin = top
            marginStart = start
        }
        return view
    }

    private fun showSeries(hits: List<HongguoCatalog.SeriesHit>) {
        page = 1
        fillGrid(binding.pageList.seriesList, hits)
        // Only the category pages have more behind them.
        binding.pageList.btnMore.visibility = if (selectedCategory == "all") View.GONE else View.VISIBLE
    }

    private fun fillGrid(
        container: LinearLayout,
        hits: List<HongguoCatalog.SeriesHit>,
        append: Boolean = false,
    ) {
        if (!append) container.removeAllViews()
        val inflater = activity.layoutInflater
        for (chunk in hits.chunked(3)) {
            val line = LinearLayout(activity)
            line.orientation = LinearLayout.HORIZONTAL
            container.addView(
                line,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            for (hit in chunk) {
                val card = ItemSeriesBinding.inflate(inflater, line, true)
                card.cover.clipToOutline = true
                CoverLoader.load(hit.cover, card.cover, card.shimmer)
                card.title.text = hit.title
                card.meta.text = if (hit.episodeCount > 0) {
                    activity.getString(R.string.series_meta, hit.episodeCount)
                } else {
                    ""
                }
                card.root.alpha = 0f
                card.root.translationY = 28f
                card.root.animate().alpha(1f).translationY(0f).setStartDelay(40L).setDuration(320).start()
                card.root.setOnClickListener { openDetail(hit.id, hit) }
            }
            repeat(3 - chunk.size) {
                line.addView(
                    View(activity),
                    LinearLayout.LayoutParams(0, 0, 1f),
                )
            }
        }
    }

    /** Continue watching and Favourites, on the first tab only. */
    private fun showShelves() {
        val home = selectedCategory == "all"
        continuing.show(if (home) library.continuing() else emptyList())
        favorites.show(if (home) library.favorites() else emptyList())
    }

    private fun preview(row: WatchEntry) =
        HongguoCatalog.SeriesHit(row.id, row.title, row.total, cover = row.cover)

    private fun playFromSavedPlace(series: HongguoCatalog.SeriesInfo) {
        val saved = library.entry(series.id)?.episode
        val episode = series.episodes.firstOrNull { it.index == saved } ?: series.episodes.firstOrNull()
        if (episode != null) player.play(series, episode)
    }

    /** The star, the play button and the marked episode, as they are now. */
    private fun showWatchState(series: HongguoCatalog.SeriesInfo) {
        val saved = library.entry(series.id)
        val star = saved?.favorite == true
        val page = binding.pageList
        page.btnFavorite.setImageResource(if (star) R.drawable.ic_star_on else R.drawable.ic_star_off)
        page.btnFavorite.contentDescription =
            activity.getString(if (star) R.string.favorite_remove else R.string.favorite_add)
        page.btnPlay.visibility = if (series.episodes.isEmpty()) View.GONE else View.VISIBLE
        val place = saved?.takeIf { row -> series.episodes.any { it.index == row.episode } }
        page.btnPlay.text = when {
            place == null -> activity.getString(R.string.play_first)
            place.position > 0 ->
                activity.getString(R.string.play_continue_at, place.episode, clock((place.position / 1000).toInt()))
            else -> activity.getString(R.string.play_continue, place.episode)
        }
        buildRanges(series)
    }

    private fun playerClosed() {
        currentSeries?.let(::showWatchState)
    }

    fun openDetail(seriesId: String, preview: HongguoCatalog.SeriesHit? = null, play: Boolean = false) {
        val id = HongguoCatalog.seriesIdOf(seriesId) ?: seriesId
        wanted = id
        currentSeries = null
        binding.pageSearch.root.visibility = View.GONE
        binding.pageList.root.visibility = View.VISIBLE
        binding.pageList.browseGroup.visibility = View.GONE
        binding.pageList.detailPanel.visibility = View.VISIBLE
        showDetailChrome()
        binding.pageList.detailTitle.text = preview?.title.orEmpty()
        binding.pageList.detailIntro.text = preview?.intro.orEmpty()
        binding.pageList.detailCover.clipToOutline = true
        CoverLoader.load(preview?.cover.orEmpty(), binding.pageList.detailCover, binding.pageList.detailShimmer)
        binding.pageList.detailStatus.visibility = View.GONE
        binding.pageList.btnDownloadFooter.isEnabled = false
        binding.pageList.btnChoose.isEnabled = false
        binding.pageList.btnPlay.visibility = View.GONE
        binding.pageList.btnFavorite.visibility = View.GONE
        showDetailSkeleton()
        catalog.lookup(seriesId) { result ->
            if (activity.isDestroyed || !detailOpen || wanted != id) return@lookup
            if (result is HongguoCatalog.Lookup.SeriesReady) {
                showEpisodes(result.series)
                if (play) playFromSavedPlace(result.series)
            } else {
                binding.pageList.detailRanges.removeAllViews()
                binding.pageList.detailEpisodeList.removeAllViews()
                binding.pageList.detailStatus.visibility = View.VISIBLE
                binding.pageList.detailStatus.text = activity.getString(R.string.list_failed)
            }
        }
    }

    private fun showDetailSkeleton() {
        val ranges = binding.pageList.detailRanges
        ranges.removeAllViews()
        ranges.addView(shimmerBar(dp(72), dp(32)))
        val list = binding.pageList.detailEpisodeList
        list.removeAllViews()
        if (binding.pageList.detailIntro.text.isNullOrBlank()) {
            list.addView(shimmerBar(ViewGroup.LayoutParams.MATCH_PARENT, dp(12)))
            list.addView(shimmerBar(dp(220), dp(12), dp(8)))
        }
        repeat(2) {
            val line = LinearLayout(activity)
            line.orientation = LinearLayout.HORIZONTAL
            list.addView(
                line,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            repeat(6) {
                val block = ShimmerView(activity)
                line.addView(
                    block,
                    LinearLayout.LayoutParams(0, dp(44), 1f).apply {
                        val gap = dp(4)
                        setMargins(gap, dp(8), gap, 0)
                    },
                )
            }
        }
    }

    private fun showBrowse() {
        detailOpen = false
        showShelves()
        binding.pageList.detailPanel.visibility = View.GONE
        binding.pageList.browseGroup.visibility = View.VISIBLE
        if (searchOpen) {
            binding.pageList.root.visibility = View.GONE
            binding.pageSearch.root.visibility = View.VISIBLE
        } else {
            binding.nav.visibility = View.VISIBLE
        }
    }

    private fun showDetailChrome() {
        detailOpen = true
        binding.nav.visibility = View.GONE
    }

    private fun showEpisodes(series: HongguoCatalog.SeriesInfo) {
        currentSeries = series
        binding.pageList.browseGroup.visibility = View.GONE
        binding.pageList.detailPanel.visibility = View.VISIBLE
        binding.pageList.detailTitle.text = series.title
        binding.pageList.detailIntro.text = series.intro
        showDetailChrome()
        binding.pageList.detailCover.clipToOutline = true
        CoverLoader.load(series.cover, binding.pageList.detailCover, binding.pageList.detailShimmer)
        val note = when (series.source) {
            "web-short" -> activity.getString(R.string.list_web_short, series.title, series.episodes.size, series.total)
            "web" -> activity.getString(R.string.list_web, series.title, series.episodes.size)
            else -> activity.getString(R.string.list_none)
        }
        binding.pageList.detailStatus.visibility = View.VISIBLE
        binding.pageList.detailStatus.text = note
        binding.pageList.btnDownloadFooter.isEnabled = series.episodes.isNotEmpty()
        binding.pageList.btnChoose.isEnabled = series.episodes.isNotEmpty()
        binding.pageList.btnDownloadFooter.text = activity.getString(R.string.download_count, series.episodes.size)
        library.refresh(series)
        binding.pageList.btnFavorite.visibility = if (series.episodes.isEmpty()) View.GONE else View.VISIBLE
        showWatchState(series)
    }

    private fun buildRanges(series: HongguoCatalog.SeriesInfo) {
        val group = binding.pageList.detailRanges
        group.removeAllViews()
        if (series.episodes.isEmpty()) {
            binding.pageList.detailEpisodeList.removeAllViews()
            return
        }
        val last = series.episodes.maxOf { it.index }
        val here = library.entry(series.id)?.episode ?: 0
        val shown = if (here in 1..last) (here - 1) / 30 * 30 + 1 else 1
        var start = 1
        while (start <= last) {
            val end = minOf(start + 29, last)
            val chip = com.google.android.material.chip.Chip(activity, null, com.google.android.material.R.attr.chipStyle)
            chip.text = "$start-$end"
            chip.isCheckable = true
            chip.isChecked = start == shown
            chip.setTextColor(Color.WHITE)
            chip.chipBackgroundColor = ColorStateList(
                arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf()),
                intArrayOf(activity.getColor(R.color.accent), activity.getColor(R.color.field)),
            )
            val pageStart = start
            chip.setOnClickListener { renderEpisodePage(series, pageStart) }
            group.addView(chip)
            start += 30
        }
        renderEpisodePage(series, shown)
    }

    private fun renderEpisodePage(series: HongguoCatalog.SeriesInfo, start: Int) {
        val slice = series.episodes.filter { it.index in start until start + 30 }
        val list = binding.pageList.detailEpisodeList
        list.removeAllViews()
        val inflater = activity.layoutInflater
        for (chunk in slice.chunked(6)) {
            val line = LinearLayout(activity)
            line.orientation = LinearLayout.HORIZONTAL
            list.addView(
                line,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            for (episode in chunk) {
                val row = ItemEpisodeBinding.inflate(inflater, line, true)
                row.episodeButton.text = episode.index.toString()
                if (episode.index == library.entry(series.id)?.episode) {
                    row.episodeButton.backgroundTintList =
                        ColorStateList.valueOf(activity.getColor(R.color.accent))
                }
                row.episodeButton.setOnClickListener { player.play(series, episode) }
            }
            repeat(6 - chunk.size) {
                line.addView(
                    View(activity),
                    LinearLayout.LayoutParams(0, 0, 1f),
                )
            }
        }
    }

    /** Stop playing, keeping the place; called when the app goes out of sight. */
    fun closePlayer() = player.close()

    private fun dp(value: Int): Int = (value * activity.resources.displayMetrics.density).toInt()
}
