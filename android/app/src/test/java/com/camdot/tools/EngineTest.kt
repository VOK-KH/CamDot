package com.camdot.tools

import com.camdot.tools.engine.DownloadItem
import com.camdot.tools.engine.MediaFiles
import com.camdot.tools.engine.StartCodes
import com.camdot.tools.engine.Status
import com.camdot.tools.engine.Quality
import com.camdot.tools.ui.DownloadModel
import com.camdot.tools.ui.TextHistory
import com.camdot.tools.ui.clock
import com.camdot.tools.ui.hostOf
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class EngineTest {
    private fun bytes(vararg values: Int) = ByteArray(values.size) { values[it].toByte() }

    @Test
    fun shortMarkersBecomeFourBytes() {
        val sample = bytes(0, 0, 1, 9, 16, 0, 0, 0, 1, 103, 66, 0, 0, 1, 101, 7, 0)
        val wanted = bytes(0, 0, 0, 1, 9, 16, 0, 0, 0, 1, 103, 66, 0, 0, 0, 1, 101, 7)
        assertArrayEquals(wanted, StartCodes.align(sample))
        assertArrayEquals(wanted, StartCodes.align(wanted))
    }

    private fun reload(item: DownloadItem) =
        DownloadItem.listFromJson(DownloadItem.listToJson(listOf(item))).single()

    private val item = DownloadItem("1", "https://a.test/v?x=1&y=2", "Title", done = 5, total = 10)

    @Test
    fun interruptedDownloadWaitsInLineAgain() {
        val back = reload(item.copy(status = Status.RUNNING))
        assertEquals(Status.QUEUED, back.status)
        assertEquals(item.url, back.url)
        assertEquals(50, back.percent)
    }

    @Test
    fun downloadThatTookTheAppDownIsNotRestartedByItself() {
        val back = reload(item.copy(status = Status.RUNNING, joining = true))
        assertEquals(Status.FAILED, back.status)
        assertTrue(back.error.isNotBlank())
    }

    @Test
    fun damagedListIsEmptyNotACrash() {
        assertTrue(DownloadItem.listFromJson("{half").isEmpty())
        assertTrue(DownloadItem.listFromJson("""[{"title":"no link"}, 3]""").isEmpty())
    }

    @Test
    fun fileNamesAreSafeAndShort() {
        assertEquals("a b c", MediaFiles.safeName(" a/b:c?. "))
        assertEquals("video", MediaFiles.safeName("///"))
        assertTrue(MediaFiles.safeName("剧😀".repeat(200)).toByteArray().size <= 180)
    }

    @Test
    fun linksAreFoundInSharedText() {
        assertEquals(
            listOf("https://a.test/v?x=1&y=2", "http://b.test/1"),
            DownloadModel.linksIn("Look: https://a.test/v?x=1&y=2, (http://b.test/1) https://a.test/v?x=1&y=2"),
        )
        assertTrue(DownloadModel.linksIn("no links").isEmpty())
    }

    @Test
    fun onlyHongguoLinksOpenTheDramaPage() {
        assertEquals("7704205413968792601",
            HongguoCatalog.seriesIdOf("https://hongguoduanju.com/detail?series_id=7704205413968792601"))
        assertNull(HongguoCatalog.seriesIdOf("https://other.test/player/7704205413968792601"))
        assertEquals("7704205413968792601" to "v12",
            HongguoCatalog.episodeOf("https://hongguoduanju.com/player/7704205413968792601/v12"))
    }

    @Test
    fun smallLabels() {
        assertEquals("1:02:03", clock(3723))
        assertEquals("", clock(0))
        assertEquals("a.test", hostOf("https://www.a.test/x?q=a|b"))
    }

    @Test
    fun settingsQualityPicksTheNearestOneOnOffer() {
        val offered = listOf("1080", "576", "360", "audio")
        assertEquals("1080", Quality.nearest("best", offered))
        assertEquals("576", Quality.nearest("720", offered))
        assertEquals("360", Quality.nearest("240", offered))
        assertEquals("audio", Quality.nearest("audio", offered))
        assertEquals("480", Quality.nearest("audio", listOf("480")))
    }

    @Test
    fun undoTakesQuickTypingAsOneStep() {
        var time = 0L
        val history = TextHistory { time }
        history.changed("https://a.test")
        for (text in listOf("https://a.test/", "https://a.test/v")) {
            time += 5000
            history.changed(text)
        }
        time += 100
        history.changed("https://a.test/v1")
        assertEquals("https://a.test/", history.undo())
        assertEquals("https://a.test/v1", history.redo())
        assertFalse(history.canRedo)
        history.undo()
        history.changed("other")
        assertFalse(history.canRedo)
        repeat(9) { history.undo() }
        assertFalse(history.canUndo)
    }
}
