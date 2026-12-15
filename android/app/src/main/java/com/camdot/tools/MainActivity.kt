package com.camdot.tools

import android.app.DownloadManager
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.view.LayoutInflater
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import com.google.android.material.bottomsheet.BottomSheetBehavior
import com.google.android.material.bottomsheet.BottomSheetDialog
import com.camdot.tools.databinding.ActivityMainBinding
import com.camdot.tools.databinding.SheetEpisodesBinding
import com.camdot.tools.databinding.ItemDownloadBinding
import com.camdot.tools.databinding.ItemEpisodeBinding
import com.camdot.tools.databinding.ItemRankBinding
import com.camdot.tools.databinding.ItemSeriesBinding

class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private val downloader by lazy { MovieDownloader(applicationContext) }
    private val catalog = HongguoCatalog()
    private var selectedCategory = "all"
    private var categoryPage = 1
    private val downloadTasks = mutableListOf<MovieDownloader.DownloadRow>()
    private var currentSeries: HongguoCatalog.SeriesInfo? = null
    private var batchLeft = 0
    private var detailOpen = false
    private var searchOpen = false
    private var playerOpen = false
    private var player: ExoPlayer? = null
    private var episodeSheet: BottomSheetDialog? = null
    private var sheetBinding: SheetEpisodesBinding? = null
    private val handler = Handler(Looper.getMainLooper())
    private val ids = mutableListOf<Long>()
    private val tick = Runnable {
        render()
        if (hasActive()) handler.postDelayed(tickRunnable(), 1000)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)
        loadIds()
        setSupportActionBar(binding.toolbar)
        binding.nav.setOnItemSelectedListener { item ->
            showPage(item.itemId)
            true
        }
        setupCategories()
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                when {
                    playerOpen -> closePlayer()
                    detailOpen -> showBrowse()
                    searchOpen -> closeSearch()
                    else -> {
                        isEnabled = false
                        onBackPressedDispatcher.onBackPressed()
                    }
                }
            }
        })
        binding.pageList.openSearch.setOnClickListener { openSearch() }
        binding.pageList.pullRefresh.onRefresh = { loadHome(quiet = true) }
        binding.pageSearch.pullRefresh.onRefresh = { refreshSearch() }
        binding.pageSearch.btnSearchBack.setOnClickListener { closeSearch() }
        binding.pageSearch.btnRefresh.setOnClickListener { showDiscover() }
        binding.pageSearch.btnSearch.setOnClickListener { runSearch() }
        binding.pageSearch.queryInput.setOnEditorActionListener { _, actionId, _ ->
            if (actionId == android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH) {
                runSearch()
                true
            } else {
                false
            }
        }
        binding.pageList.btnDetailBack.setOnClickListener { showBrowse() }
        binding.pagePlayer.btnPlayerBack.setOnClickListener { closePlayer() }
        binding.pageList.btnDownloadFooter.setOnClickListener { downloadAll() }
        binding.pageMovie.btnDownload.setOnClickListener { startDownload(fromShare = false) }
        showPage(R.id.nav_list)
        if (!handleIncomingIntent(intent)) loadHome()
        render()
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
            val tab = android.widget.TextView(this)
            tab.text = getString(label)
            tab.tag = id
            val pad = (12 * resources.displayMetrics.density).toInt()
            tab.setPadding(pad, pad / 3, pad, pad / 2)
            tab.setOnClickListener { selectCategory(id) }
            channelRow.addView(tab)
        }
        styleChannels()
    }

    private fun selectCategory(id: String) {
        if (id == selectedCategory && categoryPage == 1) return
        selectedCategory = id
        categoryPage = 1
        styleChannels()
        loadHome()
    }

    private fun styleChannels() {
        val row = binding.pageList.channelTabs
        for (i in 0 until row.childCount) {
            val tab = row.getChildAt(i) as? android.widget.TextView ?: continue
            val on = tab.tag == selectedCategory
            tab.setTextColor(if (on) Color.WHITE else 0xFF8E8E93.toInt())
            tab.textSize = if (on) 22f else 16f
            tab.setTypeface(null, if (on) Typeface.BOLD else Typeface.NORMAL)
        }
    }

    private fun showPage(itemId: Int) {
        closePlayer()
        detailOpen = false
        searchOpen = false
        episodeSheet?.dismiss()
        binding.pageList.detailPanel.visibility = android.view.View.GONE
        binding.pageList.browseGroup.visibility = android.view.View.VISIBLE
        binding.pageSearch.root.visibility = android.view.View.GONE
        binding.pageList.root.visibility = if (itemId == R.id.nav_list) android.view.View.VISIBLE else android.view.View.GONE
        binding.pageMovie.root.visibility = if (itemId == R.id.nav_movie) android.view.View.VISIBLE else android.view.View.GONE
        binding.pageDownloads.root.visibility = if (itemId == R.id.nav_downloads) android.view.View.VISIBLE else android.view.View.GONE
        if (itemId == R.id.nav_list) showHomeChrome() else showSectionChrome(itemId)
        if (binding.nav.selectedItemId != itemId) {
            binding.nav.selectedItemId = itemId
        }
    }

    private fun showHomeChrome() {
        if (searchOpen || detailOpen) return
        binding.appBar.visibility = android.view.View.GONE
        binding.nav.visibility = android.view.View.VISIBLE
        binding.toolbar.navigationIcon = null
        binding.toolbar.setNavigationOnClickListener(null)
    }

    private fun showSectionChrome(itemId: Int) {
        binding.appBar.visibility = android.view.View.VISIBLE
        binding.nav.visibility = android.view.View.VISIBLE
        binding.toolbar.navigationIcon = null
        binding.toolbar.setNavigationOnClickListener(null)
        binding.toolbar.title = getString(R.string.app_name)
        binding.toolbar.subtitle = getString(
            when (itemId) {
                R.id.nav_movie -> R.string.subtitle_movie
                R.id.nav_downloads -> R.string.subtitle_downloads
                else -> R.string.subtitle_list
            },
        )
    }

    private fun openSearch() {
        searchOpen = true
        detailOpen = false
        episodeSheet?.dismiss()
        binding.pageList.detailPanel.visibility = android.view.View.GONE
        binding.appBar.visibility = android.view.View.GONE
        binding.nav.visibility = android.view.View.GONE
        binding.pageList.root.visibility = android.view.View.GONE
        binding.pageMovie.root.visibility = android.view.View.GONE
        binding.pageDownloads.root.visibility = android.view.View.GONE
        binding.pageSearch.root.visibility = android.view.View.VISIBLE
        binding.pageSearch.queryInput.requestFocus()
        showDiscover()
    }

    private fun closeSearch() {
        searchOpen = false
        binding.pageSearch.root.visibility = android.view.View.GONE
        binding.pageList.root.visibility = android.view.View.VISIBLE
        showHomeChrome()
    }

    override fun onStart() {
        super.onStart()
        render()
        if (hasActive()) scheduleTick()
    }

    override fun onStop() {
        handler.removeCallbacksAndMessages(null)
        if (playerOpen) closePlayer()
        super.onStop()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIncomingIntent(intent)
    }

    private fun handleIncomingIntent(intent: Intent?): Boolean {
        if (intent == null) return false
        val shared = when (intent.action) {
            Intent.ACTION_SEND -> intent.getStringExtra(Intent.EXTRA_TEXT)
            Intent.ACTION_VIEW -> intent.dataString
            else -> null
        }?.trim().orEmpty()
        if (HongguoCatalog.seriesIdOf(shared) != null) {
            showPage(R.id.nav_list)
            openDetail(shared)
            return true
        }
        if (shared.startsWith("http://") || shared.startsWith("https://")) {
            showPage(R.id.nav_movie)
            binding.pageMovie.movieInput.setText(shared)
            startDownload(fromShare = true)
            return true
        }
        return false
    }

    private fun loadHome(quiet: Boolean = false) {
        if (!quiet) showPosterSkeleton(binding.pageList.seriesList)
        binding.pageList.pullRefresh.isRefreshing = true
        catalog.browse(selectedCategory, categoryPage) { result ->
            if (isDestroyed) return@browse
            binding.pageList.pullRefresh.isRefreshing = false
            when (result) {
                is HongguoCatalog.Lookup.Results -> showSeries(result.hits, result.hasMore)
                is HongguoCatalog.Lookup.SeriesReady -> showEpisodes(result.series)
                HongguoCatalog.Lookup.Empty -> {
                    clearHongguoLists()
                    toast(R.string.search_empty)
                }
                HongguoCatalog.Lookup.Failed -> {
                    clearHongguoLists()
                    toast(R.string.list_failed)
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
        binding.pageSearch.guessHeader.visibility = android.view.View.VISIBLE
        binding.pageSearch.guessList.visibility = android.view.View.VISIBLE
        binding.pageSearch.hotTitle.visibility = android.view.View.VISIBLE
        binding.pageSearch.hotList.visibility = android.view.View.VISIBLE
        binding.pageSearch.resultList.visibility = android.view.View.GONE
        binding.pageSearch.searchStatus.visibility = android.view.View.GONE
        if (!quiet) {
            showPosterSkeleton(binding.pageSearch.guessList)
            showRankSkeleton(binding.pageSearch.hotList)
        }
        binding.pageSearch.pullRefresh.isRefreshing = true
        catalog.discover { board ->
            if (isDestroyed) return@discover
            binding.pageSearch.pullRefresh.isRefreshing = false
            fillGrid(binding.pageSearch.guessList, board.guesses)
            fillHot(board.hot)
            if (board.guesses.isEmpty() && board.hot.isEmpty()) {
                binding.pageSearch.searchStatus.visibility = android.view.View.VISIBLE
                binding.pageSearch.searchStatus.text = getString(R.string.list_failed)
            }
        }
    }

    private fun showSearchResults() {
        binding.pageSearch.guessHeader.visibility = android.view.View.GONE
        binding.pageSearch.guessList.visibility = android.view.View.GONE
        binding.pageSearch.hotTitle.visibility = android.view.View.GONE
        binding.pageSearch.hotList.visibility = android.view.View.GONE
        binding.pageSearch.resultList.visibility = android.view.View.VISIBLE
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
        val input = getSystemService(android.view.inputmethod.InputMethodManager::class.java)
        input?.hideSoftInputFromWindow(binding.pageSearch.queryInput.windowToken, 0)
        showSearchResults()
        if (!quiet) showPosterSkeleton(binding.pageSearch.resultList)
        binding.pageSearch.pullRefresh.isRefreshing = true
        binding.pageSearch.btnSearch.isEnabled = false
        binding.pageSearch.searchStatus.visibility = android.view.View.GONE
        catalog.lookup(text, selectedCategory) { result ->
            if (isDestroyed) return@lookup
            binding.pageSearch.pullRefresh.isRefreshing = false
            binding.pageSearch.btnSearch.isEnabled = true
            when (result) {
                is HongguoCatalog.Lookup.Results -> fillGrid(binding.pageSearch.resultList, result.hits)
                is HongguoCatalog.Lookup.SeriesReady -> showEpisodes(result.series)
                HongguoCatalog.Lookup.Empty -> {
                    binding.pageSearch.resultList.removeAllViews()
                    binding.pageSearch.searchStatus.visibility = android.view.View.VISIBLE
                    binding.pageSearch.searchStatus.text = getString(R.string.search_empty)
                }
                HongguoCatalog.Lookup.Failed -> {
                    binding.pageSearch.resultList.removeAllViews()
                    binding.pageSearch.searchStatus.visibility = android.view.View.VISIBLE
                    binding.pageSearch.searchStatus.text = getString(R.string.list_failed)
                }
            }
        }
    }

    private fun fillHot(hits: List<HongguoCatalog.SeriesHit>) {
        val list = binding.pageSearch.hotList
        list.removeAllViews()
        val inflater = LayoutInflater.from(this)
        hits.forEachIndexed { index, hit ->
            val row = ItemRankBinding.inflate(inflater, list, true)
            row.rank.text = (index + 1).toString()
            row.rank.setTextColor(if (index < 3) 0xFFFF7A1A.toInt() else 0xFF8E8E93.toInt())
            row.cover.clipToOutline = true
            CoverLoader.load(hit.cover, row.cover, row.shimmer)
            row.title.text = hit.title
            row.meta.text = hit.intro.ifBlank {
                if (hit.episodeCount > 0) getString(R.string.series_meta, hit.episodeCount) else ""
            }
            row.root.setOnClickListener { openDetail(hit.id, hit) }
        }
    }

    private fun showPosterSkeleton(container: android.widget.LinearLayout, rows: Int = 2) {
        container.removeAllViews()
        repeat(rows) {
            val line = android.widget.LinearLayout(this)
            line.orientation = android.widget.LinearLayout.HORIZONTAL
            container.addView(
                line,
                android.widget.LinearLayout.LayoutParams(
                    android.view.ViewGroup.LayoutParams.MATCH_PARENT,
                    android.view.ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            repeat(3) {
                val col = android.widget.LinearLayout(this)
                col.orientation = android.widget.LinearLayout.VERTICAL
                val pad = dp(4)
                col.setPadding(pad, pad, pad, pad)
                line.addView(
                    col,
                    android.widget.LinearLayout.LayoutParams(0, android.view.ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                )
                col.addView(shimmerBar(android.view.ViewGroup.LayoutParams.MATCH_PARENT, dp(220)))
                col.addView(shimmerBar(android.view.ViewGroup.LayoutParams.MATCH_PARENT, dp(12), dp(8)))
                col.addView(shimmerBar(dp(72), dp(10), dp(6)))
            }
        }
    }

    private fun showRankSkeleton(container: android.widget.LinearLayout, count: Int = 4) {
        container.removeAllViews()
        repeat(count) {
            val row = android.widget.LinearLayout(this)
            row.orientation = android.widget.LinearLayout.HORIZONTAL
            row.gravity = android.view.Gravity.CENTER_VERTICAL
            val pad = dp(8)
            row.setPadding(pad, pad, pad, pad)
            container.addView(
                row,
                android.widget.LinearLayout.LayoutParams(
                    android.view.ViewGroup.LayoutParams.MATCH_PARENT,
                    android.view.ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            row.addView(shimmerBar(dp(18), dp(18)))
            row.addView(shimmerBar(dp(64), dp(86), start = dp(8)))
            val text = android.widget.LinearLayout(this)
            text.orientation = android.widget.LinearLayout.VERTICAL
            row.addView(
                text,
                android.widget.LinearLayout.LayoutParams(0, android.view.ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                    marginStart = dp(12)
                },
            )
            text.addView(shimmerBar(android.view.ViewGroup.LayoutParams.MATCH_PARENT, dp(14)))
            text.addView(shimmerBar(dp(96), dp(10), dp(8)))
        }
    }

    private fun shimmerBar(width: Int, height: Int, top: Int = 0, start: Int = 0): ShimmerView {
        val view = ShimmerView(this)
        view.layoutParams = android.widget.LinearLayout.LayoutParams(width, height).apply {
            topMargin = top
            marginStart = start
        }
        return view
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    private fun showSeries(hits: List<HongguoCatalog.SeriesHit>, hasMore: Boolean = false) {
        currentSeries = null
        showHomeChrome()
        fillGrid(binding.pageList.seriesList, hits)
        if (!hasMore && categoryPage <= 1) return
        val bar = android.widget.LinearLayout(this)
        bar.orientation = android.widget.LinearLayout.HORIZONTAL
        bar.gravity = android.view.Gravity.CENTER
        if (categoryPage > 1) bar.addView(pageButton(getString(R.string.page_prev)) {
            categoryPage -= 1
            loadHome()
        })
        if (hasMore) bar.addView(pageButton(getString(R.string.page_next)) {
            categoryPage += 1
            loadHome()
        })
        binding.pageList.seriesList.addView(bar)
    }

    private fun pageButton(label: String, onClick: () -> Unit): android.widget.TextView {
        val button = android.widget.TextView(this)
        button.text = label
        button.setTextColor(Color.WHITE)
        button.textSize = 15f
        val pad = dp(14)
        button.setPadding(pad, pad / 2, pad, pad / 2)
        button.setOnClickListener { onClick() }
        return button
    }

    private fun fillGrid(container: android.widget.LinearLayout, hits: List<HongguoCatalog.SeriesHit>) {
        container.removeAllViews()
        val inflater = LayoutInflater.from(this)
        for (chunk in hits.chunked(3)) {
            val line = android.widget.LinearLayout(this)
            line.orientation = android.widget.LinearLayout.HORIZONTAL
            container.addView(
                line,
                android.widget.LinearLayout.LayoutParams(
                    android.view.ViewGroup.LayoutParams.MATCH_PARENT,
                    android.view.ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            for (hit in chunk) {
                val card = ItemSeriesBinding.inflate(inflater, line, true)
                card.cover.clipToOutline = true
                CoverLoader.load(hit.cover, card.cover, card.shimmer)
                card.title.text = hit.title
                card.meta.text = if (hit.episodeCount > 0) {
                    getString(R.string.series_meta, hit.episodeCount)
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
                    android.view.View(this),
                    android.widget.LinearLayout.LayoutParams(0, 0, 1f),
                )
            }
        }
    }

    private fun openDetail(seriesId: String, preview: HongguoCatalog.SeriesHit? = null) {
        binding.pageSearch.root.visibility = android.view.View.GONE
        binding.pageList.root.visibility = android.view.View.VISIBLE
        binding.pageList.browseGroup.visibility = android.view.View.GONE
        binding.pageList.detailPanel.visibility = android.view.View.VISIBLE
        showDetailChrome(preview?.title.orEmpty())
        binding.pageList.detailTitle.text = preview?.title.orEmpty()
        binding.pageList.detailIntro.text = preview?.intro.orEmpty()
        binding.pageList.detailCover.clipToOutline = true
        CoverLoader.load(preview?.cover.orEmpty(), binding.pageList.detailCover, binding.pageList.detailShimmer)
        binding.pageList.detailStatus.visibility = android.view.View.GONE
        binding.pageList.btnDownloadFooter.isEnabled = false
        binding.pageList.btnDownloadFooter.text = ""
        showDetailSkeleton()
        catalog.lookup(seriesId) { result ->
            if (isDestroyed) return@lookup
            if (result is HongguoCatalog.Lookup.SeriesReady) showEpisodes(result.series)
            else {
                binding.pageList.detailRanges.removeAllViews()
                binding.pageList.detailEpisodeList.removeAllViews()
                binding.pageList.detailStatus.visibility = android.view.View.VISIBLE
                binding.pageList.detailStatus.text = getString(R.string.list_failed)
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
            list.addView(shimmerBar(android.view.ViewGroup.LayoutParams.MATCH_PARENT, dp(12)))
            list.addView(shimmerBar(dp(220), dp(12), dp(8)))
        }
        repeat(2) {
            val line = android.widget.LinearLayout(this)
            line.orientation = android.widget.LinearLayout.HORIZONTAL
            list.addView(
                line,
                android.widget.LinearLayout.LayoutParams(
                    android.view.ViewGroup.LayoutParams.MATCH_PARENT,
                    android.view.ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            repeat(6) {
                val block = ShimmerView(this)
                line.addView(
                    block,
                    android.widget.LinearLayout.LayoutParams(0, dp(44), 1f).apply {
                        val gap = dp(4)
                        setMargins(gap, dp(8), gap, 0)
                    },
                )
            }
        }
    }

    private fun showBrowse() {
        episodeSheet?.dismiss()
        detailOpen = false
        binding.pageList.detailPanel.visibility = android.view.View.GONE
        binding.pageList.browseGroup.visibility = android.view.View.VISIBLE
        if (searchOpen) openSearch() else showHomeChrome()
    }

    private fun showDetailChrome(title: String) {
        detailOpen = true
        binding.appBar.visibility = android.view.View.GONE
        binding.nav.visibility = android.view.View.GONE
        binding.toolbar.title = title.ifBlank { getString(R.string.app_name) }
    }

    private fun showEpisodes(series: HongguoCatalog.SeriesInfo) {
        currentSeries = series
        binding.pageList.browseGroup.visibility = android.view.View.GONE
        binding.pageList.detailPanel.visibility = android.view.View.VISIBLE
        binding.pageList.detailTitle.text = series.title
        binding.pageList.detailIntro.text = series.intro
        showDetailChrome(series.title)
        binding.pageList.detailCover.clipToOutline = true
        CoverLoader.load(series.cover, binding.pageList.detailCover, binding.pageList.detailShimmer)
        val note = when (series.source) {
            "app" -> getString(R.string.list_app, series.title, series.episodes.size)
            "web-short" -> getString(R.string.list_web_short, series.title, series.episodes.size, series.total)
            "web" -> getString(R.string.list_web, series.title, series.episodes.size)
            else -> getString(R.string.list_none)
        }
        binding.pageList.detailStatus.visibility = android.view.View.VISIBLE
        binding.pageList.detailStatus.text = note
        binding.pageList.btnDownloadFooter.isEnabled = series.episodes.isNotEmpty()
        binding.pageList.btnDownloadFooter.text = getString(R.string.download_count, series.episodes.size)
        buildRanges(series)
    }

    private fun buildRanges(series: HongguoCatalog.SeriesInfo) {
        val group = binding.pageList.detailRanges
        group.removeAllViews()
        if (series.episodes.isEmpty()) {
            binding.pageList.detailEpisodeList.removeAllViews()
            return
        }
        val last = series.episodes.maxOf { it.index }
        var start = 1
        var first = true
        while (start <= last) {
            val end = minOf(start + 29, last)
            val chip = com.google.android.material.chip.Chip(this, null, com.google.android.material.R.attr.chipStyle)
            chip.text = "$start-$end"
            chip.isCheckable = true
            chip.isChecked = first
            chip.setTextColor(Color.WHITE)
            chip.chipBackgroundColor = ColorStateList(
                arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf()),
                intArrayOf(0xFFFF7A1A.toInt(), 0xFF2A2A2A.toInt()),
            )
            val pageStart = start
            chip.setOnClickListener { renderEpisodePage(series, pageStart) }
            group.addView(chip)
            first = false
            start += 30
        }
        renderEpisodePage(series, 1)
    }

    private fun renderEpisodePage(series: HongguoCatalog.SeriesInfo, start: Int) {
        val slice = series.episodes.filter { it.index in start until start + 30 }
        val list = binding.pageList.detailEpisodeList
        list.removeAllViews()
        val inflater = LayoutInflater.from(this)
        for (chunk in slice.chunked(6)) {
            val line = android.widget.LinearLayout(this)
            line.orientation = android.widget.LinearLayout.HORIZONTAL
            list.addView(
                line,
                android.widget.LinearLayout.LayoutParams(
                    android.view.ViewGroup.LayoutParams.MATCH_PARENT,
                    android.view.ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            for (episode in chunk) {
                val row = ItemEpisodeBinding.inflate(inflater, line, true)
                row.episodeButton.text = episode.index.toString()
                row.episodeButton.setOnClickListener { watchEpisode(series, episode) }
            }
            repeat(6 - chunk.size) {
                line.addView(
                    android.view.View(this),
                    android.widget.LinearLayout.LayoutParams(0, 0, 1f),
                )
            }
        }
    }

    private fun showEpisodeSheet(series: HongguoCatalog.SeriesInfo) {
        episodeSheet?.dismiss()
        val dialog = BottomSheetDialog(this)
        val sheet = SheetEpisodesBinding.inflate(layoutInflater)
        sheetBinding = sheet
        dialog.setContentView(sheet.root)
        sheet.sheetTitle.text = getString(R.string.episode_sheet_title)
        sheet.sheetStatus.text = getString(R.string.series_meta, series.episodes.size)
        sheet.sheetDownload.text = getString(R.string.download_count, series.episodes.size)
        sheet.sheetDownload.setOnClickListener { downloadAll() }
        val inflater = LayoutInflater.from(this)
        for (chunk in series.episodes.chunked(4)) {
            val line = android.widget.LinearLayout(this)
            line.orientation = android.widget.LinearLayout.HORIZONTAL
            sheet.sheetEpisodeList.addView(
                line,
                android.widget.LinearLayout.LayoutParams(
                    android.view.ViewGroup.LayoutParams.MATCH_PARENT,
                    android.view.ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            for (episode in chunk) {
                val row = ItemEpisodeBinding.inflate(inflater, line, true)
                row.episodeButton.text = getString(R.string.episode_chip, episode.index)
                row.episodeButton.setOnClickListener { watchEpisode(series, episode) }
            }
            repeat(4 - chunk.size) {
                line.addView(
                    android.view.View(this),
                    android.widget.LinearLayout.LayoutParams(0, 0, 1f),
                )
            }
        }
        dialog.setOnShowListener {
            val panel = dialog.findViewById<android.widget.FrameLayout>(
                com.google.android.material.R.id.design_bottom_sheet,
            ) ?: return@setOnShowListener
            panel.layoutParams.height = (resources.displayMetrics.heightPixels * 0.78f).toInt()
            BottomSheetBehavior.from(panel).apply {
                state = BottomSheetBehavior.STATE_EXPANDED
                skipCollapsed = true
            }
        }
        dialog.setOnDismissListener {
            if (episodeSheet === dialog) {
                episodeSheet = null
                sheetBinding = null
            }
        }
        episodeSheet = dialog
        dialog.show()
    }

    private fun watchEpisode(series: HongguoCatalog.SeriesInfo, episode: HongguoCatalog.Episode) {
        playerOpen = true
        episodeSheet?.dismiss()
        binding.nav.visibility = android.view.View.GONE
        binding.pagePlayer.root.visibility = android.view.View.VISIBLE
        binding.pagePlayer.playerStatus.visibility = android.view.View.VISIBLE
        binding.pagePlayer.playerStatus.text = getString(R.string.watch_loading)
        catalog.playUrl(series.id, episode.vid) { url ->
            if (isDestroyed || !playerOpen) return@playUrl
            if (url == null) {
                binding.pagePlayer.playerStatus.text = getString(R.string.episode_locked)
                return@playUrl
            }
            startPlayer(url)
        }
    }

    private fun startPlayer(url: String) {
        releasePlayer()
        val dataSource = DefaultHttpDataSource.Factory()
            .setUserAgent("Mozilla/5.0")
            .setDefaultRequestProperties(mapOf("Referer" to "https://hongguoduanju.com/"))
        val exo = ExoPlayer.Builder(this)
            .setMediaSourceFactory(DefaultMediaSourceFactory(dataSource))
            .build()
        exo.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                if (playbackState == Player.STATE_READY) {
                    binding.pagePlayer.playerStatus.visibility = android.view.View.GONE
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                binding.pagePlayer.playerStatus.visibility = android.view.View.VISIBLE
                binding.pagePlayer.playerStatus.text = getString(R.string.episode_locked)
            }
        })
        binding.pagePlayer.playerView.player = exo
        exo.setMediaItem(MediaItem.fromUri(url))
        exo.prepare()
        exo.playWhenReady = true
        player = exo
    }

    private fun closePlayer() {
        if (!playerOpen && player == null && binding.pagePlayer.root.visibility != android.view.View.VISIBLE) return
        playerOpen = false
        releasePlayer()
        binding.pagePlayer.playerStatus.visibility = android.view.View.GONE
        binding.pagePlayer.root.visibility = android.view.View.GONE
        if (detailOpen || searchOpen) binding.nav.visibility = android.view.View.GONE
    }

    private fun releasePlayer() {
        binding.pagePlayer.playerView.player = null
        player?.release()
        player = null
    }

    private fun downloadEpisode(series: HongguoCatalog.SeriesInfo, episode: HongguoCatalog.Episode) {
        sheetBinding?.sheetStatus?.text = getString(R.string.fetching_list)
        catalog.playUrl(series.id, episode.vid) { url ->
            if (isDestroyed) return@playUrl
            if (url == null) {
                sheetBinding?.sheetStatus?.text = getString(R.string.episode_locked)
                return@playUrl
            }
            val title = "${series.title} E${episode.index}"
            downloader.startKnown(url, title, "https://hongguoduanju.com/") { result ->
                if (isDestroyed) return@startKnown
                acceptDownload(result)
            }
        }
    }

    private fun downloadAll() {
        val series = currentSeries ?: return
        if (series.episodes.isEmpty() || batchLeft > 0) return
        val pending = series.episodes.toMutableList()
        batchLeft = pending.size
        var started = 0
        var skipped = 0
        val taskIds = pending.associate { episode ->
            episode.vid to -((series.id + ":" + episode.vid).hashCode().toLong() and 0x7fffffffL)
        }
        downloadTasks.removeAll { row -> taskIds.containsValue(row.id) }
        for (episode in pending) {
            val taskId = taskIds.getValue(episode.vid)
            downloadTasks.add(
                0,
                MovieDownloader.DownloadRow(
                    id = taskId,
                    title = "${series.title} E${episode.index}",
                    status = DownloadManager.STATUS_PENDING,
                    progress = 0,
                    knownSize = false,
                ),
            )
        }
        render()
        fun mark(taskId: Long, status: Int) {
            val index = downloadTasks.indexOfFirst { it.id == taskId }
            if (index < 0) return
            val row = downloadTasks[index]
            downloadTasks[index] = row.copy(status = status, progress = if (status == DownloadManager.STATUS_SUCCESSFUL) 100 else 0)
        }
        fun next() {
            val episode = pending.removeFirstOrNull()
            if (episode == null) {
                batchLeft = 0
                sheetBinding?.sheetStatus?.text = getString(R.string.download_batch, started, skipped)
                render()
                return
            }
            val taskId = taskIds.getValue(episode.vid)
            catalog.playUrl(series.id, episode.vid) { url ->
                if (isDestroyed) return@playUrl
                if (url == null) {
                    skipped += 1
                    mark(taskId, DownloadManager.STATUS_FAILED)
                    render()
                    next()
                    return@playUrl
                }
                val title = "${series.title} E${episode.index}"
                downloader.startKnown(url, title, "https://hongguoduanju.com/") { result ->
                    if (isDestroyed) return@startKnown
                    if (result is MovieDownloader.StartResult.Queued) {
                        ids.add(0, result.id)
                        saveIds()
                        downloadTasks.removeAll { it.id == taskId }
                        started += 1
                        scheduleTick()
                    } else {
                        skipped += 1
                        mark(taskId, DownloadManager.STATUS_FAILED)
                    }
                    render()
                    next()
                }
            }
        }
        sheetBinding?.sheetStatus?.text = getString(R.string.fetching_list)
        next()
    }

    private fun acceptDownload(result: MovieDownloader.StartResult) {
        when (result) {
            is MovieDownloader.StartResult.Queued -> {
                ids.add(0, result.id)
                saveIds()
                binding.pageMovie.statusLine.text = getString(R.string.queued)
                showPage(R.id.nav_downloads)
                scheduleTick()
            }
            is MovieDownloader.StartResult.Failed -> {
                val message = when (result.reason) {
                    MovieDownloader.Fail.BAD_URL -> R.string.invalid_url
                    MovieDownloader.Fail.NO_VIDEO -> R.string.episode_locked
                    MovieDownloader.Fail.NETWORK -> R.string.network_error
                }
                binding.pageMovie.statusLine.text = getString(message)
                toast(message)
            }
        }
        render()
    }

    private fun clearHongguoLists() {
        currentSeries = null
        showBrowse()
        binding.pageList.seriesList.removeAllViews()
        binding.pageList.detailEpisodeList.removeAllViews()
        episodeSheet?.dismiss()
    }

    private fun startDownload(fromShare: Boolean) {
        val url = binding.pageMovie.movieInput.text?.toString()?.trim().orEmpty()
        if (!url.startsWith("http://") && !url.startsWith("https://")) {
            if (!fromShare) toast(R.string.invalid_url)
            return
        }
        binding.pageMovie.btnDownload.isEnabled = false
        binding.pageMovie.statusLine.text = getString(R.string.resolving)
        downloader.start(url) { result ->
            if (isDestroyed) return@start
            binding.pageMovie.btnDownload.isEnabled = true
            when (result) {
                is MovieDownloader.StartResult.Queued -> {
                    ids.add(0, result.id)
                    saveIds()
                    binding.pageMovie.statusLine.text = getString(R.string.queued)
                    showPage(R.id.nav_downloads)
                    scheduleTick()
                }
                is MovieDownloader.StartResult.Failed -> {
                    binding.pageMovie.statusLine.text = when (result.reason) {
                        MovieDownloader.Fail.BAD_URL -> getString(R.string.invalid_url)
                        MovieDownloader.Fail.NO_VIDEO -> getString(R.string.no_video)
                        MovieDownloader.Fail.NETWORK -> getString(R.string.network_error)
                    }
                }
            }
            render()
        }
    }

    private fun render() {
        val saved = downloader.snapshot(ids)
        val savedIds = saved.map { it.id }.toSet()
        val rows = downloadTasks.filter { it.id !in savedIds } + saved
        binding.pageDownloads.emptyDownloads.visibility = if (rows.isEmpty()) android.view.View.VISIBLE else android.view.View.GONE
        binding.pageDownloads.downloadList.removeAllViews()
        val inflater = LayoutInflater.from(this)
        for (row in rows) {
            val item = ItemDownloadBinding.inflate(inflater, binding.pageDownloads.downloadList, true)
            item.title.text = row.title
            item.detail.text = statusText(row)
            item.progress.isIndeterminate = row.status == DownloadManager.STATUS_RUNNING && !row.knownSize
            item.progress.progress = when (row.status) {
                DownloadManager.STATUS_SUCCESSFUL -> 100
                else -> row.progress
            }
        }
    }

    private fun statusText(row: MovieDownloader.DownloadRow): String = when (row.status) {
        DownloadManager.STATUS_PENDING -> getString(R.string.status_pending)
        DownloadManager.STATUS_RUNNING ->
            if (row.knownSize) getString(R.string.status_running, row.progress)
            else getString(R.string.status_running_unknown)
        DownloadManager.STATUS_PAUSED -> getString(R.string.status_paused)
        DownloadManager.STATUS_SUCCESSFUL -> getString(R.string.status_done)
        else -> getString(R.string.status_failed)
    }

    private fun hasActive(): Boolean {
        val rows = downloader.snapshot(ids)
        return rows.any {
            it.status == DownloadManager.STATUS_PENDING ||
                it.status == DownloadManager.STATUS_RUNNING ||
                it.status == DownloadManager.STATUS_PAUSED
        }
    }

    private fun scheduleTick() {
        handler.removeCallbacksAndMessages(null)
        handler.post(tick)
    }

    private fun tickRunnable(): Runnable = tick

    private fun loadIds() {
        val raw = getPreferences(Context.MODE_PRIVATE).getString(PREF_IDS, "").orEmpty()
        ids.clear()
        raw.split(',').mapNotNull { it.toLongOrNull() }.forEach { ids += it }
    }

    private fun saveIds() {
        getPreferences(Context.MODE_PRIVATE).edit()
            .putString(PREF_IDS, ids.joinToString(","))
            .apply()
    }

    private fun toast(resId: Int) {
        Toast.makeText(this, resId, Toast.LENGTH_SHORT).show()
    }

    companion object {
        private const val PREF_IDS = "download_ids"
    }
}
