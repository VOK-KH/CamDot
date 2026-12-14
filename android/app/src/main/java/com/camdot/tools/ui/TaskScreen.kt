package com.camdot.tools.ui

import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.res.ColorStateList
import android.net.Uri
import android.text.format.DateFormat
import android.text.format.Formatter
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.webkit.MimeTypeMap
import android.widget.PopupMenu
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.camdot.tools.MainActivity
import com.camdot.tools.R
import com.camdot.tools.databinding.ItemDownloadBinding
import com.camdot.tools.databinding.PageTaskBinding
import com.camdot.tools.engine.DownloadEngine
import com.camdot.tools.engine.DownloadItem
import com.camdot.tools.engine.MediaFiles
import com.camdot.tools.engine.Status
import com.google.android.material.dialog.MaterialAlertDialogBuilder

/** The download queue and the saved files, listed like a file manager. */
class TaskScreen(private val activity: MainActivity, private val page: PageTaskBinding) {
    private val adapter = DownloadAdapter(activity, ::press, ::open, ::showMenu)

    init {
        page.downloadList.layoutManager = LinearLayoutManager(activity)
        page.downloadList.adapter = adapter
        page.downloadList.itemAnimator = null
        page.btnAll.setOnClickListener { showMenuForAll() }
        page.btnEmptyAdd.setOnClickListener { activity.openDownload() }
    }

    fun render() {
        val items = DownloadEngine.items()
        adapter.submitList(items)
        page.empty.visibility = if (items.isEmpty()) View.VISIBLE else View.GONE
        page.btnAll.visibility = if (items.isEmpty()) View.INVISIBLE else View.VISIBLE
    }

    /** What acts on the whole list; only what would do something now. */
    private fun showMenuForAll() {
        val items = DownloadEngine.items()
        val failed = items.count { it.status == Status.FAILED }
        val menu = PopupMenu(activity, page.btnAll)
        if (items.any { it.active }) menu.add(activity.getString(R.string.pause_all), DownloadEngine::pauseAll)
        if (items.any { it.status == Status.PAUSED }) {
            menu.add(activity.getString(R.string.resume_all), DownloadEngine::resumeAll)
        }
        if (failed > 0) menu.add(activity.getString(R.string.retry_failed, failed), DownloadEngine::retryFailed)
        if (items.any { it.status == Status.DONE }) {
            menu.add(activity.getString(R.string.clear_done), DownloadEngine::clearDone)
        }
        menu.show()
    }

    private fun press(item: DownloadItem) {
        when (item.status) {
            Status.QUEUED, Status.RUNNING -> DownloadEngine.pause(item.id)
            Status.PAUSED, Status.FAILED -> DownloadEngine.resume(item.id)
            Status.DONE -> share(item)
        }
    }

    private fun open(item: DownloadItem) {
        if (item.status != Status.DONE) {
            press(item)
            return
        }
        if (!present(item)) return
        launch(Intent(Intent.ACTION_VIEW).setDataAndType(Uri.parse(item.file), item.mime))
    }

    private fun share(item: DownloadItem) {
        if (!present(item)) return
        val send = Intent(Intent.ACTION_SEND).setType(item.mime)
            .putExtra(Intent.EXTRA_STREAM, Uri.parse(item.file))
        send.clipData = ClipData.newRawUri("", Uri.parse(item.file))
        launch(Intent.createChooser(send, null).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
    }

    private fun launch(intent: Intent) {
        try {
            activity.startActivity(intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        } catch (_: ActivityNotFoundException) {
            activity.toast(R.string.no_app)
        }
    }

    private fun present(item: DownloadItem): Boolean =
        MediaFiles.exists(activity, item.file).also { if (!it) activity.toast(R.string.file_gone) }

    private fun showMenu(item: DownloadItem, anchor: View) {
        val menu = PopupMenu(activity, anchor)
        fun add(label: Int, action: () -> Unit) = menu.add(activity.getString(label), action)
        if (item.status == Status.DONE) {
            add(R.string.open) { open(item) }
            add(R.string.share) { share(item) }
            add(R.string.download_again) { DownloadEngine.again(item.id) }
        }
        add(R.string.copy_link) {
            activity.getSystemService(ClipboardManager::class.java)
                .setPrimaryClip(ClipData.newPlainText("link", item.url))
        }
        add(R.string.remove) { DownloadEngine.remove(listOf(item.id)) }
        if (item.status == Status.DONE) add(R.string.delete_file) { confirmDelete(item) }
        menu.show()
    }

    private fun confirmDelete(item: DownloadItem) {
        MaterialAlertDialogBuilder(activity)
            .setTitle(R.string.delete_title)
            .setMessage(item.title)
            .setNegativeButton(R.string.cancel, null)
            .setPositiveButton(R.string.delete) { _, _ ->
                DownloadEngine.remove(listOf(item.id), deleteFiles = true)
            }
            .show()
    }
}

private fun PopupMenu.add(label: String, action: () -> Unit) {
    menu.add(label).setOnMenuItemClickListener {
        action()
        true
    }
}

private fun waitingText(): Int =
    if (DownloadEngine.settings.wifiOnly) R.string.waiting_wifi else R.string.waiting_network

private class DownloadAdapter(
    private val activity: MainActivity,
    private val onPress: (DownloadItem) -> Unit,
    private val onOpen: (DownloadItem) -> Unit,
    private val onMenu: (DownloadItem, View) -> Unit,
) : ListAdapter<DownloadItem, DownloadAdapter.Holder>(Diff) {

    class Holder(val view: ItemDownloadBinding) : RecyclerView.ViewHolder(view.root)

    object Diff : DiffUtil.ItemCallback<DownloadItem>() {
        override fun areItemsTheSame(old: DownloadItem, new: DownloadItem) = old.id == new.id
        override fun areContentsTheSame(old: DownloadItem, new: DownloadItem) = old == new

        /** Draw into the same row: a fresh one would swallow a tap that is under way. */
        override fun getChangePayload(old: DownloadItem, new: DownloadItem) = new
    }

    override fun onCreateViewHolder(parent: ViewGroup, type: Int) =
        Holder(ItemDownloadBinding.inflate(LayoutInflater.from(parent.context), parent, false))

    override fun onBindViewHolder(holder: Holder, position: Int) {
        val item = getItem(position)
        val view = holder.view
        view.title.text = name(item)
        view.detail.text = detail(item)
        view.detail.setTextColor(activity.getColor(if (item.status == Status.FAILED) R.color.bad else R.color.muted))
        showThumb(view.thumb, item.thumb)
        val moving = item.status == Status.RUNNING
        view.progress.visibility = if (item.status == Status.DONE) View.GONE else View.VISIBLE
        view.progress.isIndeterminate = moving && (item.total <= 0 || item.joining)
        if (!view.progress.isIndeterminate) view.progress.progress = item.percent
        view.progress.progressTintList =
            ColorStateList.valueOf(activity.getColor(if (item.status == Status.FAILED) R.color.bad else R.color.accent))
        val (icon, label) = when (item.status) {
            Status.QUEUED, Status.RUNNING -> R.drawable.ic_pause to R.string.pause
            Status.PAUSED -> R.drawable.ic_play to R.string.resume
            Status.FAILED -> R.drawable.ic_retry to R.string.retry
            Status.DONE -> R.drawable.ic_share to R.string.share
        }
        // A saved file is tapped to open; sharing it is in its menu.
        view.action.visibility = if (item.status == Status.DONE) View.GONE else View.VISIBLE
        view.action.setImageResource(icon)
        view.action.contentDescription = activity.getString(label)
        view.action.setOnClickListener { onPress(item) }
        view.more.setOnClickListener { onMenu(item, view.more) }
        view.root.setOnClickListener { onOpen(item) }
        view.root.setOnLongClickListener {
            onMenu(item, view.more)
            true
        }
    }

    /** A saved file shows its ending, as in a file manager. */
    private fun name(item: DownloadItem): String {
        if (item.status != Status.DONE) return item.title
        val ending = MimeTypeMap.getSingleton().getExtensionFromMimeType(item.mime) ?: return item.title
        return "${item.title}.$ending"
    }

    private fun detail(item: DownloadItem): String {
        val parts = when (item.status) {
            Status.QUEUED -> listOf(
                activity.getString(if (DownloadEngine.waitingForNetwork) waitingText() else R.string.status_queued),
            )
            Status.RUNNING -> if (item.joining) {
                listOf(activity.getString(R.string.status_joining))
            } else {
                listOf(
                    if (item.total > 0) "${item.percent}%" else activity.getString(R.string.status_starting),
                    amount(item),
                    if (item.speed > 0) "${size(item.speed)}/s" else "",
                    clock(item.eta),
                )
            }
            Status.PAUSED -> listOf(activity.getString(R.string.status_paused), amount(item))
            Status.FAILED -> listOf(item.error)
            Status.DONE -> listOf(
                if (item.savedAt > 0) DateFormat.getMediumDateFormat(activity).format(item.savedAt) else "",
                size(item.total),
                if (item.height > 0) "${item.height}p" else "",
            )
        }
        return parts.filter { it.isNotBlank() }.joinToString(" · ")
    }

    private fun amount(item: DownloadItem): String = when {
        item.done <= 0 -> ""
        item.total > 0 -> "${size(item.done)} / ${size(item.total)}"
        else -> size(item.done)
    }

    private fun size(bytes: Long): String = Formatter.formatShortFileSize(activity, bytes)
}
