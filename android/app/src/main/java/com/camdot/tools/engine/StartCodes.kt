package com.camdot.tools.engine

/** Markers between the parts of an H.264 or H.265 picture. */
object StartCodes {
    /**
     * The same picture with every marker written as 00 00 00 01.
     *
     * Streams also use 00 00 01. Android's MP4 writer counts on four bytes, and a shorter marker
     * makes it abort the whole app.
     */
    fun align(sample: ByteArray): ByteArray {
        val starts = ArrayList<Int>()
        var index = 0
        while (index + 2 < sample.size) {
            if (sample[index] == ZERO && sample[index + 1] == ZERO && sample[index + 2] == ONE) {
                starts += index + 3
                index += 3
            } else {
                index += 1
            }
        }
        if (starts.isEmpty()) return sample
        val parts = starts.mapIndexed { number, start ->
            var end = if (number + 1 < starts.size) starts[number + 1] - 3 else sample.size
            while (end > start && sample[end - 1] == ZERO) end -= 1 // Padding, or half of the next marker.
            start until end
        }.filterNot { it.isEmpty() }
        val output = ByteArray(parts.sumOf { it.count() + 4 })
        var position = 0
        for (part in parts) {
            output[position + 3] = ONE
            position += 4
            sample.copyInto(output, position, part.first, part.last + 1)
            position += part.count()
        }
        return output
    }

    private const val ZERO: Byte = 0
    private const val ONE: Byte = 1
}
