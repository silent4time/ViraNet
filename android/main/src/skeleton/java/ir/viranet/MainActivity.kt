package ir.viranet

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.VpnService
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.widget.*
import de.blinkt.openvpn.R
import de.blinkt.openvpn.core.ConnectionStatus
import de.blinkt.openvpn.core.VpnStatus
import org.json.JSONArray
import org.json.JSONObject
import kotlin.concurrent.thread

class MainActivity : Activity(), VpnStatus.StateListener, VpnStatus.ByteCountListener {
    private companion object { const val FALLBACK_MS = 35_000L }
    private val ui = Handler(Looper.getMainLooper())
    private val prefs by lazy { getSharedPreferences("vira", Context.MODE_PRIVATE) }
    private lateinit var font: Typeface
    private lateinit var bold: Typeface
    private val navy = Color.parseColor("#16324F")
    private val teal = Color.parseColor("#0F6E6B")
    private val ink = Color.parseColor("#1C2833")
    private val muted = Color.parseColor("#5C6B7A")
    private val danger = Color.parseColor("#9B2335")
    private val paper = Color.parseColor("#F4F7FB")
    private val line = Color.parseColor("#E3E8EE")
    private var pending: JSONObject? = null
    private var selectedId = -1
    private var selectedName: String? = null
    private var stopping = false
    private var vpnState: ConnectionStatus = ConnectionStatus.LEVEL_NOTCONNECTED
    private var stateText: TextView? = null
    private var circleView: TextView? = null
    private var speedInView: TextView? = null
    private var speedOutView: TextView? = null
    private var totalInView: TextView? = null
    private var totalOutView: TextView? = null
    private var tunnelView: TextView? = null
    private var sampleIn = -1L
    private var sampleOut = -1L
    private var sampleAt = 0L
    private var downBps = -1.0
    private var upBps = -1.0
    private var totalIn = -1L
    private var totalOut = -1L
    private var tunnelIp: String? = null

    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        Config.load(this)
        window.decorView.layoutDirection = View.LAYOUT_DIRECTION_RTL
        font = Typeface.createFromAsset(assets, "fonts/Vazirmatn-Regular.ttf")
        bold = Typeface.createFromAsset(assets, "fonts/Vazirmatn-Bold.ttf")
        if (Build.VERSION.SDK_INT >= 33) requestPermissions(arrayOf("android.permission.POST_NOTIFICATIONS"), 1)
        if (prefs.contains("user") && prefs.contains("cache")) { showHome(cached()); refresh() } else showLogin()
        thread { val u = Updater.check(this); if (u != null) runOnUiThread { Updater.notify(this, u) } }
        if (intent?.getBooleanExtra("vira_about", false) == true) showAbout()
    }
    override fun onNewIntent(i: Intent) { super.onNewIntent(i); if (i.getBooleanExtra("vira_about", false)) showAbout() }

    override fun onResume() {
        super.onResume()
        VpnStatus.addStateListener(this)
        VpnStatus.addByteCountListener(this)
    }
    override fun onPause() {
        VpnStatus.removeByteCountListener(this)
        VpnStatus.removeStateListener(this)
        super.onPause()
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()
    private fun fa(n: Any?) = n.toString().map { if (it in '0'..'9') '۰' + (it - '0') else it }.joinToString("")
    private fun money(n: Long) = fa(String.format("%,d", n).replace(',', '٬'))
    private fun tv(t: String, size: Float = 15f, b: Boolean = false, color: Int = ink) =
        TextView(this).apply {
            text = t; textSize = size; typeface = if (b) bold else font; setTextColor(color)
            textDirection = View.TEXT_DIRECTION_RTL
        }
    private fun fill(c: Int, r: Float = 16f) = GradientDrawable().apply { setColor(c); cornerRadius = r * resources.displayMetrics.density }
    private fun stroke(c: Int) = GradientDrawable().apply {
        setColor(Color.WHITE); cornerRadius = 16f * resources.displayMetrics.density
        setStroke(dp(1), c)
    }
    private fun btn(t: String, c: Int = teal, f: () -> Unit) = Button(this).apply {
        text = t; typeface = bold; textSize = 15f; setTextColor(Color.WHITE); background = fill(c, 12f)
        isAllCaps = false; minimumHeight = dp(48); setPadding(dp(16), 0, dp(16), 0)
        setOnClickListener { f() }
    }
    private fun label(t: String) = tv(t, 13f, true, navy).apply { setPadding(0, dp(8), 0, dp(4)) }
    private fun field(pass: Boolean = false, num: Boolean = false) = EditText(this).apply {
        typeface = font; textSize = 16f; setTextColor(ink); minimumHeight = dp(48)
        setPadding(dp(12), dp(10), dp(12), dp(10)); background = fill(Color.parseColor("#F7F9FB"), 12f)
        inputType = when {
            pass -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            num -> InputType.TYPE_CLASS_NUMBER
            else -> InputType.TYPE_CLASS_TEXT
        }
        textDirection = if (num || pass) View.TEXT_DIRECTION_LTR else View.TEXT_DIRECTION_LOCALE
    }
    private fun card(vararg v: View) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL; background = fill(Color.WHITE); setPadding(dp(16), dp(14), dp(16), dp(14))
        v.forEach { addView(it) }
    }
    private fun gap(l: LinearLayout, h: Int = 12) = l.addView(Space(this), LinearLayout.LayoutParams(1, dp(h)))
    private fun brandMark() = ImageView(this).apply {
        setImageResource(R.drawable.app_icon)
        layoutParams = LinearLayout.LayoutParams(dp(32), dp(32)).apply { marginEnd = dp(10) }
        scaleType = ImageView.ScaleType.FIT_CENTER
        contentDescription = "viranet"
    }
    private fun page(screen: String, back: (() -> Unit)? = null, about: Boolean = true, body: (LinearLayout) -> Unit): Unit {
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(16), dp(16), dp(16), dp(20)) }
        val bar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        bar.addView(brandMark())
        bar.addView(tv("viranet", 18f, true, navy), LinearLayout.LayoutParams(0, -2, 1f))
        if (about) bar.addView(btn("درباره", navy) { showAbout() })
        if (back != null) bar.addView(btn("بازگشت", muted, back).apply { (layoutParams as? LinearLayout.LayoutParams)?.marginStart = dp(8) })
        col.addView(bar)
        col.addView(tv(screen, 13f, false, muted).apply { setPadding(0, dp(4), 0, 0) })
        gap(col, 14)
        body(col)
        setContentView(ScrollView(this).apply { setBackgroundColor(paper); addView(col); isFillViewport = true })
    }
    private fun toast(t: String) = Toast.makeText(this, t, Toast.LENGTH_LONG).show()
    private fun work(job: () -> JSONObject, done: (JSONObject) -> Unit, fail: (String) -> Unit = { toast(it) }) {
        thread {
            try { val r = job(); ui.post { done(r) } }
            catch (e: Exception) { ui.post { fail(e.message ?: "خطا") } }
        }
    }

    private fun showAbout(): Unit = page("درباره و به‌روزرسانی", about = false, back = {
        if (prefs.contains("cache") && prefs.contains("user")) showHome(cached()) else showLogin()
    }) { c ->
        c.addView(card(
            tv("نسخه نصب‌شده", 13f, true, navy),
            tv(fa(Updater.currentName(this)) + "  (" + fa(Updater.currentCode(this)) + ")", 18f, true)
        ))
        gap(c)
        val st = tv("در حال بررسی نسخه…", 15f); c.addView(card(st))
        thread {
            var err: String? = null
            val u = try { Updater.check(this, force = true) } catch (e: Exception) { err = e.message ?: "بررسی نسخه ناموفق بود"; null }
            runOnUiThread {
                if (err != null) { st.text = err; st.setTextColor(danger); return@runOnUiThread }
                if (u == null) { st.text = "نسخه جدیدتری اعلام نشده است"; return@runOnUiThread }
                st.text = "نسخه " + fa(u.name) + " آماده دریافت است" + (if (u.notes.isNotBlank()) "\n\n" + u.notes else "")
                val b = btn("به‌روزرسانی") {}
                b.setOnClickListener {
                    b.isEnabled = false; b.text = "در حال دانلود…"
                    thread {
                        val r = try { Updater.downloadAndInstall(this, u); null } catch (e: Exception) { e.message ?: "خطا" }
                        runOnUiThread { b.isEnabled = true; b.text = "به‌روزرسانی"; if (r != null) { st.text = r; st.setTextColor(danger) } }
                    }
                }
                c.addView(Space(this), LinearLayout.LayoutParams(1, dp(12)))
                c.addView(b)
            }
        }
    }

    private fun showLogin(message: String? = null): Unit = page("ورود", about = true) { c ->
        val user = field(); val pass = field(pass = true)
        user.setText(prefs.getString("user", "")); pass.setText(prefs.getString("pass", ""))
        val eye = btn("نمایش", navy) {}
        eye.setOnClickListener {
            val hidden = pass.inputType and InputType.TYPE_TEXT_VARIATION_PASSWORD == InputType.TYPE_TEXT_VARIATION_PASSWORD
            pass.inputType = if (hidden) InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
            else InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            pass.typeface = font; eye.text = if (hidden) "پنهان" else "نمایش"
        }
        val err = tv(message ?: "", 14f, false, danger)
        err.visibility = if (message.isNullOrBlank()) View.GONE else View.VISIBLE
        val go = btn("ورود") {}
        go.setOnClickListener {
            val name = user.text.toString().trim(); val secret = pass.text.toString()
            if (name.isEmpty() || secret.isEmpty()) {
                err.text = "نام کاربری و رمز عبور را وارد کنید"; err.visibility = View.VISIBLE; return@setOnClickListener
            }
            go.isEnabled = false; go.text = "در حال ورود…"
            err.visibility = View.GONE
            thread {
                val r: JSONObject? = try { Api.login(name, secret) } catch (e: ApiError) {
                    // Backend missing or down: keep the pinned baked servers usable; OpenVPN checks the password itself.
                    if (e.offline) offlineAccount() else { ui.post {
                        err.text = e.message; err.visibility = View.VISIBLE; go.isEnabled = true; go.text = "ورود"
                    }; null }
                } catch (e: Exception) { offlineAccount() }
                if (r != null) ui.post {
                    prefs.edit().putString("user", name).putString("pass", secret).putString("cache", r.toString()).apply()
                    showHome(r)
                }
            }
        }
        val passRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            addView(pass, LinearLayout.LayoutParams(0, -2, 1f))
            addView(eye, LinearLayout.LayoutParams(-2, dp(48)).apply { marginStart = dp(8) })
        }
        c.addView(card(label("نام کاربری"), user, label("رمز عبور"), passRow, err, go))
        gap(c)
        c.addView(btn("خرید اکانت جدید", navy) { showBuy("new") })
    }

    private fun offlineAccount(): JSONObject = JSONObject().put("offline", true).put("group", Config.serverGroup)
    private fun cached(): JSONObject = try { JSONObject(prefs.getString("cache", "{}")!!) } catch (_: Exception) { JSONObject() }
    private fun refresh() {
        val name = prefs.getString("user", "") ?: ""
        val secret = prefs.getString("pass", "") ?: ""
        if (name.isEmpty() || secret.isEmpty()) return
        work({ Api.login(name, secret) }, { r ->
            prefs.edit().putString("cache", r.toString()).apply()
            showHome(r)
        }, { e -> if (e.contains("اشتباه")) showLogin(e) })
    }

    private fun stateLabel(): String = when {
        stopping -> "در حال قطع"
        vpnState == ConnectionStatus.LEVEL_CONNECTED -> "متصل" + (selectedName?.let { " به $it" } ?: "")
        vpnState == ConnectionStatus.LEVEL_AUTH_FAILED -> "نام کاربری یا رمز برای این سرور پذیرفته نشد"
        vpnState == ConnectionStatus.LEVEL_NONETWORK -> "شبکه در دسترس نیست"
        vpnState == ConnectionStatus.LEVEL_VPNPAUSED -> "اتصال موقتاً متوقف است"
        selectedName != null && vpnState != ConnectionStatus.LEVEL_NOTCONNECTED -> "در حال اتصال به $selectedName"
        else -> "قطع"
    }

    private var circleName = ""
    private var circleReady = false

    private fun metricValue() = tv("—", 16f, true).apply { textDirection = View.TEXT_DIRECTION_LTR }
    private fun pair(aTitle: String, a: TextView, bTitle: String, b: TextView) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        fun col(title: String, value: TextView) = LinearLayout(this@MainActivity).apply {
            orientation = LinearLayout.VERTICAL
            addView(tv(title, 12f, false, muted))
            addView(value)
        }
        addView(col(aTitle, a), LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        addView(Space(this@MainActivity), LinearLayout.LayoutParams(dp(8), 1))
        addView(col(bTitle, b), LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
    }
    private fun flagOf(code: String): String {
        val c = code.trim().uppercase()
        if (!c.matches(Regex("[A-Z]{2}"))) return "🌐"
        val base = 0x1F1E6
        return String(Character.toChars(base + c[0].code - 'A'.code)) + String(Character.toChars(base + c[1].code - 'A'.code))
    }
    private fun rateText(bps: Double): String {
        if (bps < 0 || bps.isNaN()) return "—"
        return when {
            bps >= 1024 * 1024 -> fa(String.format(java.util.Locale.US, "%.1f", bps / (1024 * 1024))) + " مگابایت/ث"
            bps >= 1024 -> fa(String.format(java.util.Locale.US, "%.1f", bps / 1024)) + " کیلوبایت/ث"
            else -> fa(String.format(java.util.Locale.US, "%.0f", bps)) + " بایت/ث"
        }
    }
    private fun totalText(n: Long): String {
        if (n < 0) return "—"
        return when {
            n >= 1024L * 1024 * 1024 -> fa(String.format(java.util.Locale.US, "%.2f", n / (1024.0 * 1024 * 1024))) + " گیگابایت"
            n >= 1024L * 1024 -> fa(String.format(java.util.Locale.US, "%.1f", n / (1024.0 * 1024))) + " مگابایت"
            n >= 1024 -> fa(String.format(java.util.Locale.US, "%.0f", n / 1024.0)) + " کیلوبایت"
            else -> fa(n) + " بایت"
        }
    }
    private fun looksLikeIp(s: String): Boolean {
        val v4 = Regex("""^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$""").matchEntire(s) ?: return s.count { it == ':' } >= 2 &&
            s.all { it.isDigit() || it in 'a'..'f' || it in 'A'..'F' || it == ':' }
        return v4.groupValues.drop(1).all { it.toInt() in 0..255 }
    }
    private fun tunnelFromState(state: String?, msg: String?): String? {
        if (state != "CONNECTED") return null
        val parts = (msg ?: "").split(',')
        if (parts.size < 2) return null
        val local = parts[1].trim()
        return if (looksLikeIp(local)) local else null
    }
    private fun serverById(servers: JSONArray, id: Int): JSONObject? {
        for (i in 0 until servers.length()) {
            val s = servers.optJSONObject(i) ?: continue
            if (s.optInt("id") == id) return s
        }
        return null
    }
    private fun ensureSelection(servers: JSONArray) {
        if (serverById(servers, selectedId) != null) return
        if (selectedName != null) {
            for (i in 0 until servers.length()) {
                val s = servers.optJSONObject(i) ?: continue
                if (s.optString("name") == selectedName) { selectedId = s.optInt("id"); return }
            }
        }
        for (i in 0 until servers.length()) {
            val s = servers.optJSONObject(i) ?: continue
            if (Servers.connectable(s)) { selectedId = s.optInt("id"); return }
        }
        selectedId = servers.optJSONObject(0)?.optInt("id") ?: -1
    }
    private fun sessionOn(name: String): Boolean {
        if (name.isBlank() || selectedName != name) return false
        if (stopping) return true
        return vpnState != ConnectionStatus.LEVEL_NOTCONNECTED && vpnState != ConnectionStatus.LEVEL_AUTH_FAILED
    }
    private fun resetTraffic() {
        sampleIn = -1L; sampleOut = -1L; sampleAt = 0L
        downBps = -1.0; upBps = -1.0; totalIn = -1L; totalOut = -1L; tunnelIp = null
        paintMetrics()
    }
    private fun paintMetrics() {
        val on = vpnState == ConnectionStatus.LEVEL_CONNECTED
        speedInView?.text = if (on) rateText(downBps) else "—"
        speedOutView?.text = if (on) rateText(upBps) else "—"
        totalInView?.text = if (on) totalText(totalIn) else "—"
        totalOutView?.text = if (on) totalText(totalOut) else "—"
        tunnelView?.text = when {
            !on -> "—"
            tunnelIp.isNullOrBlank() -> "نامشخص"
            else -> tunnelIp
        }
    }
    private fun paintStatus() {
        stateText?.text = stateLabel()
        stateText?.setTextColor(when (vpnState) {
            ConnectionStatus.LEVEL_CONNECTED -> teal
            ConnectionStatus.LEVEL_AUTH_FAILED, ConnectionStatus.LEVEL_NONETWORK -> danger
            else -> navy
        })
    }
    private fun paintCircle(name: String = circleName, ready: Boolean = circleReady) {
        circleName = name; circleReady = ready
        val v = circleView ?: return
        val live = sessionOn(name)
        v.text = if (live) "قطع" else "اتصال"
        v.isEnabled = live || ready
        v.alpha = if (v.isEnabled) 1f else 0.45f
        (v.background as? GradientDrawable)?.setColor(if (live) danger else teal)
        v.contentDescription = if (live) "قطع" else "اتصال"
    }
    override fun updateByteCount(`in`: Long, out: Long, diffIn: Long, diffOut: Long) {
        ui.post {
            if (vpnState != ConnectionStatus.LEVEL_CONNECTED) return@post
            val now = SystemClock.elapsedRealtime()
            if (sampleIn >= 0 && (`in` < sampleIn || out < sampleOut)) {
                sampleIn = -1L; sampleOut = -1L; sampleAt = 0L; downBps = -1.0; upBps = -1.0
            }
            if (sampleIn >= 0 && now > sampleAt) {
                val dt = (now - sampleAt) / 1000.0
                if (dt in 0.2..30.0) {
                    downBps = (`in` - sampleIn).coerceAtLeast(0) / dt
                    upBps = (out - sampleOut).coerceAtLeast(0) / dt
                }
            }
            sampleIn = `in`; sampleOut = out; sampleAt = now; totalIn = `in`; totalOut = out
            paintMetrics()
        }
    }

    private fun showHome(r: JSONObject): Unit = page("اتصال") { c ->
        circleView = null; speedInView = null; speedOutView = null; totalInView = null; totalOutView = null; tunnelView = null
        val statusColor = when {
            vpnState == ConnectionStatus.LEVEL_CONNECTED -> teal
            vpnState == ConnectionStatus.LEVEL_AUTH_FAILED || vpnState == ConnectionStatus.LEVEL_NONETWORK -> danger
            selectedName != null -> navy
            else -> muted
        }
        stateText = tv(stateLabel(), 18f, true, statusColor)
        val account = r.optString("status", "")
        val servers = Servers.rowsFor(this, r)
        if (servers.length() == 0) {
            c.addView(card(stateText!!, tv("سرور فعالی برای این حساب ثبت نشده است.", 15f, true, danger)))
            return@page
        }
        ensureSelection(servers)
        val chosen = serverById(servers, selectedId)
        val chosenName = chosen?.optString("name").orEmpty()
        val chosenProfiles = Servers.profilesOf(chosen)
        val chosenReady = chosenProfiles.isNotEmpty()
        speedInView = metricValue()
        speedOutView = metricValue()
        totalInView = metricValue()
        totalOutView = metricValue()
        tunnelView = metricValue().apply { textDirection = View.TEXT_DIRECTION_LTR; textAlignment = View.TEXT_ALIGNMENT_VIEW_START }
        val circle = TextView(this).apply {
            typeface = bold; textSize = 18f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(teal) }
            contentDescription = "اتصال یا قطع"
        }
        circleView = circle
        circle.setOnClickListener {
            val live = sessionOn(chosenName)
            if (live) {
                stopping = true; cancelFallback(); Vpn.stop(this); selectedName = null; paintCircle(chosenName, chosenReady); paintStatus()
            } else connect(chosenName, chosenProfiles, r)
        }
        val circleWrap = LinearLayout(this).apply {
            gravity = Gravity.CENTER
            addView(circle, LinearLayout.LayoutParams(dp(132), dp(132)).apply { topMargin = dp(8); bottomMargin = dp(8) })
        }
        val flag = flagOf(chosen?.optString("country").orEmpty())
        val countryLine = if (flag == "🌐") "کشور ثبت نشده" else "کشور از تنظیم مدیر"
        c.addView(card(
            tv("وضعیت اتصال", 13f, true, navy),
            stateText!!,
            circleWrap,
            tv(flag + "  " + chosenName, 16f, true),
            tv(countryLine, 12f, false, muted),
            pair("سرعت دریافت", speedInView!!, "سرعت ارسال", speedOutView!!),
            pair("مجموع دریافت", totalInView!!, "مجموع ارسال", totalOutView!!),
            tv("آی‌پی تونل", 12f, false, muted),
            tunnelView!!,
            tv("آی‌پی عمومی: خوانده نمی‌شود", 13f, false, muted),
            tv("حساب: " + (prefs.getString("user", "") ?: ""), 14f),
            tv("وضعیت اشتراک: " + if (account.isBlank()) "نامشخص" else account, 14f,
                color = if (account == "فعال") teal else ink),
            tv("انقضا: " + fa(r.optString("expire_at_jalali", "—")), 14f, false, muted)
        ))
        if (!chosenReady) {
            gap(c, 8)
            c.addView(tv("پیکربندی این ردیف برای اتصال فرستاده نشده است.", 13f, false, danger))
        }
        val backendGroup = r.optString("group")
        if (!r.optBoolean("offline") && backendGroup.isNotBlank() && !Servers.backendMatches(backendGroup, Config.serverGroup)) {
            gap(c, 8)
            c.addView(tv("این حساب برای گروه دیگری از سرورهاست و ممکن است با این نسخه وصل نشود.", 13f, false, danger))
        }
        gap(c)
        val actions = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        actions.addView(btn("تمدید") { showBuy("renew") }, LinearLayout.LayoutParams(0, dp(48), 1f))
        actions.addView(Space(this), LinearLayout.LayoutParams(dp(8), 1))
        actions.addView(btn("خروج", muted) {
            cancelFallback(); Vpn.stop(this); selectedName = null; selectedId = -1; stopping = false; resetTraffic()
            prefs.edit().remove("cache").remove("pass").apply(); showLogin()
        }, LinearLayout.LayoutParams(0, dp(48), 1f))
        c.addView(actions); gap(c)
        c.addView(tv("سرورهای این حساب", 13f, true, navy))
        for (i in 0 until servers.length()) {
            val s = servers.optJSONObject(i) ?: continue
            val name = s.optString("name")
            if (name.isBlank()) continue
            val id = s.optInt("id")
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                background = stroke(if (id == selectedId) teal else line)
                setPadding(dp(14), dp(10), dp(14), dp(10)); minimumHeight = dp(56)
                isClickable = true
                setOnClickListener { selectedId = id; showHome(r) }
            }
            row.addView(tv(flagOf(s.optString("country")) + "  " + name, 16f, true), LinearLayout.LayoutParams(0, -2, 1f))
            c.addView(row); gap(c, 8)
        }
        paintCircle(chosenName, chosenReady)
        paintMetrics()
    }

    private fun connect(name: String, profiles: List<String>, account: JSONObject) {
        if (profiles.isEmpty()) { toast("پیکربندی این سرور در دسترس نیست"); return }
        stopping = false
        cancelFallback()
        resetTraffic()
        Vpn.stop(this)
        pending = JSONObject().put("name", name).put("ovpns", JSONArray(profiles))
        val ask = VpnService.prepare(this)
        if (ask != null) startActivityForResult(ask, 70) else onActivityResult(70, RESULT_OK, null)
        showHome(account)
    }
    override fun onActivityResult(req: Int, res: Int, data: Intent?) {
        super.onActivityResult(req, res, data)
        val p = pending ?: return
        if (req == 70 && res == RESULT_OK) {
            try {
                selectedName = p.getString("name")
                vpnState = ConnectionStatus.LEVEL_START
                val list = p.getJSONArray("ovpns")
                val profiles = (0 until list.length()).map { list.getString(it) }
                // Same server, several transports (s7: TCP 70 + UDP 71): one profile with every remote, OpenVPN
                // walks them itself. Profiles that cannot share a session are tried one after another instead.
                attempts = OvpnMerge.merge(profiles)?.let { listOf(it) } ?: profiles
                attemptAt = 0
                startAttempt()
                if (prefs.contains("cache")) showHome(cached())
            } catch (e: Exception) {
                selectedName = null
                toast("اتصال شروع نشد: " + (e.message ?: "خطا"))
            }
        } else if (req == 70) {
            selectedName = null
            toast("برای اتصال باید اجازه VPN داده شود")
        }
        pending = null
    }

    private var attempts: List<String> = emptyList()
    private var attemptAt = 0
    private val fallback = Runnable { nextAttempt() }
    private fun cancelFallback() { ui.removeCallbacks(fallback); attempts = emptyList(); attemptAt = 0 }
    private fun startAttempt() {
        val name = selectedName ?: return
        val ovpn = attempts.getOrNull(attemptAt) ?: return
        try { Vpn.start(this, name, ovpn, prefs.getString("user", "")!!, prefs.getString("pass", "")!!) }
        catch (e: Exception) { if (attempts.size < 2) throw e }
        ui.removeCallbacks(fallback)
        if (attempts.size > 1) ui.postDelayed(fallback, FALLBACK_MS)
    }
    private fun nextAttempt() {
        if (attempts.size < 2 || selectedName == null || stopping) return
        if (vpnState == ConnectionStatus.LEVEL_CONNECTED || vpnState == ConnectionStatus.LEVEL_AUTH_FAILED) return
        attemptAt = (attemptAt + 1) % attempts.size
        Vpn.stop(this)
        ui.postDelayed({ if (selectedName != null && !stopping) startAttempt() }, 1500)
    }

    override fun updateState(state: String?, log: String?, res: Int, level: ConnectionStatus?, i: Intent?) {
        ui.post {
            val was = vpnState
            vpnState = level ?: vpnState
            if (vpnState == ConnectionStatus.LEVEL_CONNECTED || vpnState == ConnectionStatus.LEVEL_AUTH_FAILED) ui.removeCallbacks(fallback)
            if (was == ConnectionStatus.LEVEL_CONNECTED && vpnState != ConnectionStatus.LEVEL_CONNECTED) resetTraffic()
            if (vpnState == ConnectionStatus.LEVEL_CONNECTED && state == "CONNECTED") tunnelFromState(state, log)?.let { tunnelIp = it }
            if (vpnState == ConnectionStatus.LEVEL_NOTCONNECTED || vpnState == ConnectionStatus.LEVEL_AUTH_FAILED) {
                stopping = false
                if (sampleIn >= 0 || tunnelIp != null) resetTraffic()
            }
            paintStatus(); paintCircle(); paintMetrics()
        }
    }
    override fun setConnectedVPN(uuid: String?) {}

    private fun showBuy(kind: String): Unit = page(if (kind == "new") "خرید اکانت جدید" else "تمدید اکانت", about = false, back = {
        if (prefs.contains("cache") && prefs.contains("pass")) showHome(cached()) else showLogin()
    }) { c ->
        val wait = tv("در حال دریافت اطلاعات…"); c.addView(wait)
        work({ Api.config() }, { cfg ->
            c.removeView(wait)
            val plans = cfg.optJSONArray("plans") ?: JSONArray()
            val group = RadioGroup(this)
            for (i in 0 until plans.length()) {
                val p = plans.optJSONObject(i) ?: continue
                if (p.optString("kind") != "both" && p.optString("kind") != kind) continue
                group.addView(RadioButton(this).apply {
                    id = p.getInt("id"); typeface = font; textSize = 16f; minimumHeight = dp(48)
                    text = p.getString("title") + " — " + money(p.optLong("price_toman")) + " تومان"
                })
            }
            val cardNo = cfg.optString("card_number")
            c.addView(card(label("پلن"), group)); gap(c)
            c.addView(card(
                label("واریز به این کارت"),
                tv(fa(cardNo.chunked(4).joinToString(" ")), 20f, true, navy).apply { textDirection = View.TEXT_DIRECTION_LTR },
                tv(cfg.optString("card_holder") + "   " + cfg.optString("card_bank"), 14f, false, muted),
                btn("کپی شماره کارت", navy) {
                    (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("card", cardNo))
                    toast("شماره کارت کپی شد")
                }
            )); gap(c)
            val track = field(num = true); val last4 = field(num = true)
            val err = tv("", 14f, false, danger).apply { visibility = View.GONE }
            val send = btn("ثبت پرداخت") {}
            send.setOnClickListener {
                if (group.checkedRadioButtonId == -1) { err.text = "یک پلن انتخاب کنید"; err.visibility = View.VISIBLE; return@setOnClickListener }
                if (track.text.length < 4) { err.text = "کد پیگیری را وارد کنید"; err.visibility = View.VISIBLE; return@setOnClickListener }
                err.visibility = View.GONE; send.isEnabled = false; send.text = "در حال ثبت…"
                work({
                    Api.order(kind, group.checkedRadioButtonId, track.text.toString(), last4.text.toString(),
                        prefs.getString("user", "")!!, prefs.getString("pass", "")!!)
                }, { o ->
                    prefs.edit().putInt("order_id", o.getInt("id")).putString("order_token", o.getString("token")).apply()
                    showOrder()
                }, { err.text = it; err.visibility = View.VISIBLE; send.isEnabled = true; send.text = "ثبت پرداخت" })
            }
            c.addView(card(label("کد پیگیری"), track, label("۴ رقم آخر کارت"), last4, err, send))
            if (cfg.optString("support_text").isNotBlank()) { gap(c); c.addView(tv(cfg.optString("support_text"), 14f, false, muted)) }
            if (prefs.contains("order_id")) { gap(c); c.addView(btn("پیگیری آخرین سفارش", navy) { showOrder() }) }
        }, { wait.text = it; wait.setTextColor(danger) })
    }

    private fun showOrder(): Unit = page("پیگیری سفارش", about = false, back = {
        if (prefs.contains("pass") && prefs.contains("cache")) showHome(cached()) else showLogin()
    }) { c ->
        val st = tv("در حال بررسی سفارش…", 17f, true); val info = tv("", 15f)
        c.addView(card(st, info))
        val id = prefs.getInt("order_id", 0); val tok = prefs.getString("order_token", "") ?: ""
        fun poll() {
            work({ Api.orderStatus(id, tok) }, { o ->
                st.text = "سفارش " + fa(id) + ": " + o.optString("status_fa")
                when (o.optString("status")) {
                    "done" -> {
                        if (!o.isNull("password")) {
                            prefs.edit().putString("user", o.getString("username")).putString("pass", o.getString("password")).apply()
                            info.text = "نام کاربری: " + o.getString("username") + "\nرمز عبور: " + o.getString("password") +
                                "\nانقضا: " + fa(o.optString("expire_at_jalali"))
                        } else info.text = "تمدید انجام شد. انقضای جدید: " + fa(o.optString("expire_at_jalali", ""))
                        prefs.edit().remove("order_id").apply()
                        c.addView(Space(this), LinearLayout.LayoutParams(1, dp(12)))
                        c.addView(btn("ورود به حساب") { refresh(); if (prefs.contains("cache")) showHome(cached()) else showLogin() })
                    }
                    "rejected" -> { info.text = "پرداخت تایید نشد."; info.setTextColor(danger) }
                    else -> {
                        info.text = "بعد از تایید مدیر، نتیجه همین‌جا نشان داده می‌شود."
                        ui.postDelayed({ if (st.isAttachedToWindow) poll() }, 5000)
                    }
                }
            }, { info.text = it; info.setTextColor(danger); ui.postDelayed({ if (st.isAttachedToWindow) poll() }, 8000) })
        }
        poll()
    }
}
