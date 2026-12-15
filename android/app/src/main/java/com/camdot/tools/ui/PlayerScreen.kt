package com.camdot.tools.ui

import android.os.Handler
import android.os.Looper
import android.view.View
import androidx.annotation.OptIn
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
import com.camdot.tools.HongguoCatalog
import com.camdot.tools.MainActivity
import com.camdot.tools.R
import com.camdot.tools.WatchLibrary
import com.camdot.tools.databinding.PagePlayerBinding
import com.camdot.tools.engine.DownloadEngine

/** Plays one drama episode after another and remembers where the user stopped. */
@OptIn(UnstableApi::class)
class PlayerScreen(
    private val activity: MainActivity,
    private val page: PagePlayerBinding,
    private val catalog: HongguoCatalog,
    private val library: WatchLibrary,
    private val onClosed: () -> Unit,
) {
    private var series: HongguoCatalog.SeriesInfo? = null
    private var episode: HongguoCatalog.Episode? = null
    private var player: ExoPlayer? = null
    private var ready = false // Positions count only once this episode has really started.
    private val clock = Handler(Looper.getMainLooper())
    private val saveOften = object : Runnable {
        override fun run() {
            remember()
            clock.postDelayed(this, SAVE_MS)
        }
    }

    var isOpen = false
        private set

    init {
        page.btnPlayerBack.setOnClickListener { close() }
        page.btnNext.setOnClickListener { next() }
        page.playerView.setControllerVisibilityListener(
            PlayerView.ControllerVisibilityListener { page.playerTop.visibility = it },
        )
    }

    fun play(series: HongguoCatalog.SeriesInfo, episode: HongguoCatalog.Episode) {
        remember()
        ready = false
        player?.stop()
        this.series = series
        this.episode = episode
        isOpen = true
        page.root.visibility = View.VISIBLE
        page.playerTop.visibility = View.VISIBLE
        page.playerTitle.text = activity.getString(R.string.player_title, series.title, episode.index)
        page.btnNext.visibility = if (series.after(episode) != null) View.VISIBLE else View.GONE
        say(R.string.watch_loading)
        catalog.playUrl(series.id, episode.vid) { url ->
            // The user may have closed the player or moved on while the site was answering.
            if (activity.isDestroyed || !isOpen || this.episode != episode || this.series != series) return@playUrl
            if (url == null) say(R.string.episode_locked) else start(url)
        }
        clock.removeCallbacks(saveOften)
        clock.postDelayed(saveOften, SAVE_MS)
    }

    private fun start(url: String) {
        val saved = library.entry(series?.id.orEmpty())
        val from = if (saved?.episode == episode?.index) saved?.position ?: 0 else 0
        val exo = player ?: build().also { player = it }
        page.playerView.player = exo
        exo.setMediaItem(MediaItem.fromUri(url), from)
        exo.prepare()
        exo.playWhenReady = true
    }

    private fun build(): ExoPlayer {
        val source = DefaultHttpDataSource.Factory()
            .setUserAgent("Mozilla/5.0")
            .setDefaultRequestProperties(mapOf("Referer" to "https://hongguoduanju.com/"))
        val exo = ExoPlayer.Builder(activity).setMediaSourceFactory(DefaultMediaSourceFactory(source)).build()
        // Pause for a phone call or another app's sound.
        val film = AudioAttributes.Builder()
            .setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MOVIE).build()
        exo.setAudioAttributes(film, true)
        exo.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) {
                if (state == Player.STATE_READY) {
                    ready = true
                    page.playerStatus.visibility = View.GONE
                } else if (state == Player.STATE_ENDED && ready) {
                    ended()
                }
            }

            override fun onIsPlayingChanged(playing: Boolean) {
                page.playerView.keepScreenOn = playing
            }

            override fun onPlayerError(error: PlaybackException) {
                remember()
                ready = false
                say(R.string.play_failed)
            }
        })
        return exo
    }

    private fun ended() {
        remember()
        ready = false
        val more = episode?.let { series?.after(it) }
        if (more == null) say(R.string.last_episode) else if (DownloadEngine.settings.autoNext) next()
    }

    private fun next() {
        val now = series ?: return
        episode?.let(now::after)?.let { play(now, it) }
    }

    private fun remember() {
        val exo = player ?: return
        if (!ready) return
        library.watched(series ?: return, episode ?: return, exo.currentPosition, exo.duration.coerceAtLeast(0))
    }

    private fun say(text: Int) {
        page.playerStatus.setText(text)
        page.playerStatus.visibility = View.VISIBLE
    }

    fun close() {
        if (!isOpen) return
        remember()
        isOpen = false
        ready = false
        clock.removeCallbacks(saveOften)
        page.playerView.player = null
        page.playerView.keepScreenOn = false
        player?.release()
        player = null
        page.root.visibility = View.GONE
        onClosed()
    }

    private companion object {
        const val SAVE_MS = 5_000L
    }
}
