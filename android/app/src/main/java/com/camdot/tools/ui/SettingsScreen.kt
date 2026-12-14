package com.camdot.tools.ui

import android.content.res.ColorStateList
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import com.camdot.tools.MainActivity
import com.camdot.tools.R
import com.camdot.tools.databinding.ItemSettingBinding
import com.camdot.tools.databinding.PageSettingsBinding
import com.camdot.tools.engine.DownloadEngine
import com.camdot.tools.engine.EngineSettings
import com.camdot.tools.engine.Quality

/** Settings as grouped rows. A choice with several answers gets a screen of its own. */
class SettingsScreen(private val activity: MainActivity, private val page: PageSettingsBinding) {
    private enum class Detail(val title: Int) {
        QUALITY(R.string.quality_title), PARALLEL(R.string.parallel_title), ABOUT(R.string.about_title)
    }

    private val settings = DownloadEngine.settings
    private var open: Detail? = null

    init {
        page.btnBack.setOnClickListener { back() }
        showMain()
    }

    /** Back to the list; false when it was already there. */
    fun back(): Boolean {
        if (open == null) return false
        open = null
        showMain()
        page.main.visibility = View.VISIBLE
        page.detail.animate().translationX(page.root.width.toFloat()).setDuration(SLIDE_MS)
            .withEndAction { page.detail.visibility = View.GONE }
        return true
    }

    /** Start at the list again, without moving anything on screen. */
    fun reset() {
        page.detail.animate().cancel()
        open = null
        page.detail.visibility = View.GONE
        page.main.visibility = View.VISIBLE
        showMain()
    }

    private fun open(detail: Detail) {
        open = detail
        page.detailTitle.setText(detail.title)
        showDetail(detail)
        (page.detailRows.parent as View).scrollTo(0, 0)
        page.detail.animate().cancel()
        page.detail.translationX = page.root.width.toFloat()
        page.detail.visibility = View.VISIBLE
        page.detail.animate().translationX(0f).setDuration(SLIDE_MS)
            .withEndAction { page.main.visibility = View.INVISIBLE } // Out of a screen reader's way.
    }

    private fun showMain() = with(Rows(page.mainRows)) {
        group(R.string.group_downloads, R.string.wifi_help) {
            link(R.drawable.ic_quality, R.color.ios_indigo, R.string.quality_short, activity.qualityName(settings.quality)) {
                open(Detail.QUALITY)
            }
            link(R.drawable.ic_layers, R.color.ios_orange, R.string.parallel_short, settings.parallel.toString()) {
                open(Detail.PARALLEL)
            }
            toggle(R.drawable.ic_wifi, R.color.ios_blue, R.string.wifi_only, settings.wifiOnly) {
                settings.wifiOnly = it
                DownloadEngine.wake()
            }
        }
        group(R.string.group_player, R.string.auto_next_help) {
            toggle(R.drawable.ic_play, R.color.ios_pink, R.string.auto_next, settings.autoNext) { settings.autoNext = it }
        }
        group(R.string.group_app) {
            link(R.drawable.ic_info, R.color.ios_gray, R.string.about_title, version()) { open(Detail.ABOUT) }
        }
    }

    private fun showDetail(detail: Detail): Unit = with(Rows(page.detailRows)) {
        when (detail) {
            Detail.QUALITY -> group(footer = R.string.quality_help) {
                for (quality in Quality.ALL) {
                    choice(activity.qualityName(quality), quality == settings.quality) {
                        settings.quality = quality
                        showDetail(detail)
                    }
                }
            }
            Detail.PARALLEL -> group(footer = R.string.parallel_help) {
                for (count in EngineSettings.PARALLEL) {
                    val name = activity.resources.getQuantityString(R.plurals.parallel_count, count, count)
                    choice(name, count == settings.parallel) {
                        settings.parallel = count
                        DownloadEngine.wake()
                        showDetail(detail)
                    }
                }
            }
            Detail.ABOUT -> {
                picture(R.layout.item_about)
                group {
                    fact(R.drawable.ic_info, R.color.ios_gray, R.string.about_version, version())
                    fact(R.drawable.ic_nav_download, R.color.ios_green, R.string.about_engine, "yt-dlp")
                }
                group(R.string.about_saved, R.string.about_saved_help) {
                    fact(R.drawable.ic_play, R.color.ios_pink, R.string.about_videos, "Movies/CamDot")
                    fact(R.drawable.ic_sound, R.color.ios_orange, R.string.about_sound, "Music/CamDot")
                }
            }
        }
    }

    private fun version(): String =
        activity.packageManager.getPackageInfo(activity.packageName, 0).versionName.orEmpty()

    /** Fills [into] with groups of rows. */
    private inner class Rows(private val into: LinearLayout) {
        private val inflater: LayoutInflater = activity.layoutInflater
        private var box: LinearLayout = into

        init {
            into.removeAllViews()
        }

        fun group(header: Int? = null, footer: Int? = null, rows: Rows.() -> Unit) {
            space(if (into.childCount == 0) 4 else 16)
            header?.let { note(it) }
            box = LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                setBackgroundResource(R.drawable.bg_group)
                clipToOutline = true
            }
            into.addView(box, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            rows()
            footer?.let { note(it) }
        }

        fun link(icon: Int, color: Int, title: Int, value: String, onTap: () -> Unit) =
            row(activity.getString(title), icon, color) {
                this.value.text = value
                mark.setImageResource(R.drawable.ic_chevron)
                mark.alpha = 0.4f
                mark.visibility = View.VISIBLE
                tap(onTap)
            }

        fun toggle(icon: Int, color: Int, title: Int, on: Boolean, onChange: (Boolean) -> Unit) =
            row(activity.getString(title), icon, color) {
                toggle.visibility = View.VISIBLE
                toggle.isChecked = on
                root.stateDescribed(on)
                tap {
                    toggle.isChecked = !toggle.isChecked
                    root.stateDescribed(toggle.isChecked)
                    onChange(toggle.isChecked)
                }
            }

        fun choice(title: String, chosen: Boolean, onTap: () -> Unit) = row(title) {
            mark.setImageResource(R.drawable.ic_check)
            mark.setColorFilter(activity.getColor(R.color.accent_light))
            mark.visibility = if (chosen) View.VISIBLE else View.INVISIBLE
            root.isSelected = chosen
            tap(onTap)
        }

        fun fact(icon: Int, color: Int, title: Int, value: String) =
            row(activity.getString(title), icon, color) { this.value.text = value }

        fun picture(layout: Int) {
            inflater.inflate(layout, into, true)
        }

        private fun row(title: String, icon: Int? = null, color: Int = 0, fill: ItemSettingBinding.() -> Unit) {
            if (box.childCount > 0) line(if (icon == null) 14 else 58)
            val row = ItemSettingBinding.inflate(inflater, box, true)
            row.icon.visibility = if (icon == null) View.GONE else View.VISIBLE
            if (icon != null) {
                row.icon.setImageResource(icon)
                row.icon.backgroundTintList = ColorStateList.valueOf(activity.getColor(color))
            }
            row.title.text = title
            row.toggle.visibility = View.GONE
            row.mark.visibility = View.GONE
            row.fill()
        }

        private fun ItemSettingBinding.tap(action: () -> Unit) {
            val ripple = android.util.TypedValue()
            activity.theme.resolveAttribute(android.R.attr.selectableItemBackground, ripple, true)
            root.setBackgroundResource(ripple.resourceId)
            root.setOnClickListener { action() }
        }

        private fun View.stateDescribed(on: Boolean) {
            androidx.core.view.ViewCompat.setStateDescription(
                this, activity.getString(if (on) R.string.state_on else R.string.state_off),
            )
        }

        private fun note(text: Int) {
            val view = inflater.inflate(R.layout.item_setting_note, into, false) as TextView
            view.setText(text)
            into.addView(view)
        }

        private fun line(inset: Int) {
            val view = View(activity)
            view.setBackgroundColor(activity.getColor(R.color.line))
            val size = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 1)
            size.marginStart = dp(inset)
            box.addView(view, size)
        }

        private fun space(height: Int) =
            into.addView(View(activity), ViewGroup.LayoutParams.MATCH_PARENT, dp(height))

        private fun dp(value: Int) = (value * activity.resources.displayMetrics.density).toInt()
    }

    private companion object {
        const val SLIDE_MS = 220L
    }
}

fun MainActivity.qualityName(quality: String): String = when (quality) {
    Quality.BEST -> getString(R.string.quality_best)
    Quality.AUDIO -> getString(R.string.quality_audio)
    else -> getString(R.string.quality_up_to, quality)
}
