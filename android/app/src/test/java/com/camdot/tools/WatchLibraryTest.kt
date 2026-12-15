package com.camdot.tools

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class WatchLibraryTest {
    @get:Rule
    val folder = TemporaryFolder()

    private lateinit var file: File
    private lateinit var library: WatchLibrary

    @Before
    fun open() {
        file = File(folder.root, "library.json")
        library = WatchLibrary(file)
    }

    private fun drama(id: String, episodes: Int = 3) = HongguoCatalog.SeriesInfo(
        id, "Drama $id", 100, (1..episodes).map { HongguoCatalog.Episode(it, "v$it", "") }, "web", cover = "c",
    )

    private fun watch(series: HongguoCatalog.SeriesInfo, episode: Int, at: Long, of: Long = 100_000) =
        library.watched(series, series.episodes[episode - 1], at, of)

    @Test
    fun placeIsRemembered() {
        watch(drama("1"), 2, 40_000)
        val row = library.entry("1")!!
        assertEquals(2, row.episode)
        assertEquals(40_000, row.position)
        assertEquals(40, row.percent)
    }

    @Test
    fun finishedEpisodeContinuesWithTheNext() {
        watch(drama("1"), 1, 99_000)
        assertEquals(2, library.entry("1")!!.episode)
        assertEquals(0, library.entry("1")!!.position)
    }

    @Test
    fun finishedDramaLeavesTheListButStaysAFavourite() {
        val (plain, starred) = drama("1") to drama("2")
        assertTrue(library.toggleFavorite(starred))
        watch(plain, 3, 100_000)
        watch(starred, 3, 100_000)
        assertNull(library.entry("1"))
        assertTrue(library.continuing().isEmpty())
        assertEquals(listOf("2"), library.favorites().map { it.id })
    }

    @Test
    fun openingByMistakeIsNotWatching() {
        watch(drama("1"), 1, 1_000)
        assertNull(library.entry("1"))
    }

    @Test
    fun newestFirstInBothLists() {
        watch(drama("1"), 1, 10_000)
        watch(drama("2"), 1, 10_000)
        watch(drama("1"), 1, 20_000)
        library.toggleFavorite(drama("1"))
        library.toggleFavorite(drama("2"))
        assertEquals(listOf("1", "2"), library.continuing().map { it.id })
        assertEquals(listOf("2", "1"), library.favorites().map { it.id })
    }

    @Test
    fun starAndPlaceAreRemovedSeparately() {
        library.toggleFavorite(drama("1"))
        watch(drama("1"), 1, 10_000)
        library.forget("1")
        assertTrue(library.entry("1")!!.favorite)
        watch(drama("1"), 1, 10_000)
        assertFalse(library.toggleFavorite(drama("1")))
        assertEquals(1, library.entry("1")!!.episode)
    }

    @Test
    fun listSurvivesARestartAndADamagedFile() {
        watch(drama("1"), 2, 40_000)
        library.toggleFavorite(drama("1"))
        val wanted = library.entry("1")
        val limit = System.currentTimeMillis() + 5_000
        while (WatchLibrary(file).entry("1") != wanted && System.currentTimeMillis() < limit) Thread.sleep(20)
        assertEquals(wanted, WatchLibrary(file).entry("1"))
        file.writeText("[{half")
        assertTrue(WatchLibrary(file).favorites().isEmpty())
    }

    @Test
    fun historyIsLimitedAndKeepsFavourites() {
        library.toggleFavorite(drama("0"))
        (0..60).forEach { watch(drama("$it"), 1, 10_000) }
        assertEquals(50, library.continuing().size)
        assertTrue(library.entry("0")!!.favorite)
        assertNull(library.entry("1"))
    }
}
