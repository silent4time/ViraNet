package ir.viranet

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Outline
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.view.Gravity
import android.view.View
import android.view.ViewOutlineProvider
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.Space
import android.widget.TextView
import java.util.Locale

/** viranet palette and small view helpers for the programmatic UI (no XML layouts, no extra libraries). */
object Palette {
    val navy = Color.parseColor("#16324F")
    val navyDeep = Color.parseColor("#0C1D30")
    val teal = Color.parseColor("#0F6E6B")
    val tealBright = Color.parseColor("#14918C")
    val tealSoft = Color.parseColor("#E2F1F0")
    val ink = Color.parseColor("#13202E")
    val muted = Color.parseColor("#5C6B7A")
    val faint = Color.parseColor("#8A97A5")
    val line = Color.parseColor("#D3DCE5")
    val fieldLine = Color.parseColor("#16324F")
    val paper = Color.parseColor("#F1F4F8")
    val card = Color.WHITE
    val danger = Color.parseColor("#B3261E")
    val dangerSoft = Color.parseColor("#FCEBEA")
    val amber = Color.parseColor("#B86E00")
    val amberSoft = Color.parseColor("#FFF3E0")
    val idleSoft = Color.parseColor("#E8EDF3")
}

/** Persian digits and number formats shared by the screens (pure, unit tested). */
object Fmt {
    fun fa(n: Any?): String = n.toString().map { if (it in '0'..'9') '۰' + (it - '0') else it }.joinToString("")

    /**
     * Subscription date only, as yyyy/mm/dd. The year stays on the left and the day on the right.
     * A clock time after the date is dropped.
     */
    fun jalaliDate(raw: String): String {
        val ascii = raw.map {
            when (it) {
                in '۰'..'۹' -> '0' + (it - '۰')
                in '٠'..'٩' -> '0' + (it - '٠')
                else -> it
            }
        }.joinToString("")
        val m = Regex("""(\d{4})\D+(\d{1,2})\D+(\d{1,2})""").find(ascii) ?: return fa(raw)
        return fa("${m.groupValues[1]}/${m.groupValues[2].padStart(2, '0')}/${m.groupValues[3].padStart(2, '0')}")
    }
    /** Persian digits with the Persian decimal separator, for measured values. */
    fun dec(s: String): String = fa(s).replace('.', '٫')
    fun money(n: Long): String = fa(String.format(Locale.US, "%,d", n)).replace(',', '٬')

    /** Value and unit of a transfer rate in bytes per second; null value when unknown. */
    fun rate(bps: Double): Pair<String, String> {
        if (bps < 0 || bps.isNaN()) return "—" to ""
        return when {
            bps >= 1024 * 1024 -> dec(String.format(Locale.US, "%.1f", bps / (1024 * 1024))) to "مگابایت/ثانیه"
            bps >= 1024 -> fa(String.format(Locale.US, "%.0f", bps / 1024)) to "کیلوبایت/ثانیه"
            else -> fa(String.format(Locale.US, "%.0f", bps)) to "بایت/ثانیه"
        }
    }

    fun total(n: Long): String {
        if (n < 0) return "—"
        return when {
            n >= 1024L * 1024 * 1024 -> dec(String.format(Locale.US, "%.2f", n / (1024.0 * 1024 * 1024))) + " گیگابایت"
            n >= 1024L * 1024 -> dec(String.format(Locale.US, "%.1f", n / (1024.0 * 1024))) + " مگابایت"
            n >= 1024 -> fa(String.format(Locale.US, "%.0f", n / 1024.0)) + " کیلوبایت"
            else -> fa(n) + " بایت"
        }
    }

    /** Flag emoji for a two-letter country code, or null when the country is not known. */
    fun flag(code: String?): String? {
        val c = code?.trim()?.uppercase() ?: return null
        if (!c.matches(Regex("[A-Z]{2}"))) return null
        val base = 0x1F1E6
        return String(Character.toChars(base + c[0].code - 'A'.code)) + String(Character.toChars(base + c[1].code - 'A'.code))
    }

    fun looksLikeIp(s: String): Boolean {
        val v4 = Regex("""^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$""").matchEntire(s) ?: return s.count { it == ':' } >= 2 &&
            s.all { it.isDigit() || it in 'a'..'f' || it in 'A'..'F' || it == ':' }
        return v4.groupValues.drop(1).all { it.toInt() in 0..255 }
    }

    /** Local tunnel address from the OpenVPN CONNECTED state message ("SUCCESS,10.8.0.6,..."). */
    fun tunnelFromState(state: String?, msg: String?): String? {
        if (state != "CONNECTED") return null
        val parts = (msg ?: "").split(',')
        if (parts.size < 2) return null
        val local = parts[1].trim()
        return if (looksLikeIp(local)) local else null
    }
}

class Ui(private val c: Context, val font: Typeface, val bold: Typeface) {
    fun dp(v: Int) = (v * c.resources.displayMetrics.density).toInt()
    fun dpf(v: Float) = v * c.resources.displayMetrics.density

    fun text(t: CharSequence, size: Float = 15f, b: Boolean = false, color: Int = Palette.ink) = TextView(c).apply {
        text = t; textSize = size; typeface = if (b) bold else font; setTextColor(color)
        textDirection = View.TEXT_DIRECTION_ANY_RTL
        setLineSpacing(0f, 1.15f)
    }

    fun fill(color: Int, r: Float = 16f) = GradientDrawable().apply { setColor(color); cornerRadius = dpf(r) }
    fun outline(color: Int, stroke: Int, bg: Int = Color.WHITE, r: Float = 14f) = GradientDrawable().apply {
        setColor(bg); cornerRadius = dpf(r); setStroke(dp(stroke), color)
    }
    fun oval(color: Int) = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(color) }
    fun ripple(bg: android.graphics.drawable.Drawable?, rippleColor: Int = 0x22000000) =
        RippleDrawable(ColorStateList.valueOf(rippleColor), bg, bg ?: fill(Color.WHITE, 12f))

    fun gap(l: LinearLayout, h: Int) = l.addView(Space(c), LinearLayout.LayoutParams(1, dp(h)))

    fun icon(res: Int, tint: Int, size: Int = 22) = ImageView(c).apply {
        setImageResource(res); imageTintList = ColorStateList.valueOf(tint)
        layoutParams = LinearLayout.LayoutParams(dp(size), dp(size))
        scaleType = ImageView.ScaleType.FIT_CENTER
        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    fun mark(size: Int) = ImageView(c).apply {
        setImageResource(de.blinkt.openvpn.R.drawable.vn_mark)
        scaleType = ImageView.ScaleType.FIT_CENTER
        contentDescription = "viranet"
        layoutParams = LinearLayout.LayoutParams(dp(size), dp(size))
        outlineProvider = object : ViewOutlineProvider() {
            override fun getOutline(view: View, o: Outline) { o.setRoundRect(0, 0, view.width, view.height, view.width * 0.22f) }
        }
        clipToOutline = true
    }

    fun card(radius: Float = 20f, pad: Int = 18) = LinearLayout(c).apply {
        orientation = LinearLayout.VERTICAL
        background = fill(Palette.card, radius)
        setPaddingRelative(dp(pad), dp(pad), dp(pad), dp(pad))
        elevation = dpf(1.5f)
    }

    fun primary(t: String, color: Int = Palette.teal, onClick: () -> Unit) = TextView(c).apply {
        text = t; typeface = bold; textSize = 16f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
        background = ripple(fill(color, 14f), 0x33FFFFFF)
        minHeight = dp(54); isClickable = true; isFocusable = true
        setOnClickListener { onClick() }
    }

    fun secondary(t: String, color: Int = Palette.teal, onClick: () -> Unit) = TextView(c).apply {
        text = t; typeface = bold; textSize = 15f; setTextColor(color); gravity = Gravity.CENTER
        background = ripple(outline(color, 1, Color.WHITE, 14f), 0x2216324F)
        minHeight = dp(50); isClickable = true; isFocusable = true
        setOnClickListener { onClick() }
    }

    fun link(t: String, color: Int = Palette.teal, size: Float = 14f, onClick: () -> Unit) = text(t, size, true, color).apply {
        gravity = Gravity.CENTER; minHeight = dp(44); setPaddingRelative(dp(8), 0, dp(8), 0)
        background = ripple(null, 0x2216324F); isClickable = true; isFocusable = true
        setOnClickListener { onClick() }
    }

    /** Same line as the user panel footer. Shown under every screen. */
    fun copyright() = text("© ویرانت — طراحی و توسعه توسط ویرانت", 11.5f, false, Palette.faint).apply {
        gravity = Gravity.CENTER
        setPaddingRelative(dp(12), dp(8), dp(12), dp(8))
    }

    fun iconButton(res: Int, tint: Int, desc: String, onClick: () -> Unit) = ImageView(c).apply {
        setImageResource(res); imageTintList = ColorStateList.valueOf(tint)
        scaleType = ImageView.ScaleType.CENTER_INSIDE
        setPaddingRelative(dp(10), dp(10), dp(10), dp(10))
        layoutParams = LinearLayout.LayoutParams(dp(44), dp(44))
        background = ripple(null, 0x2216324F); contentDescription = desc
        isClickable = true; isFocusable = true
        setOnClickListener { onClick() }
    }

    /** Big value with a small unit underneath-style suffix in one TextView. */
    fun valueUnit(value: String, unit: String, valueColor: Int = Palette.ink): CharSequence {
        val b = SpannableStringBuilder(value)
        if (unit.isNotEmpty()) {
            val s = b.length
            b.append(" ").append(unit)
            b.setSpan(RelativeSizeSpan(0.62f), s, b.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            b.setSpan(ForegroundColorSpan(Palette.muted), s, b.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        b.setSpan(ForegroundColorSpan(valueColor), 0, value.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        return b
    }
}
