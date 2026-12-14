package com.camdot.tools.ui

import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.camdot.tools.R
import com.camdot.tools.WatchEntry
import com.camdot.tools.databinding.ItemShelfBinding

/** A sideways row of dramas with a heading; it hides itself when there is nothing in it. */
class Shelf(
    private val heading: View,
    private val list: RecyclerView,
    private val showProgress: Boolean,
    onOpen: (WatchEntry) -> Unit,
    onRemove: (WatchEntry) -> Unit,
) {
    private val adapter = ShelfAdapter(showProgress, onOpen, onRemove)

    init {
        list.layoutManager = LinearLayoutManager(list.context, RecyclerView.HORIZONTAL, false)
        list.adapter = adapter
        list.itemAnimator = null
    }

    fun show(rows: List<WatchEntry>) {
        val visible = if (rows.isEmpty()) View.GONE else View.VISIBLE
        heading.visibility = visible
        list.visibility = visible
        adapter.submitList(rows) { if (showProgress) list.scrollToPosition(0) }
    }
}

private class ShelfAdapter(
    private val showProgress: Boolean,
    private val onOpen: (WatchEntry) -> Unit,
    private val onRemove: (WatchEntry) -> Unit,
) : ListAdapter<WatchEntry, ShelfAdapter.Holder>(Diff) {

    class Holder(val view: ItemShelfBinding) : RecyclerView.ViewHolder(view.root)

    object Diff : DiffUtil.ItemCallback<WatchEntry>() {
        override fun areItemsTheSame(old: WatchEntry, new: WatchEntry) = old.id == new.id
        override fun areContentsTheSame(old: WatchEntry, new: WatchEntry) = old == new
    }

    override fun onCreateViewHolder(parent: ViewGroup, type: Int) =
        Holder(ItemShelfBinding.inflate(LayoutInflater.from(parent.context), parent, false))

    override fun onBindViewHolder(holder: Holder, position: Int) {
        val row = getItem(position)
        val view = holder.view
        val context = view.root.context
        view.title.text = row.title
        view.meta.text = if (showProgress) {
            context.getString(R.string.episode_of, row.episode)
        } else {
            context.getString(R.string.series_meta, row.total)
        }
        showThumb(view.cover, row.cover)
        view.progress.visibility = if (showProgress) View.VISIBLE else View.GONE
        view.progress.progress = row.percent
        view.remove.contentDescription = context.getString(R.string.remove_named, row.title)
        view.remove.setOnClickListener { onRemove(row) }
        view.root.setOnClickListener { onOpen(row) }
    }
}
