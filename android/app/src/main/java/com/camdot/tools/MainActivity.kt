package com.camdot.tools

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.ViewModelProvider
import com.camdot.tools.databinding.ActivityMainBinding
import com.camdot.tools.engine.DownloadEngine
import com.camdot.tools.engine.Found
import com.camdot.tools.ui.TaskScreen
import com.camdot.tools.ui.DownloadModel
import com.camdot.tools.ui.DownloadScreen
import com.camdot.tools.ui.HongguoScreen
import com.camdot.tools.ui.SettingsScreen

/** The window: four pages, the full screen for links over them, the bottom bar, and links shared from other apps. */
class MainActivity : AppCompatActivity(), DownloadEngine.Listener {
    private lateinit var binding: ActivityMainBinding
    private lateinit var found: DownloadModel
    private lateinit var hongguo: HongguoScreen
    private lateinit var getter: DownloadScreen
    private lateinit var tasks: TaskScreen
    private lateinit var settings: SettingsScreen

    /** Asked once, with the first download; a "no" only means no notification. */
    private val askPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) {}

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        DownloadEngine.init(this)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)
        found = ViewModelProvider(this)[DownloadModel::class.java]
        hongguo = HongguoScreen(this, binding)
        getter = DownloadScreen(this, binding.pageDownload, binding.pageStart, found)
        tasks = TaskScreen(this, binding.pageTask)
        settings = SettingsScreen(this, binding.pageSettings)
        binding.nav.setOnItemSelectedListener {
            open(it.itemId)
            true
        }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                when {
                    getter.close() || hongguo.back() || settings.back() -> Unit
                    binding.nav.selectedItemId != R.id.nav_list -> showPage(R.id.nav_list)
                    else -> {
                        isEnabled = false
                        onBackPressedDispatcher.onBackPressed()
                    }
                }
            }
        })
        hongguo.loadHome()
        showPage(savedInstanceState?.getInt(KEY_PAGE) ?: R.id.nav_list)
        // After a rotation the same intent comes again; it was handled the first time.
        if (savedInstanceState == null) handle(intent)
        savedInstanceState?.getString(KEY_DRAMA)?.let { hongguo.openDetail(it) }
    }

    override fun onSaveInstanceState(out: Bundle) {
        super.onSaveInstanceState(out)
        out.putInt(KEY_PAGE, binding.nav.selectedItemId)
        out.putString(KEY_DRAMA, hongguo.openDrama)
    }

    override fun onStart() {
        super.onStart()
        DownloadEngine.addListener(this)
        DownloadEngine.wake()
    }

    override fun onStop() {
        DownloadEngine.removeListener(this)
        hongguo.closePlayer()
        super.onStop()
    }

    override fun onDestroy() {
        found.onChange = null
        getter.closeSheet()
        super.onDestroy()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    override fun onDownloadsChanged() {
        tasks.render()
        val waiting = DownloadEngine.items().count { it.active }
        val badge = binding.nav.getOrCreateBadge(R.id.nav_task)
        badge.isVisible = waiting > 0
        badge.number = waiting
    }

    private fun handle(intent: Intent) {
        if (intent.action == ACTION_DOWNLOADS) {
            found.showFound(false)
            getter.close()
            showPage(R.id.nav_task)
            return
        }
        val shared = when (intent.action) {
            Intent.ACTION_SEND -> intent.getStringExtra(Intent.EXTRA_TEXT)
            Intent.ACTION_VIEW -> intent.dataString
            else -> null
        }.orEmpty()
        if (shared.isBlank()) return
        val link = DownloadModel.linksIn(shared).firstOrNull()
        val series = link?.let(HongguoCatalog::seriesIdOf)
        if (series != null) {
            getter.close()
            showPage(R.id.nav_list)
            hongguo.openDetail(series)
        } else {
            getter.get(shared)
        }
    }

    // --- What the screens ask for ------------------------------------------------------

    fun showPage(itemId: Int) {
        if (binding.nav.selectedItemId == itemId) open(itemId) else binding.nav.selectedItemId = itemId
    }

    fun openDownload() = found.open(true)

    /** While a screen lies over the window, a screen reader must not wander into it. */
    fun coverWindow(on: Boolean) {
        binding.window.importantForAccessibility =
            if (on) View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS else View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
    }

    private fun open(itemId: Int) {
        hongguo.reset()
        settings.reset()
        for ((id, page) in mapOf(
            R.id.nav_list to binding.pageList.root,
            R.id.nav_download to binding.pageStart.root,
            R.id.nav_task to binding.pageTask.root,
            R.id.nav_settings to binding.pageSettings.root,
        )) {
            page.visibility = if (id == itemId) View.VISIBLE else View.GONE
        }
        if (itemId == R.id.nav_task) tasks.render()
        if (itemId == R.id.nav_download) getter.render()
    }

    /** Queue these and go to the Task page; false when every one of them was there already. */
    fun download(items: List<Found>, quality: String = DownloadEngine.settings.quality): Boolean {
        val added = DownloadEngine.add(items, quality)
        if (added == 0) {
            toast(R.string.already_listed)
            return false
        }
        if (Build.VERSION.SDK_INT >= 33) ask(Manifest.permission.POST_NOTIFICATIONS)
        if (Build.VERSION.SDK_INT < 29) ask(Manifest.permission.WRITE_EXTERNAL_STORAGE)
        showPage(R.id.nav_task)
        return true
    }

    private fun ask(permission: String) {
        if (checkSelfPermission(permission) != PackageManager.PERMISSION_GRANTED) askPermission.launch(permission)
    }

    /** Let the user tick episodes instead of taking them all. */
    fun choose(items: List<Found>) = found.show(items)

    fun hideKeyboard(field: View) {
        getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(field.windowToken, 0)
        field.clearFocus()
    }

    fun showKeyboard(field: View) {
        field.requestFocus()
        getSystemService(InputMethodManager::class.java).showSoftInput(field, InputMethodManager.SHOW_IMPLICIT)
    }

    fun toast(text: Int) = Toast.makeText(this, text, Toast.LENGTH_SHORT).show()

    companion object {
        const val ACTION_DOWNLOADS = "com.camdot.tools.DOWNLOADS"
        private const val KEY_PAGE = "page"
        private const val KEY_DRAMA = "drama"
    }
}
