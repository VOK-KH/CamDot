package com.camdot.tools

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import android.util.LruCache
import android.view.View
import android.widget.ImageView
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/** Loads covers and thumbnails into image views, with a small memory cache. */
object CoverLoader {
    private val cache = LruCache<String, Bitmap>(32)
    private val pool = Executors.newFixedThreadPool(3)
    private val main = Handler(Looper.getMainLooper())

    fun load(url: String, image: ImageView, overlay: View? = null) {
        val clean = url.trim()
        image.tag = clean
        image.setImageDrawable(null)
        if (!clean.startsWith("http")) {
            overlay?.visibility = View.GONE
            return
        }
        cache.get(clean)?.let {
            image.setImageBitmap(it)
            overlay?.visibility = View.GONE
            return
        }
        overlay?.visibility = View.VISIBLE
        pool.execute {
            val bitmap = runCatching { fetch(clean) }.getOrNull()
                ?: runCatching { fetch(clean.replace(HOST, "p3-novel")) }.getOrNull()
            if (bitmap != null) cache.put(clean, bitmap)
            main.post {
                if (image.tag != clean) return@post
                if (bitmap != null) image.setImageBitmap(bitmap)
                overlay?.visibility = View.GONE
            }
        }
    }

    private fun fetch(url: String): Bitmap? {
        val connection = URL(url).openConnection() as HttpURLConnection
        connection.instanceFollowRedirects = true
        connection.connectTimeout = 12_000
        connection.readTimeout = 15_000
        connection.setRequestProperty("User-Agent", "Mozilla/5.0")
        if (HOST.containsMatchIn(url)) connection.setRequestProperty("Referer", "https://hongguoduanju.com/")
        try {
            connection.inputStream.use { input ->
                val bytes = input.readBytes()
                if (bytes.isEmpty() || bytes.size > 4_000_000) return null
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
                val sample = sampleSize(bounds.outWidth, 480)
                val opts = BitmapFactory.Options().apply { inSampleSize = sample }
                return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
            }
        } finally {
            connection.disconnect()
        }
    }

    private val HOST = Regex("p\\d+-novel")

    private fun sampleSize(width: Int, target: Int): Int {
        var sample = 1
        var current = width
        while (current > target * 2 && sample < 8) {
            sample *= 2
            current /= 2
        }
        return sample
    }
}
