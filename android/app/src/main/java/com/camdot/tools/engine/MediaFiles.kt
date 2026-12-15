package com.camdot.tools.engine

import android.content.ContentValues
import android.content.Context
import android.media.MediaCodec
import android.media.MediaFormat
import android.media.MediaMetadataRetriever
import android.media.MediaMuxer
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.webkit.MimeTypeMap
import androidx.annotation.OptIn
import androidx.core.content.FileProvider
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.MediaExtractorCompat
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer

/**
 * Turns finished transfers into one playable file and puts it where Gallery apps look.
 *
 * Files are read with media3, not with Android's own MediaExtractor: that one glues several AAC
 * frames together in streams and misreads fragmented audio, which gives a file with broken sound.
 */
@OptIn(UnstableApi::class)
object MediaFiles {
    private val AUDIO = setOf("m4a", "mp3", "aac", "opus", "ogg", "wav", "flac")
    private val IMAGE = setOf("jpg", "jpeg", "png", "webp", "gif")
    private const val SYNC: Byte = 0x47
    private const val NOT_VIDEO = "The site sent something that is not a video."
    private const val NO_JOIN = "This phone cannot join this video's format. Try another quality."
    private const val NO_SAVE = "Could not save the file. Check the free space on this phone."

    /** Join separate video and audio, or repack a stream dump; otherwise the file as it is. */
    fun assemble(context: Context, files: List<File>, folder: File): File {
        val first = files.first()
        if (first.extension.lowercase() in IMAGE) return first
        if (files.size > 1 || isTransportStream(first)) return join(context, files, folder)
        if (trackCount(context, first) == 0) throw EngineException(NOT_VIDEO)
        return first
    }

    private fun isTransportStream(file: File): Boolean = file.inputStream().buffered().use { input ->
        val head = ByteArray(189)
        input.read(head) == head.size && head[0] == SYNC && head[188] == SYNC
    }

    private fun reader(context: Context, file: File) =
        MediaExtractorCompat(context).apply { setDataSource(Uri.fromFile(file), 0) }

    private fun trackCount(context: Context, file: File): Int = try {
        val reader = reader(context, file)
        reader.trackCount.also { reader.release() }
    } catch (_: IOException) {
        0
    }

    private class Track(val reader: MediaExtractorCompat, number: Int, val format: MediaFormat) {
        init {
            reader.selectTrack(number)
        }

        val mime = format.getString(MediaFormat.KEY_MIME).orEmpty()
        val startCodes = mime == MediaFormat.MIMETYPE_VIDEO_AVC || mime == MediaFormat.MIMETYPE_VIDEO_HEVC
        val ended: Boolean get() = reader.sampleTrackIndex < 0
        var target = -1
    }

    private fun join(context: Context, files: List<File>, folder: File): File {
        val tracks = pickTracks(context, files)
        var muxer: MediaMuxer? = null
        try {
            if (tracks.isEmpty()) throw EngineException(NOT_VIDEO)
            val webm = tracks.any { track -> listOf("vp8", "vp9", "opus", "vorbis").any(track.mime::endsWith) }
            val output = File(folder, if (webm) "joined.webm" else "joined.mp4")
            output.delete()
            muxer = MediaMuxer(
                output.path,
                if (webm) MediaMuxer.OutputFormat.MUXER_OUTPUT_WEBM
                else MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4,
            )
            for (track in tracks) track.target = muxer.addTrack(track.format)
            if (!webm) rotation(files.first())?.let(muxer::setOrientationHint)
            muxer.start()
            copy(tracks, muxer)
            muxer.stop()
            return output
        } catch (_: IllegalArgumentException) {
            throw EngineException(NO_JOIN)
        } catch (_: IllegalStateException) {
            throw EngineException(NO_JOIN)
        } finally {
            runCatching { muxer?.release() }
            tracks.forEach { it.reader.release() }
        }
    }

    /** The first picture track and one sound track; a separate audio file wins over built-in sound. */
    private fun pickTracks(context: Context, files: List<File>): List<Track> {
        var video: Track? = null
        var audio: Track? = null
        for (file in files) {
            val look = reader(context, file)
            try {
                for (number in 0 until look.trackCount) {
                    val format = look.getTrackFormat(number)
                    val mime = format.getString(MediaFormat.KEY_MIME).orEmpty()
                    if (mime.startsWith("video/") && video == null) {
                        video = Track(reader(context, file), number, format)
                    } else if (mime.startsWith("audio/") && (audio == null || file != files.first())) {
                        audio?.reader?.release()
                        audio = Track(reader(context, file), number, format)
                    }
                }
            } finally {
                look.release()
            }
        }
        return listOfNotNull(video, audio)
    }

    private fun copy(tracks: List<Track>, muxer: MediaMuxer) {
        val largest = tracks.maxOf {
            if (it.format.containsKey(MediaFormat.KEY_MAX_INPUT_SIZE)) {
                it.format.getInteger(MediaFormat.KEY_MAX_INPUT_SIZE)
            } else {
                0
            }
        }
        val buffer = ByteBuffer.allocateDirect(maxOf(largest, 4 * 1024 * 1024))
        val aligned = ByteBuffer.allocateDirect(buffer.capacity() / 2 * 3)
        val info = MediaCodec.BufferInfo()
        if (tracks.any { it.ended }) throw EngineException(NOT_VIDEO)
        val start = tracks.minOf { it.reader.sampleTime }
        while (true) {
            // Always the earliest sample, so sound and picture stay side by side in the file.
            val track = tracks.filterNot { it.ended }.minByOrNull { it.reader.sampleTime } ?: return
            buffer.clear()
            val size = track.reader.readSampleData(buffer, 0)
            if (size < 0) throw EngineException(NO_JOIN)
            var ready = buffer
            if (track.startCodes) {
                val sample = ByteArray(size)
                buffer.position(0)
                buffer.get(sample)
                ready = aligned
                ready.clear()
                ready.put(StartCodes.align(sample))
            }
            val length = if (ready === buffer) size else ready.position()
            val key = track.reader.sampleFlags and MediaCodec.BUFFER_FLAG_KEY_FRAME != 0
            info.set(
                0, length, (track.reader.sampleTime - start).coerceAtLeast(0),
                if (key) MediaCodec.BUFFER_FLAG_KEY_FRAME else 0,
            )
            muxer.writeSampleData(track.target, ready, info)
            track.reader.advance()
        }
    }

    private fun rotation(file: File): Int? {
        val reader = MediaMetadataRetriever()
        return try {
            reader.setDataSource(file.path)
            reader.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)?.toIntOrNull()
        } catch (_: RuntimeException) {
            null
        } finally {
            reader.release()
        }
    }

    class Saved(val uri: String, val mime: String, val size: Long)

    /** Copy into a CamDot folder in Movies, Music or Pictures. */
    fun publish(context: Context, file: File, title: String): Saved {
        val extension = file.extension.lowercase()
        val audio = extension in AUDIO
        val image = extension in IMAGE
        val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(extension)
            ?: if (audio) "audio/$extension" else "video/$extension"
        val directory = when {
            audio -> Environment.DIRECTORY_MUSIC
            image -> Environment.DIRECTORY_PICTURES
            else -> Environment.DIRECTORY_MOVIES
        }
        val name = "${safeName(title)}.$extension"
        val size = file.length()
        if (Build.VERSION.SDK_INT < 29) {
            return Saved(publishLegacy(context, file, directory, name, mime), mime, size)
        }
        val collection = when {
            audio -> MediaStore.Audio.Media.EXTERNAL_CONTENT_URI
            image -> MediaStore.Images.Media.EXTERNAL_CONTENT_URI
            else -> MediaStore.Video.Media.EXTERNAL_CONTENT_URI
        }
        val resolver = context.contentResolver
        val uri = resolver.insert(
            collection,
            ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                put(MediaStore.MediaColumns.MIME_TYPE, mime)
                put(MediaStore.MediaColumns.RELATIVE_PATH, "$directory/CamDot")
                put(MediaStore.MediaColumns.IS_PENDING, 1)
            },
        ) ?: throw EngineException(NO_SAVE)
        try {
            val written = resolver.openOutputStream(uri)?.use { out ->
                file.inputStream().use { it.copyTo(out, 1 shl 16) }
            }
            if (written != size) throw IOException("short write")
            val ready = ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }
            resolver.update(uri, ready, null, null)
        } catch (_: IOException) {
            resolver.delete(uri, null, null)
            throw EngineException(NO_SAVE)
        }
        return Saved(uri.toString(), mime, size)
    }

    @Suppress("DEPRECATION")
    private fun publishLegacy(context: Context, file: File, directory: String, name: String, mime: String): String {
        val folder = File(Environment.getExternalStoragePublicDirectory(directory), "CamDot")
        if (!folder.isDirectory && !folder.mkdirs()) {
            throw EngineException("Allow CamDot to use storage, then press Retry.")
        }
        var target = File(folder, name)
        var number = 1
        while (target.exists()) {
            target = File(folder, "${name.substringBeforeLast('.')} (${number++}).${file.extension}")
        }
        try {
            file.copyTo(target)
        } catch (_: IOException) {
            target.delete()
            throw EngineException(NO_SAVE)
        }
        MediaScannerConnection.scanFile(context, arrayOf(target.path), arrayOf(mime), null)
        return FileProvider.getUriForFile(context, "${context.packageName}.files", target).toString()
    }

    fun exists(context: Context, uri: String): Boolean = runCatching {
        context.contentResolver.openFileDescriptor(Uri.parse(uri), "r")?.use { true }
    }.getOrNull() ?: false

    fun delete(context: Context, uri: String): Boolean =
        runCatching { context.contentResolver.delete(Uri.parse(uri), null, null) > 0 }.getOrDefault(false)

    /** A title as a file name: no path characters, and short enough for any file system. */
    fun safeName(title: String): String {
        var name = title.replace(Regex("""[\\/:*?"<>|\p{Cntrl}]+"""), " ")
            .replace(Regex("""\s+"""), " ").trim(' ', '.')
        while (name.toByteArray().size > 180) {
            name = name.substring(0, name.offsetByCodePoints(name.length, -1))
        }
        return name.trim(' ', '.').ifEmpty { "video" }
    }
}
