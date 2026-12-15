package com.camdot.tools.ui

import android.content.ClipboardManager
import android.os.Handler
import android.os.Looper
import android.text.format.Formatter
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.children
import androidx.core.widget.doAfterTextChanged
import androidx.lifecycle.ViewModel
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.camdot.tools.CoverLoader
import com.camdot.tools.MainActivity
import com.camdot.tools.R
import com.camdot.tools.databinding.ItemCardBinding
import com.camdot.tools.databinding.ItemFoundBinding
import com.camdot.tools.databinding.ItemQualityBinding
import com.camdot.tools.databinding.PageDownloadBinding
import com.camdot.tools.databinding.PageStartBinding
import com.camdot.tools.databinding.SheetFoundBinding
import com.camdot.tools.engine.DownloadEngine
import com.camdot.tools.engine.EngineException
import com.camdot.tools.engine.Found
import com.camdot.tools.engine.Quality
import com.camdot.tools.engine.Variant
import com.google.android.material.bottomsheet.BottomSheetBehavior
import com.google.android.material.bottomsheet.BottomSheetDialog
import com.google.android.material.chip.Chip
import java.util.concurrent.Executors

/** The videos found behind the links so far. Outlives a screen rotation. */
class DownloadModel : ViewModel() {
    data class Row(val found: Found, val checked: Boolean = true)

    var rows = emptyList<Row>()
        private set
    var waiting = 0
        private set

    /** The links being looked behind, [waiting] of them still to come. */
    var links = emptyList<String>()
        private set

    val problems = mutableListOf<String>()
    var onChange: (() -> Unit)? = null

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private var round = 0 // Goes up on Stop, so late answers are dropped.

    /** Whether the full screen for links is up. */
    var isOpen = false
        private set

    /** Whether the sheet to choose from is wanted. */
    var sheetOpen = false
        private set
    private var target: String? = null // The one video the sheet is for; null for all of them.

    /** What the sheet is about. */
    val offered: List<Row> get() = target?.let { url -> rows.filter { it.found.url == url } } ?: rows
    private var chosen = "" // Empty until the user picks one.

    /** One video, and the site says which sizes it has. */
    val exact: Boolean get() = !offered.singleOrNull()?.found?.variants.isNullOrEmpty()

    /** What can be chosen: what the one video has, or general limits for a batch. */
    val choices: List<Variant>
        get() = offered.singleOrNull()?.found?.variants?.takeIf { it.isNotEmpty() }
            ?: Quality.ALL.map { Variant(it, 0) }

    /** The user's choice, else the one nearest to the quality in Settings. */
    val quality: String
        get() = choices.map { it.quality }.let { names ->
            chosen.takeIf { it in names } ?: Quality.nearest(DownloadEngine.settings.quality, names)
        }

    val checked: List<Found> get() = offered.filter { it.checked || target != null }.map { it.found }

    /** Look behind each link in [text], one after another, instead of what was there; returns how many links it held. */
    fun extract(text: String): Int {
        val links = linksIn(text)
        if (links.isEmpty()) return 0
        clear()
        stop()
        this.links = links
        waiting = links.size
        val mine = round
        for (link in links) {
            io.execute {
                if (mine != round) return@execute
                val result = runCatching { DownloadEngine.probe(link) }
                main.post { if (mine == round) finish(link, result) }
            }
        }
        onChange?.invoke()
        return links.size
    }

    private fun finish(link: String, result: Result<List<Found>>) {
        waiting -= 1
        result.onSuccess { add(it) }.onFailure { error ->
            val reason = (error as? EngineException)?.message ?: "Could not read this link."
            problems += "${hostOf(link)}: $reason"
        }
        onChange?.invoke()
    }

    /** Put found videos in the list, all ticked. */
    private fun add(found: List<Found>) {
        val known = rows.mapTo(HashSet()) { it.found.url }
        rows = rows + found.filter { known.add(it.url) }.map { Row(it) }
        onChange?.invoke()
    }

    /** Choose from these instead of what was there. */
    fun show(found: List<Found>) {
        clear()
        stop()
        add(found)
        showFound(true)
    }

    fun open(on: Boolean) {
        isOpen = on
        onChange?.invoke()
    }

    /** Open the sheet for one video, or for all when [url] is null. */
    fun showFound(on: Boolean, url: String? = null) {
        target = url
        chosen = ""
        sheetOpen = on && offered.isNotEmpty()
        onChange?.invoke()
    }

    fun choose(quality: String) {
        chosen = quality
        onChange?.invoke()
    }

    fun toggle(url: String) = change { if (it.found.url == url) it.copy(checked = !it.checked) else it }

    fun checkAll(on: Boolean) = change { it.copy(checked = on) }

    /** These are being downloaded: the rest stays to choose from. */
    fun remove(found: List<Found>) {
        val gone = found.mapTo(HashSet()) { it.url }
        rows = rows.filterNot { it.found.url in gone }
        showFound(false)
    }

    fun clear() {
        rows = emptyList()
        links = emptyList()
        problems.clear()
        chosen = ""
        sheetOpen = false
        onChange?.invoke()
    }

    /** Look no further; what was found by now can be chosen from. */
    fun stop() {
        round += 1
        waiting = 0
        onChange?.invoke()
    }

    private fun change(each: (Row) -> Row) {
        rows = rows.map(each)
        onChange?.invoke()
    }

    override fun onCleared() {
        io.shutdownNow()
    }

    companion object {
        private val LINK = Regex("""https?://[^\s<>"'，。、]+""")

        fun linksIn(text: String): List<String> {
            val links = LINK.findAll(text).map { it.value.trimEnd('.', ',', ';', ')', ']', '!') }
            return links.distinct().toList()
        }
    }
}

/**
 * The Download page. Its link box opens a full screen to put links in; Get closes that, and the page
 * shows a loader, then a card for each video. Download on a card opens a sheet with its qualities.
 */
class DownloadScreen(
    private val activity: MainActivity,
    private val page: PageDownloadBinding,
    private val start: PageStartBinding,
    private val model: DownloadModel,
) {
    private val history = TextHistory()
    private var shown = false
    private var sheet: FoundSheet? = null
    private val cards = CardAdapter { model.showFound(true, it) }

    init {
        start.linkBox.setOnClickListener { model.open(true) }
        start.btnStop.setOnClickListener { model.stop() }
        start.cards.layoutManager = LinearLayoutManager(activity)
        start.cards.adapter = cards
        start.cards.itemAnimator = null
        start.btnAll.setOnClickListener { model.showFound(true) }
        page.btnClose.setOnClickListener { close() }
        page.btnPaste.setOnClickListener { paste() }
        page.btnClear.setOnClickListener { page.linkInput.setText("") }
        page.btnUndo.setOnClickListener { write(history.undo()) }
        page.btnRedo.setOnClickListener { write(history.redo()) }
        page.btnKeyboard.setOnClickListener {
            if (keyboardUp()) activity.hideKeyboard(page.linkInput) else activity.showKeyboard(page.linkInput)
        }
        page.linkInput.doAfterTextChanged {
            history.changed(it?.toString().orEmpty())
            showTyped()
        }
        page.btnGet.setOnClickListener { get() }
        model.onChange = ::render
        showTyped()
        // The sheet needs a window, and this one is not up yet.
        page.root.post(::render)
    }

    /** Get [text] at once; while others are being looked at, it joins them. */
    fun get(text: String) {
        val before = if (model.waiting > 0) model.links else emptyList()
        page.linkInput.setText((before + text).joinToString("\n"))
        get()
    }

    /** Close the full screen; false when it was not open. */
    fun close(): Boolean {
        if (!model.isOpen) return false
        activity.hideKeyboard(page.linkInput)
        model.open(false)
        return true
    }

    /** The window is going away; the sheet opens again in the next one. */
    fun closeSheet() {
        sheet?.dismiss()
        sheet = null
    }

    private fun get() {
        if (model.extract(page.linkInput.text?.toString().orEmpty()) == 0) {
            activity.toast(R.string.invalid_url)
            return
        }
        close()
        activity.showPage(R.id.nav_download)
    }

    private fun write(text: String) {
        page.linkInput.setText(text)
        page.linkInput.setSelection(text.length)
    }

    private fun keyboardUp(): Boolean =
        ViewCompat.getRootWindowInsets(page.root)?.isVisible(WindowInsetsCompat.Type.ime()) == true

    /** What depends on the text: the counter and which buttons would do something. */
    private fun showTyped() {
        val text = page.linkInput.text?.toString().orEmpty()
        val links = DownloadModel.linksIn(text).size
        page.linkCount.text = activity.resources.getQuantityString(R.plurals.links, links, links)
        enable(page.btnGet, links > 0)
        enable(page.btnUndo, history.canUndo)
        enable(page.btnRedo, history.canRedo)
        enable(page.btnClear, text.isNotEmpty())
    }

    private fun enable(button: View, on: Boolean) {
        button.isEnabled = on
        button.alpha = if (on) 1f else 0.35f
    }

    /** Add the copied links below what is there. */
    private fun paste() {
        val clip = activity.getSystemService(ClipboardManager::class.java).primaryClip
        val text = clip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(activity)?.toString().orEmpty()
        val links = DownloadModel.linksIn(text)
        if (links.isEmpty()) {
            activity.toast(R.string.clipboard_empty)
            return
        }
        val before = page.linkInput.text?.toString().orEmpty().trim()
        write((listOf(before) + links).filter { it.isNotEmpty() }.joinToString("\n"))
    }

    private fun download() {
        val wanted = model.checked
        if (!activity.download(wanted, model.quality)) return
        model.remove(wanted)
        if (model.rows.isEmpty() && model.waiting == 0) {
            page.linkInput.setText("")
            model.clear()
        }
    }

    /** Slide up over the app, or back down. */
    private fun slide(up: Boolean) {
        if (shown == up) return
        shown = up
        val view = page.root
        val height = (view.parent as View).height.toFloat() // 0 while the window is still being built.
        view.animate().cancel()
        if (up) {
            view.visibility = View.VISIBLE
            view.translationY = height
            view.animate().translationY(0f).setDuration(SLIDE_MS).withEndAction {
                // An empty page is there to be typed on.
                if (model.isOpen && page.linkInput.text.isNullOrEmpty()) {
                    activity.showKeyboard(page.linkInput)
                }
            }
        } else {
            view.animate().translationY(height).setDuration(SLIDE_MS).withEndAction { view.visibility = View.GONE }
        }
        activity.coverWindow(up)
    }

    fun render() {
        if (activity.isFinishing || activity.isDestroyed) return
        slide(model.isOpen)
        val busy = model.waiting > 0
        val rows = model.rows
        val total = model.links.size
        val problems = model.problems.joinToString("\n")
        start.linkBox.text = page.linkInput.text?.toString()?.trim().orEmpty()
            .ifEmpty { activity.getString(R.string.link_box) }
        start.loader.visibility = visible(busy)
        cards.submitList(rows)
        start.status.text = problems
        start.status.visibility = visible(problems.isNotEmpty())
        start.btnAll.visibility = visible(!busy && rows.size > 1)
        start.btnAll.text = activity.getString(R.string.download_all, rows.size)
        if (busy) {
            start.loadTitle.text = activity.resources.getQuantityString(R.plurals.extracting, total, total)
            start.loadDetail.text = when {
                total == 1 -> hostOf(model.links.first())
                else -> activity.getString(R.string.load_progress, total - model.waiting, total, rows.size)
            }
        }
        // Links load on the Download page, so their sheet waits there; episodes of a drama open theirs anywhere.
        val here = model.links.isEmpty() || start.root.visibility == View.VISIBLE
        if (model.sheetOpen && here && !model.isOpen) {
            (sheet ?: FoundSheet(activity, model, ::download).also { sheet = it }).render()
        } else {
            closeSheet()
        }
    }

    private companion object {
        const val SLIDE_MS = 220L
    }
}

private fun visible(on: Boolean) = if (on) View.VISIBLE else View.GONE

/** What was found: tick the videos of a batch, choose the quality, download. */
private class FoundSheet(
    private val activity: MainActivity,
    private val model: DownloadModel,
    download: () -> Unit,
) {
    private val view = SheetFoundBinding.inflate(activity.layoutInflater)
    private val dialog = BottomSheetDialog(activity)
    private val adapter = FoundAdapter(model::toggle)
    private var choices = emptyList<Variant>()

    init {
        view.foundList.layoutManager = LinearLayoutManager(activity)
        view.foundList.adapter = adapter
        view.foundList.itemAnimator = null
        view.checkAll.setOnClickListener { model.checkAll(view.checkAll.isChecked) }
        view.btnAdd.setOnClickListener { download() }
        dialog.setContentView(view.root)
        dialog.behavior.skipCollapsed = true
        dialog.behavior.state = BottomSheetBehavior.STATE_EXPANDED
        dialog.setOnCancelListener { model.showFound(false) } // Only when the user closes it.
        dialog.show()
    }

    fun dismiss() = dialog.dismiss()

    fun render() {
        val rows = model.offered
        val picked = model.checked.size
        val batch = rows.size > 1
        adapter.batch = batch
        adapter.submitList(rows)
        // A long list scrolls inside the sheet, so the button below it stays in sight.
        view.foundList.layoutParams = view.foundList.layoutParams.apply {
            val screen = activity.resources.displayMetrics
            val most = (screen.heightPixels * LIST_SHARE).toInt()
            height = if (rows.size * ROW_DP * screen.density > most) most else ViewGroup.LayoutParams.WRAP_CONTENT
        }
        view.heading.text = activity.resources.getQuantityString(R.plurals.found, rows.size, rows.size)
        view.checkAll.visibility = visible(batch)
        view.checkAll.isChecked = picked == rows.size
        view.checkAll.text = activity.getString(R.string.picked, picked, rows.size)
        view.btnAdd.isEnabled = picked > 0
        view.btnAdd.text = if (batch) activity.getString(R.string.add_to_downloads, picked)
        else activity.getString(R.string.download)
        showChoices()
    }

    private fun showChoices() {
        val offered = model.choices
        if (offered != choices) {
            choices = offered
            view.qualities.removeAllViews()
            for (variant in offered) {
                val chip = ItemQualityBinding.inflate(activity.layoutInflater, view.qualities, false).root
                chip.id = View.generateViewId()
                chip.tag = variant.quality
                chip.text = label(variant)
                chip.setOnClickListener { model.choose(variant.quality) }
                view.qualities.addView(chip)
            }
        }
        for (chip in view.qualities.children) (chip as Chip).isChecked = chip.tag == model.quality
    }

    /** A site that lists its sizes gives exact ones; otherwise a number is only the most to take. */
    private fun label(variant: Variant): String {
        val name = when {
            model.exact && variant.quality.all(Char::isDigit) -> "${variant.quality}p"
            else -> activity.qualityName(variant.quality)
        }
        return if (variant.size > 0) "$name · ${Formatter.formatShortFileSize(activity, variant.size)}" else name
    }

    private companion object {
        const val LIST_SHARE = 0.45
        const val ROW_DP = 64
    }
}

/** The found videos on the Download page. */
private class CardAdapter(private val onDownload: (String) -> Unit) :
    ListAdapter<DownloadModel.Row, CardAdapter.Holder>(FoundAdapter.Diff) {

    class Holder(val view: ItemCardBinding) : RecyclerView.ViewHolder(view.root)

    override fun onCreateViewHolder(parent: ViewGroup, type: Int) =
        Holder(ItemCardBinding.inflate(LayoutInflater.from(parent.context), parent, false))

    override fun onBindViewHolder(holder: Holder, position: Int) {
        val found = getItem(position).found
        val view = holder.view
        view.title.text = found.title
        view.detail.text = about(found)
        showThumb(view.thumb, found.thumb)
        view.btnDownload.setOnClickListener { onDownload(found.url) }
    }
}

private fun about(found: Found): String =
    listOf(hostOf(found.url), clock(found.duration), found.uploader).filter { it.isNotBlank() }.joinToString(" · ")

private class FoundAdapter(private val onToggle: (String) -> Unit) :
    ListAdapter<DownloadModel.Row, FoundAdapter.Holder>(Diff) {

    /** A single video has nothing to tick. */
    var batch = false
        set(value) {
            if (field == value) return
            field = value
            notifyDataSetChanged()
        }

    class Holder(val view: ItemFoundBinding) : RecyclerView.ViewHolder(view.root)

    object Diff : DiffUtil.ItemCallback<DownloadModel.Row>() {
        override fun areItemsTheSame(old: DownloadModel.Row, new: DownloadModel.Row) = old.found.url == new.found.url
        override fun areContentsTheSame(old: DownloadModel.Row, new: DownloadModel.Row) = old == new
    }

    override fun onCreateViewHolder(parent: ViewGroup, type: Int) =
        Holder(ItemFoundBinding.inflate(LayoutInflater.from(parent.context), parent, false))

    override fun onBindViewHolder(holder: Holder, position: Int) {
        val row = getItem(position)
        val view = holder.view
        view.check.isChecked = row.checked
        view.check.visibility = if (batch) View.VISIBLE else View.GONE
        view.title.text = row.found.title
        view.detail.text = about(row.found)
        showThumb(view.thumb, row.found.thumb)
        view.root.setOnClickListener { if (batch) onToggle(row.found.url) }
    }
}

/** Reload a picture only when it is another one: rows are drawn again several times a second. */
fun showThumb(image: android.widget.ImageView, url: String) {
    if (image.tag == url) return
    image.clipToOutline = true
    CoverLoader.load(url, image)
}

fun hostOf(url: String): String =
    runCatching { java.net.URI(url.substringBefore('?')).host }.getOrNull().orEmpty().removePrefix("www.")

fun clock(seconds: Int): String = when {
    seconds <= 0 -> ""
    seconds >= 3600 -> "%d:%02d:%02d".format(seconds / 3600, seconds / 60 % 60, seconds % 60)
    else -> "%d:%02d".format(seconds / 60, seconds % 60)
}
