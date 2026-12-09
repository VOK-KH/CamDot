package com.camdot.tools

import android.content.Context
import android.content.Intent
import android.net.Uri
import java.util.regex.Pattern

/**
 * Hongguo (红果) companion helpers — opens URLs in the official app and formats
 * CamDot desktop extract links.
 */
object HongguoBridge {
    const val PACKAGE_CN = "com.phoenix.read"
    const val PACKAGE_GP = "com.phoenix.read.oversea.gp"

    private val SERIES_ID = Pattern.compile("series_id=(\\d+)", Pattern.CASE_INSENSITIVE)
    private val PLAYER_PATH = Pattern.compile("/player/(\\d+)(?:/([A-Za-z0-9_\\-]+))?")

    fun parseSeriesId(text: String?): String? {
        val raw = text?.trim().orEmpty()
        if (raw.isEmpty()) return null
        if (raw.all { it.isDigit() }) return raw
        SERIES_ID.matcher(raw).let { if (it.find()) return it.group(1) }
        PLAYER_PATH.matcher(raw).let { if (it.find()) return it.group(1) }
        return null
    }

    fun detailUrl(seriesId: String): String =
        "https://hongguoduanju.com/detail?series_id=$seriesId"

    fun installedHongguoPackages(pm: android.content.pm.PackageManager): List<String> =
        listOf(PACKAGE_CN, PACKAGE_GP).filter { pkg ->
            try {
                pm.getPackageInfo(pkg, 0)
                true
            } catch (_: android.content.pm.PackageManager.NameNotFoundException) {
                false
            }
        }

    fun openUrlsForSeries(seriesId: String): List<String> = listOf(
        "dragon8662://detail?series_id=$seriesId",
        "https://applink.novelquickapp.com/detail?series_id=$seriesId",
        detailUrl(seriesId),
        "https://novelquickapp.com/detail?series_id=$seriesId",
    )

    fun openHongguo(context: Context, url: String): Boolean {
        val pm = context.packageManager
        val target = installedHongguoPackages(pm).firstOrNull()
        val seriesId = parseSeriesId(url)
        val candidates = if (seriesId != null) openUrlsForSeries(seriesId) else listOf(url)
        for (link in candidates) {
            val view = Intent(Intent.ACTION_VIEW, Uri.parse(link)).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            if (target != null) {
                view.setPackage(target)
            }
            if (view.resolveActivity(pm) != null) {
                context.startActivity(view)
                return true
            }
        }
        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(candidates.last())).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        })
        return false
    }

    fun adbDiagLines(seriesId: String?): String = buildString {
        appendLine("CamDot desktop:")
        appendLine("  Settings → Tools → Android platform-tools (adb)")
        appendLine("  Grabber → Extract:")
        if (!seriesId.isNullOrBlank()) {
            appendLine("  ${detailUrl(seriesId)}")
        }
        appendLine("Scripts: CamDot/scripts/hongguo_adb_debug.sh")
    }
}