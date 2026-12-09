package com.camdot.tools

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Shader
import android.util.AttributeSet
import android.view.View
import android.view.animation.LinearInterpolator

/** Rounded placeholder with one shared sweep so many skeletons stay cheap. */
class ShimmerView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
) : View(context, attrs) {

    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val rect = RectF()

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        Pulse.attach(this)
    }

    override fun onDetachedFromWindow() {
        Pulse.detach(this)
        super.onDetachedFromWindow()
    }

    override fun onDraw(canvas: Canvas) {
        if (width == 0 || height == 0) return
        val radius = if (height < dp(24)) height / 2f else dp(12).toFloat()
        rect.set(0f, 0f, width.toFloat(), height.toFloat())
        paint.shader = null
        paint.color = 0xFF2A2A2E.toInt()
        canvas.drawRoundRect(rect, radius, radius, paint)
        val travel = width * 1.6f
        val start = -width * 0.6f + Pulse.phase * travel
        paint.shader = LinearGradient(
            start,
            0f,
            start + width * 0.55f,
            height * 0.2f,
            intArrayOf(0x002A2A2E, 0xFF6A6A74.toInt(), 0x002A2A2E),
            floatArrayOf(0f, 0.5f, 1f),
            Shader.TileMode.CLAMP,
        )
        canvas.drawRoundRect(rect, radius, radius, paint)
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    private object Pulse {
        private val views = HashSet<View>()
        private var animator: ValueAnimator? = null
        var phase = 0f
            private set

        fun attach(view: View) {
            views.add(view)
            if (animator != null) return
            animator = ValueAnimator.ofFloat(0f, 1f).apply {
                duration = 1100L
                repeatCount = ValueAnimator.INFINITE
                interpolator = LinearInterpolator()
                addUpdateListener {
                    phase = it.animatedValue as Float
                    views.forEach { item -> item.invalidate() }
                }
                start()
            }
        }

        fun detach(view: View) {
            views.remove(view)
            if (views.isNotEmpty()) return
            animator?.cancel()
            animator = null
        }
    }
}
