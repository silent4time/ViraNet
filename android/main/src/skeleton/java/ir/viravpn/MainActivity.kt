package ir.viravpn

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
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.widget.*
import de.blinkt.openvpn.core.ConnectionStatus
import de.blinkt.openvpn.core.VpnStatus
import org.json.JSONObject
import kotlin.concurrent.thread

class MainActivity : Activity(), VpnStatus.StateListener {
    private val ui = Handler(Looper.getMainLooper())
    private val prefs by lazy { getSharedPreferences("vira", Context.MODE_PRIVATE) }
    private lateinit var font: Typeface
    private lateinit var bold: Typeface
    private val primary = Color.parseColor("#3B2FC9")
    private var pending: JSONObject? = null
    private var connectedName: String? = null
    private var vpnState: ConnectionStatus = ConnectionStatus.LEVEL_NOTCONNECTED
    private var stateText: TextView? = null

    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        Config.load(this)
        window.decorView.layoutDirection = View.LAYOUT_DIRECTION_RTL
        font = Typeface.createFromAsset(assets, "fonts/Vazirmatn-Regular.ttf")
        bold = Typeface.createFromAsset(assets, "fonts/Vazirmatn-Bold.ttf")
        if (Build.VERSION.SDK_INT >= 33) requestPermissions(arrayOf("android.permission.POST_NOTIFICATIONS"), 1)
        if (prefs.contains("user")) { showHome(cached()); refresh() } else showLogin()
        thread { val u = Updater.check(this); if (u != null) runOnUiThread { Updater.notify(this, u) } }
        if (intent?.getBooleanExtra("vira_about", false) == true) showAbout()
    }
    override fun onNewIntent(i: Intent) { super.onNewIntent(i); if (i.getBooleanExtra("vira_about", false)) showAbout() }

    private fun showAbout(): Unit = page("درباره و به‌روزرسانی", back = { if (prefs.contains("cache")) showHome(cached()) else showLogin() }) { c ->
        c.addView(card(tv(title(), 18f, true), tv("نسخه نصب‌شده: " + fa(Updater.currentName(this)) + " (" + fa(Updater.currentCode(this)) + ")")))
        gap(c); val st = tv("در حال بررسی نسخه جدید…"); c.addView(st)
        thread {
            var err: String? = null
            val u = try { Updater.check(this, force = true) } catch (e: Exception) { err = e.message ?: "بررسی نسخه ناموفق بود"; null }
            runOnUiThread {
                if (err != null) { st.text = err; return@runOnUiThread }
                if (u == null) { st.text = "شما آخرین نسخه را دارید ✅"; return@runOnUiThread }
                st.text = "نسخه جدید " + fa(u.name) + " آماده است" + (if (u.notes.isNotBlank()) "\n\n" + u.notes else "")
                gap(c)
                val b = btn("به‌روزرسانی") {}
                b.setOnClickListener { b.isEnabled = false; b.text = "در حال دانلود…"
                    thread { val r = try { Updater.downloadAndInstall(this, u); null } catch (e: Exception) { e.message ?: "خطا" }
                        runOnUiThread { b.isEnabled = true; b.text = "به‌روزرسانی"; if (r != null) toast(r) } } }
                c.addView(b)
            }
        }
    }
    override fun onResume() { super.onResume(); VpnStatus.addStateListener(this) }
    override fun onPause() { VpnStatus.removeStateListener(this); super.onPause() }

    // ---------- small view helpers (Vazirmatn everywhere, RTL)
    private fun fa(n: Any?) = n.toString().map { if (it in '0'..'9') '۰' + (it - '0') else it }.joinToString("")
    private fun money(n: Long) = fa(String.format("%,d", n).replace(',', '٬'))
    private fun tv(t: String, size: Float = 15f, b: Boolean = false, color: Int = Color.parseColor("#1D2340")) =
        TextView(this).apply { text = t; textSize = size; typeface = if (b) bold else font; setTextColor(color)
            textDirection = View.TEXT_DIRECTION_RTL; setPadding(0, 8, 0, 8) }
    private fun bg(c: Int, r: Float = 28f) = GradientDrawable().apply { setColor(c); cornerRadius = r }
    private fun btn(t: String, c: Int = primary, f: () -> Unit) = Button(this).apply {
        text = t; typeface = bold; textSize = 15f; setTextColor(Color.WHITE); background = bg(c); isAllCaps = false
        setOnClickListener { f() } }
    private fun input(hint: String, pass: Boolean = false, num: Boolean = false) = EditText(this).apply {
        this.hint = hint; typeface = font; textSize = 15f; setPadding(30, 24, 30, 24); background = bg(Color.parseColor("#EEF0F8"))
        inputType = when { pass -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            num -> InputType.TYPE_CLASS_NUMBER; else -> InputType.TYPE_CLASS_TEXT }
        textDirection = View.TEXT_DIRECTION_LOCALE }
    private fun card(vararg v: View) = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL
        background = bg(Color.WHITE); setPadding(36, 28, 36, 28); v.forEach { addView(it) } }
    private fun gap(l: LinearLayout) = l.addView(Space(this), LinearLayout.LayoutParams(1, 24))
    private fun page(title: String, back: (() -> Unit)? = null, body: (LinearLayout) -> Unit) {
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(36, 36, 36, 36) }
        val bar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        bar.addView(tv(title, 22f, true), LinearLayout.LayoutParams(0, -2, 1f))
        if (back != null) bar.addView(btn("بازگشت", Color.GRAY, back))
        col.addView(bar); gap(col); body(col)
        setContentView(ScrollView(this).apply { setBackgroundColor(Color.parseColor("#F3F5FB")); addView(col) })
    }
    private fun toast(t: String) = Toast.makeText(this, t, Toast.LENGTH_LONG).show()
    private fun bg(work: () -> JSONObject, done: (JSONObject) -> Unit, fail: (String) -> Unit = { toast(it) }): Unit { thread {
        try { val r = work(); ui.post { done(r) } } catch (e: Exception) { ui.post { fail(e.message ?: "خطا") } } } }

    // ---------- login
    private fun showLogin(): Unit = page(title()) { c ->
        c.addView(btn("درباره و به‌روزرسانی", Color.GRAY) { showAbout() }); gap(c)
        val u = input("نام کاربری"); val p = input("رمز عبور", pass = true)
        u.setText(prefs.getString("user", "")); p.setText(prefs.getString("pass", ""))
        val go = btn("ورود") {}
        go.setOnClickListener {
            go.isEnabled = false; go.text = "در حال بررسی…"
            bg({ Api.login(u.text.toString().trim(), p.text.toString().trim()) }, { r ->
                prefs.edit().putString("user", u.text.toString().trim()).putString("pass", p.text.toString().trim())
                    .putString("cache", r.toString()).apply(); showHome(r)
            }, { toast(it); go.isEnabled = true; go.text = "ورود" })
        }
        c.addView(card(tv("ورود به حساب", 18f, true), u, p, go)); gap(c)
        c.addView(btn("خرید اکانت جدید", Color.parseColor("#1F9D55")) { showBuy("new") })
    }

    private fun cached() = JSONObject(prefs.getString("cache", "{}")!!)
    private fun refresh(): Unit { bg({ Api.login(prefs.getString("user", "")!!, prefs.getString("pass", "")!!) },
        { r -> prefs.edit().putString("cache", r.toString()).apply(); showHome(r) }, { e ->
            if (e.contains("اشتباه")) { toast(e); showLogin() } }) }

    // ---------- home: account + servers
    private fun showHome(r: JSONObject): Unit = page(title()) { c ->
        c.addView(btn("درباره و به‌روزرسانی", Color.GRAY) { showAbout() }); gap(c)
        val active = r.optString("status") == "فعال"
        c.addView(card(
            tv("حساب: " + prefs.getString("user", ""), 16f, true),
            tv("وضعیت: " + r.optString("status", "نامشخص"), color = if (active) Color.parseColor("#1F9D55") else Color.RED),
            tv("تاریخ انقضا: " + fa(r.optString("expire_at_jalali", "-"))),
            tv("روزهای باقی‌مانده: " + fa(r.optInt("remaining_days", 0)) + " روز", 17f, true),
            LinearLayout(this).apply {
                addView(btn("تمدید اکانت") { showBuy("renew") }, LinearLayout.LayoutParams(0, -2, 1f))
                addView(Space(context), LinearLayout.LayoutParams(20, 1))
                addView(btn("خروج", Color.GRAY) { Vpn.stop(this@MainActivity); prefs.edit().remove("cache").remove("pass").apply(); showLogin() },
                    LinearLayout.LayoutParams(0, -2, 1f))
            })); gap(c)
        stateText = tv(stateLabel(), 15f, true, primary); c.addView(stateText)
        val servers = r.optJSONArray("servers")
        for (i in 0 until (servers?.length() ?: 0)) {
            val s = servers!!.getJSONObject(i); val name = s.getString("name")
            val on = connectedName == name && vpnState != ConnectionStatus.LEVEL_NOTCONNECTED
            val row = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL; background = bg(Color.WHITE); setPadding(36, 20, 36, 20) }
            row.addView(tv(name, 17f, true), LinearLayout.LayoutParams(0, -2, 1f))
            row.addView(btn(if (on) "قطع اتصال" else "اتصال", if (on) Color.parseColor("#C62F4B") else primary) {
                if (on) { Vpn.stop(this); connectedName = null; showHome(r) } else connect(name, s.getString("ovpn"))
            })
            c.addView(row); gap(c)
        }
        if ((servers?.length() ?: 0) == 0) c.addView(tv("سروری برای حساب شما تعریف نشده است."))
    }
    private fun title() = Config.appName.ifBlank { packageManager.getApplicationLabel(applicationInfo).toString() }

    private fun connect(name: String, ovpn: String) {
        Vpn.stop(this)
        pending = JSONObject().put("name", name).put("ovpn", ovpn)
        val i = VpnService.prepare(this)
        if (i != null) startActivityForResult(i, 70) else onActivityResult(70, RESULT_OK, null)
    }
    override fun onActivityResult(req: Int, res: Int, data: Intent?) {
        super.onActivityResult(req, res, data)
        val p = pending ?: return
        if (req == 70 && res == RESULT_OK) {
            try {
                connectedName = p.getString("name")
                Vpn.start(this, connectedName!!, p.getString("ovpn"), prefs.getString("user", "")!!, prefs.getString("pass", "")!!)
                showHome(cached())
            } catch (e: Exception) { toast("خطا در اتصال: " + e.message) }
        } else if (req == 70) toast("برای اتصال باید اجازه VPN داده شود")
        pending = null
    }

    private fun stateLabel() = when (vpnState) {
        ConnectionStatus.LEVEL_CONNECTED -> "✅ متصل" + (connectedName?.let { " به $it" } ?: "")
        ConnectionStatus.LEVEL_NOTCONNECTED -> "قطع"
        ConnectionStatus.LEVEL_AUTH_FAILED -> "❌ نام کاربری یا رمز رد شد (اکانت منقضی؟)"
        else -> "در حال اتصال…"
    }
    override fun updateState(state: String?, log: String?, res: Int, level: ConnectionStatus?, i: Intent?) {
        ui.post { vpnState = level ?: vpnState; stateText?.text = stateLabel() }
    }
    override fun setConnectedVPN(uuid: String?) {}

    // ---------- buy / renew (card to card)
    private fun showBuy(kind: String): Unit = page(if (kind == "new") "خرید اکانت جدید" else "تمدید اکانت",
        back = { if (prefs.contains("cache") && prefs.contains("pass")) showHome(cached()) else showLogin() }) { c ->
        val wait = tv("در حال دریافت اطلاعات…"); c.addView(wait)
        bg({ Api.config() }, { cfg ->
            c.removeView(wait)
            val plans = cfg.optJSONArray("plans")
            val group = RadioGroup(this)
            for (i in 0 until (plans?.length() ?: 0)) {
                val p = plans!!.getJSONObject(i)
                if (p.optString("kind") != "both" && p.optString("kind") != kind) continue
                group.addView(RadioButton(this).apply { id = p.getInt("id"); typeface = font; textSize = 15f
                    text = p.getString("title") + " — " + money(p.optLong("price_toman")) + " تومان" })
            }
            val cardNo = cfg.optString("card_number")
            c.addView(card(tv("۱. پلن را انتخاب کنید", 16f, true), group)); gap(c)
            c.addView(card(tv("۲. مبلغ را به این کارت واریز کنید", 16f, true),
                tv(fa(cardNo.chunked(4).joinToString(" - ")), 20f, true, primary).apply { textDirection = View.TEXT_DIRECTION_LTR },
                tv("به نام: " + cfg.optString("card_holder") + "   " + cfg.optString("card_bank")),
                btn("کپی شماره کارت", Color.GRAY) {
                    (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("card", cardNo)); toast("کپی شد") })); gap(c)
            val track = input("کد پیگیری / شماره مرجع", num = true); val last4 = input("۴ رقم آخر کارت شما", num = true)
            val send = btn("ثبت پرداخت") {}
            send.setOnClickListener {
                if (group.checkedRadioButtonId == -1) return@setOnClickListener toast("یک پلن انتخاب کنید")
                if (track.text.length < 4) return@setOnClickListener toast("کد پیگیری را وارد کنید")
                send.isEnabled = false
                bg({ Api.order(kind, group.checkedRadioButtonId, track.text.toString(), last4.text.toString(),
                    prefs.getString("user", "")!!, prefs.getString("pass", "")!!) }, { o ->
                    prefs.edit().putInt("order_id", o.getInt("id")).putString("order_token", o.getString("token")).apply()
                    showOrder()
                }, { toast(it); send.isEnabled = true })
            }
            c.addView(card(tv("۳. اطلاعات پرداخت را ثبت کنید", 16f, true), track, last4, send))
            if (cfg.optString("support_text").isNotBlank()) { gap(c); c.addView(tv(cfg.optString("support_text"))) }
            if (prefs.contains("order_id")) { gap(c); c.addView(btn("پیگیری آخرین سفارش", Color.GRAY) { showOrder() }) }
        }, { wait.text = it })
    }

    private fun showOrder(): Unit = page("پیگیری سفارش", back = { if (prefs.contains("pass") && prefs.contains("cache")) showHome(cached()) else showLogin() }) { c ->
        val st = tv("…", 17f, true); val info = tv(""); c.addView(card(st, info))
        val id = prefs.getInt("order_id", 0); val tok = prefs.getString("order_token", "")!!
        fun poll() {
            bg({ Api.orderStatus(id, tok) }, { o ->
                st.text = "سفارش " + fa(id) + ": " + o.optString("status_fa")
                when (o.optString("status")) {
                    "done" -> {
                        if (!o.isNull("password")) {
                            prefs.edit().putString("user", o.getString("username")).putString("pass", o.getString("password")).apply()
                            info.text = "نام کاربری: " + o.getString("username") + "\nرمز عبور: " + o.getString("password") +
                                "\nانقضا: " + fa(o.optString("expire_at_jalali")) + "\n\nاطلاعات ذخیره شد."
                        } else info.text = "تمدید انجام شد. انقضای جدید: " + fa(o.optString("expire_at_jalali", ""))
                        prefs.edit().remove("order_id").apply()
                        c.addView(btn("ورود به حساب") { refresh(); showHome(cached()) })
                    }
                    "rejected" -> info.text = "پرداخت توسط مدیر تایید نشد. با پشتیبانی تماس بگیرید."
                    else -> { info.text = "پس از تایید پرداخت توسط مدیر، اکانت به‌طور خودکار آماده می‌شود. این صفحه را باز نگه دارید."
                        ui.postDelayed({ if (st.isAttachedToWindow) poll() }, 5000) }
                }
            }, { info.text = it; ui.postDelayed({ if (st.isAttachedToWindow) poll() }, 8000) })
        }
        poll()
    }
}
