package com.camdot.tools.ui

/** Undo and redo for one text field. Quick typing counts as one step. */
class TextHistory(private val now: () -> Long = System::currentTimeMillis) {
    private val states = mutableListOf("")
    private var at = 0
    private var lastChange = 0L

    val canUndo: Boolean get() = at > 0
    val canRedo: Boolean get() = at < states.lastIndex

    /** Remember [text]; what could be redone is gone then, as in any editor. */
    fun changed(text: String) {
        if (text == states[at]) return
        val time = now()
        val typing = canUndo && !canRedo && time - lastChange < TYPING_MS &&
            kotlin.math.abs(text.length - states[at].length) == 1
        lastChange = time
        while (canRedo) states.removeAt(states.lastIndex)
        if (typing) {
            states[at] = text
            return
        }
        states += text
        if (states.size > LIMIT) states.removeAt(0)
        at = states.lastIndex
    }

    fun undo(): String = step(-1)

    fun redo(): String = step(1)

    private fun step(by: Int): String {
        at = (at + by).coerceIn(0, states.lastIndex)
        lastChange = 0
        return states[at]
    }

    private companion object {
        const val TYPING_MS = 800L
        const val LIMIT = 100
    }
}
