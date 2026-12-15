package com.camdot.tools.engine

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.camdot.tools.MainActivity
import com.camdot.tools.R

/** Keeps transfers alive while the app is out of sight, with one notification for the lot. */
class DownloadService : Service(), DownloadEngine.Listener {
    private val manager by lazy { getSystemService(NotificationManager::class.java) }
    private val awake by lazy {
        getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "camdot:downloads")
            .apply { setReferenceCounted(false) }
    }
    private var finishedBefore = 0
    private var lastStart = 0

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        DownloadEngine.init(this)
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL, getString(R.string.channel_downloads), NotificationManager.IMPORTANCE_LOW),
        )
        finishedBefore = doneCount()
        DownloadEngine.addListener(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        lastStart = startId
        // Android ends the app unless this follows soon after every start.
        ServiceCompat.startForeground(
            this, RUNNING_ID, running(),
            if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC else 0,
        )
        if (intent?.action == ACTION_PAUSE) DownloadEngine.pauseAll()
        onDownloadsChanged()
        return START_NOT_STICKY
    }

    override fun onDownloadsChanged() {
        if (DownloadEngine.items().any { it.status == Status.RUNNING }) {
            awake.acquire(WAKE_LIMIT_MS)
            manager.notify(RUNNING_ID, running())
            return
        }
        // A start that is still on its way keeps the service alive.
        if (!stopSelfResult(lastStart)) return
        val finished = doneCount() - finishedBefore
        if (finished > 0) manager.notify(DONE_ID, finished(finished))
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
    }

    override fun onDestroy() {
        DownloadEngine.removeListener(this)
        if (awake.isHeld) awake.release()
        super.onDestroy()
    }

    private fun doneCount() = DownloadEngine.items().count { it.status == Status.DONE }

    private fun running(): Notification {
        val items = DownloadEngine.items()
        val moving = items.filter { it.status == Status.RUNNING }
        val known = moving.filter { it.total > 0 }
        val percent = if (known.isEmpty()) 0 else known.sumOf { it.percent } / known.size
        val pause = PendingIntent.getService(
            this, 0, Intent(this, DownloadService::class.java).setAction(ACTION_PAUSE),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return builder()
            .setContentTitle(
                getString(R.string.notify_running, moving.size, items.count { it.status == Status.QUEUED }),
            )
            .setContentText(moving.firstOrNull()?.title.orEmpty())
            .setProgress(100, percent, known.isEmpty())
            .setOngoing(true)
            .addAction(0, getString(R.string.pause_all), pause)
            .build()
    }

    private fun finished(count: Int): Notification = builder()
        .setContentTitle(getString(R.string.notify_done, count))
        .setAutoCancel(true)
        .build()

    private fun builder() = NotificationCompat.Builder(this, CHANNEL)
        .setSmallIcon(R.drawable.ic_nav_download)
        .setColor(ContextCompat.getColor(this, R.color.accent))
        .setOnlyAlertOnce(true)
        .setContentIntent(
            PendingIntent.getActivity(
                this, 0,
                Intent(this, MainActivity::class.java).setAction(MainActivity.ACTION_DOWNLOADS),
                PendingIntent.FLAG_IMMUTABLE,
            ),
        )

    companion object {
        private const val CHANNEL = "downloads"
        private const val RUNNING_ID = 1
        private const val DONE_ID = 2
        private const val ACTION_PAUSE = "com.camdot.tools.PAUSE_ALL"
        private const val WAKE_LIMIT_MS = 10 * 60 * 1000L

        fun start(context: Context) {
            runCatching {
                ContextCompat.startForegroundService(context, Intent(context, DownloadService::class.java))
            }.onFailure {
                // Android refuses this from the background; the transfer still runs while it can.
                Log.w("CamDotEngine", "no foreground service right now")
            }
        }
    }
}
