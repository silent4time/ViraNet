package ir.viranet

import android.animation.ObjectAnimator
import android.animation.PropertyValuesHolder
import android.animation.ValueAnimator
import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.res.ColorStateList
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
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.*
import android.widget.AdapterView
import de.blinkt.openvpn.R
import de.blinkt.openvpn.core.ConnectionStatus
import de.blinkt.openvpn.core.VpnStatus
import ir.viranet.ConnectText.Fail
import org.json.JSONArray
import org.json.JSONObject
import kotlin.concurrent.thread

class MainActivity : Activity(), VpnStatus.StateListener, VpnStatus.ByteCountListener {
    companion object {
        const val REQ_VPN = 70
        /** Whole connect attempt; OpenVPN itself retries forever, so the app gives up and explains. */
        const val CONNECT_TIMEOUT_MS = 60_000L
        /** Per-profile time when a row has profiles that cannot be merged into one session. */
        const val FALLBACK_MS = 35_000L
        /** A stop is asynchronous; a new start waits this long after it so the stop cannot hit the new session. */
        const val STOP_SETTLE_MS = 2_000L
        /** NOTCONNECTED while connecting may come from the replaced session; recheck before calling it a failure. */
        const val EXIT_RECHECK_MS = 4_000L
    }

    enum class Phase { IDLE, CONNECTING, CONNECTED, STOPPING, FAILED }

    private val ui = Handler(Looper.getMainLooper())
    private val prefs by lazy { getSharedPreferences("vira", Context.MODE_PRIVATE) }
    private lateinit var font: Typeface
    private lateinit var bold: Typeface
    private lateinit var u: Ui
    private val P = Palette

    // Connection state
    internal var phase = Phase.IDLE
    internal var failKind: Fail? = null
    internal var failDetail: String? = null
    private var progressState: String? = null
    private var vpnState: ConnectionStatus = ConnectionStatus.LEVEL_NOTCONNECTED
    /** True once OpenVPNService was started for the current tap. Events before that belong to the previous session. */
    private var launched = false
    /** A non-connected state arrived after this tap, so a later CONNECTED is this attempt and not a stale snapshot. */
    private var sawDowngrade = false
    private var levelAtStart = ConnectionStatus.LEVEL_NOTCONNECTED
    private var connectMono = 0L
    private var byteBaseIn = -1L
    private var byteBaseOut = -1L
    private var listenersOn = false
    private var resumed = false
    private var uiDirty = false
    private var connectStartedAt = 0L
    private var lastStopAt = 0L
    private var selectedId = -1
    private var activeName: String? = null
    private var pending: List<String>? = null
    private var attempts: List<String> = emptyList()
    private var attemptAt = 0
    /** "Server did not answer" restarts (server_poll / connection-failed) seen in the current attempt. */
    private var unreachableHits = 0
    private var remotesInAttempt = 1
    private var serversCard: View? = null
    private var serverSpinner: Spinner? = null
    /** «بعداً» hides the update dialog until the next time the app is opened. */
    private var updateOfferDismissed = false
    private var account: JSONObject = JSONObject()
    /** Saved account username/password (decrypted from [CredStore] once at start); null = logged out. */
    private var creds: CredStore.Creds? = null
    private fun user() = creds?.user ?: ""
    private fun pass() = creds?.pass ?: ""

    // Traffic
    private var sampleIn = -1L
    private var sampleOut = -1L
    private var sampleAt = 0L
    internal var downBps = -1.0
    internal var upBps = -1.0
    internal var totalIn = -1L
    internal var totalOut = -1L
    internal var tunnelIp: String? = null
    private var exitLine: String? = null
    private var exitPending = false
    private var exitGen = 0

    // Live views of the home screen
    private var homeScroll: ScrollView? = null
    private var detailView: TextView? = null
    private var downView: TextView? = null
    private var upView: TextView? = null
    private var downTotalView: TextView? = null
    private var upTotalView: TextView? = null
    private var tunnelView: TextView? = null
    private var pulse: ValueAnimator? = null
    internal var screen = "login"
    private var backAction: (() -> Unit)? = null
    private var backCallback: Any? = null

    private val watchdog = Runnable { if (phase == Phase.CONNECTING) fail(Fail.TIMEOUT) }
    private val fallback = Runnable { nextAttempt() }
    private val exitCheck = Runnable {
        if (phase == Phase.CONNECTING && vpnState == ConnectionStatus.LEVEL_NOTCONNECTED) {
            if (attempts.size > 1 && attemptAt < attempts.size - 1) nextAttempt() else fail(Fail.EXITED)
        }
    }
    private val stopSettle = Runnable { if (phase == Phase.STOPPING) { launched = false; phase = Phase.IDLE; refreshHome() } }
    /** While the button says "connecting", pull the engine's last level in case the callback was dropped. */
    private val resync = Runnable { resyncFromEngine() }

    override fun onCreate(b: Bundle?) {
        super.onCreate(b)
        Config.load(this)
        window.decorView.layoutDirection = View.LAYOUT_DIRECTION_RTL
        font = Typeface.createFromAsset(assets, "fonts/Vazirmatn-Regular.ttf")
        bold = Typeface.createFromAsset(assets, "fonts/Vazirmatn-Bold.ttf")
        u = Ui(this, font, bold)
        selectedId = prefs.getInt("sel_id", -1)
        activeName = prefs.getString("active_name", null)
        if (Build.VERSION.SDK_INT >= 33) requestPermissions(arrayOf("android.permission.POST_NOTIFICATIONS"), 1)
        listenVpn()
        route()

        if (Config.hasBackend) thread {
            val up = try { Updater.check(this) } catch (_: Exception) { null }
            if (up != null) runOnUiThread { offerUpdate(up) }
            val cfg = try { Api.config() as? JSONObject } catch (_: Exception) { null }
            if (cfg != null) runOnUiThread { rememberClientLinks(cfg) }
        }
        openFromNotification(intent)
    }
    override fun onNewIntent(i: Intent) { super.onNewIntent(i); setIntent(i); openFromNotification(i) }

    /** Body of the update notice opens About. «به‌روزرسانی» opens About and starts the same download. */
    private fun openFromNotification(i: Intent?) {
        if (i == null) return
        val update = i.getBooleanExtra("vira_update", false)
        val about = i.getBooleanExtra("vira_about", false)
        if (!update && !about) return
        i.removeExtra("vira_update"); i.removeExtra("vira_about")
        showAbout(startUpdate = update)
    }

    /** Test hook: Robolectric tests are not in this class, so they cannot call the protected lifecycle methods. */
    internal fun testPause() { onPause() }
    internal fun testResume() { onResume() }

    override fun onResume() {
        super.onResume()
        resumed = true
        listenVpn()
        // Replay can be dropped while the listener was off. Read the engine level directly.
        resyncFromEngine()
        if (uiDirty) { uiDirty = false; if (screen == "home") renderHome() }
        watchConnection()
    }
    override fun onPause() {
        // The listener is removed, but VpnStatus in this process keeps the last level (StatusListener
        // fills it from the :openvpn process). onResume resyncs from that so a CONNECTED missed while
        // the VPN permission dialog or another activity was in front still moves the button.
        resumed = false
        unlistenVpn()
        super.onPause()
    }
    override fun onDestroy() {
        unlistenVpn()
        pulse?.cancel(); ui.removeCallbacksAndMessages(null); super.onDestroy()
    }

    private fun listenVpn() {
        if (listenersOn) return
        listenersOn = true
        VpnStatus.addStateListener(this)
        VpnStatus.addByteCountListener(this)
    }
    private fun unlistenVpn() {
        if (!listenersOn) return
        listenersOn = false
        VpnStatus.removeStateListener(this)
        VpnStatus.removeByteCountListener(this)
    }

    /** Home is visible: rebuild it. Home is paused: remember to rebuild on the next resume. */
    private fun refreshHome() {
        if (screen != "home" || isDestroyed) return
        if (!resumed) { uiDirty = true; return }
        renderHome()
    }

    private fun watchConnection() {
        ui.removeCallbacks(resync)
        if (!isDestroyed && phase == Phase.CONNECTING) ui.postDelayed(resync, 1000)
    }

    /**
     * The UI process and the :openvpn process do not share VpnStatus. StatusListener copies the engine level
     * across. If that copy says CONNECTED and this attempt has actually started, the button must say so even
     * when the StateListener callback was dropped (killed status-callback list, pause, or a stale stop).
     */
    private fun resyncFromEngine() {
        if (isDestroyed) return
        val level = try { VpnStatus.getLastLevel() } catch (_: Exception) { return }
        if (phase == Phase.CONNECTED && level == ConnectionStatus.LEVEL_NOTCONNECTED) {
            onVpnState(VpnStatus.getLastState(), VpnStatus.getLastStateMessage(), level)
            return
        }
        if (phase != Phase.CONNECTING) return
        val waited = SystemClock.elapsedRealtime() - connectMono
        // A level that was already CONNECTED before this tap is the previous session until we see the
        // engine leave it, or until the new start has had time to replace that snapshot.
        val fresh = launched && (sawDowngrade || levelAtStart != ConnectionStatus.LEVEL_CONNECTED || waited >= 2_000L)
        if (level == ConnectionStatus.LEVEL_CONNECTED && fresh) {
            onVpnState(VpnStatus.getLastState(), VpnStatus.getLastStateMessage(), level)
            if (phase == Phase.CONNECTING) watchConnection()
            return
        }
        watchConnection()
    }

    @Deprecated("Activity back for API < 33")
    override fun onBackPressed() {
        val a = backAction
        if (a != null) a() else @Suppress("DEPRECATION") super.onBackPressed()
    }

    private fun setBack(a: (() -> Unit)?) {
        backAction = a
        if (Build.VERSION.SDK_INT >= 33) {
            val d = onBackInvokedDispatcher
            (backCallback as? android.window.OnBackInvokedCallback)?.let { d.unregisterOnBackInvokedCallback(it) }
            backCallback = null
            if (a != null) {
                val cb = android.window.OnBackInvokedCallback { backAction?.invoke() }
                d.registerOnBackInvokedCallback(android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, cb)
                backCallback = cb
            }
        }
    }

    /**
     * Start screen: saved credentials + a backend-confirmed account open the connect screen directly (no login),
     * until the user taps «خروج». A blob the keystore can no longer open is wiped and the login screen explains why.
     * An old 0.4.4 offline account must log in again.
     */
    internal fun route() {
        CredStore.migrateLegacy(this, prefs)
        when (val l = CredStore.load(this)) {
            is CredStore.Loaded.Ok -> {
                creds = l.creds
                if (Login.isConfirmedSession(cached())) { account = cached(); showHome(); refresh() } else showLogin(prefillUser = l.creds.user)
            }
            CredStore.Loaded.Broken -> { wipeSession(); showLogin(Login.MSG_STORE_BROKEN) }
            CredStore.Loaded.None -> showLogin()
        }
    }

    /** Saves a backend-confirmed pair; if the keystore refuses, it stays in memory for this run only. */
    private fun remember(name: String, secret: String, acc: JSONObject? = null) {
        val g = Servers.accountGroup(acc) ?: creds?.takeIf { it.user == name }?.group ?: ""
        creds = CredStore.Creds(name, secret, g)
        if (!CredStore.save(this, name, secret, g)) toast(Login.MSG_NOT_SAVED)
    }

    /** Unified build: a confirmed login whose reply has no known server group is not accepted (no servers to show). */
    private fun unknownGroup(acc: JSONObject) = Config.unified && Servers.accountGroup(acc) == null

    /** Everything that identifies the account on this phone: saved credentials, keystore key, cached account. */
    private fun wipeSession() {
        CredStore.clear(this); creds = null; account = JSONObject()
        prefs.edit().remove("user").remove("pass").remove("cache").remove("cred").remove("last_account")
            .remove("acct_rejected").remove("active_name").commit()
    }
    private fun cached(): JSONObject = try { JSONObject(prefs.getString("cache", "{}")!!) } catch (_: Exception) { JSONObject() }
    private fun toast(t: String) = Toast.makeText(this, t, Toast.LENGTH_LONG).show()
    private fun dp(v: Int) = u.dp(v)
    private fun lp(w: Int, h: Int, weight: Float = 0f) = LinearLayout.LayoutParams(w, h, weight)
    private val MATCH = ViewGroup.LayoutParams.MATCH_PARENT
    private val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT

    private fun versionLabel(): String = try { "نسخهٔ " + Fmt.fa(Updater.currentName(this)) } catch (_: Exception) { "" }

    /**
     * Shows [root]. From Android 15 (targetSdk 35+) windows are edge-to-edge, so system bar insets are applied as
     * padding: on [topTarget] (login hero, drawn behind the status bar) or on the root itself.
     */
    private fun setScreen(name: String, root: View, back: (() -> Unit)?, topTarget: View? = null, darkTop: Boolean = false) {
        pulse?.cancel(); pulse = null
        if (name != "home") { homeScroll = null; detailView = null; downView = null; upView = null
            downTotalView = null; upTotalView = null; tunnelView = null }
        screen = name
        val tTop = topTarget?.paddingTop ?: 0
        val rTop = root.paddingTop; val rBottom = root.paddingBottom
        root.setOnApplyWindowInsetsListener { v, insets ->
            val (top, bottom) = if (Build.VERSION.SDK_INT >= 30) {
                val i = insets.getInsets(android.view.WindowInsets.Type.systemBars() or android.view.WindowInsets.Type.ime())
                i.top to i.bottom
            } else @Suppress("DEPRECATION") (insets.systemWindowInsetTop to insets.systemWindowInsetBottom)
            if (topTarget != null) topTarget.setPadding(topTarget.paddingLeft, tTop + top, topTarget.paddingRight, topTarget.paddingBottom)
            v.setPadding(v.paddingLeft, if (topTarget != null) rTop else rTop + top, v.paddingRight, rBottom + bottom)
            insets
        }
        setContentView(root)
        root.requestApplyInsets()
        statusBar(darkTop)
        setBack(back)
    }

    @Suppress("DEPRECATION")
    private fun statusBar(darkTop: Boolean) {
        window.statusBarColor = if (darkTop) P.navyDeep else P.paper
        window.navigationBarColor = P.paper
        if (Build.VERSION.SDK_INT >= 30) {
            val light = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
            window.insetsController?.setSystemBarsAppearance(if (darkTop) android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS else light, light)
        } else {
            var f = window.decorView.systemUiVisibility
            f = if (darkTop) f and View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR.inv() else f or View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
            if (Build.VERSION.SDK_INT >= 26) f = f or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
            window.decorView.systemUiVisibility = f
        }
    }

    private fun scroller(content: View) = ScrollView(this).apply {
        setBackgroundColor(P.paper); isFillViewport = true; isVerticalScrollBarEnabled = false; addView(content)
    }

    /** Header bar used by the inner pages (about, purchase, order). */
    private fun subPage(title: String, back: () -> Unit, body: (LinearLayout) -> Unit) {
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPaddingRelative(dp(16), dp(10), dp(16), dp(24)) }
        val bar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        bar.addView(u.iconButton(R.drawable.vn_ic_back, P.navy, "بازگشت", back))
        bar.addView(u.text(title, 18f, true, P.navy).apply { setPaddingRelative(dp(4), 0, 0, 0) }, lp(0, WRAP, 1f))
        col.addView(bar)
        u.gap(col, 10)
        body(col)
        col.addView(u.copyright(), lp(MATCH, WRAP))
        setScreen(title, scroller(col), back)
    }

    // ---------------------------------------------------------------- Login

    private fun field(label: String, iconRes: Int, pass: Boolean): Pair<LinearLayout, EditText> {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            background = u.outline(P.fieldLine, 1, Color.WHITE, 14f)
            setPaddingRelative(dp(14), 0, dp(6), 0); minimumHeight = dp(56)
        }
        val edit = EditText(this).apply {
            typeface = font; textSize = 16f; setTextColor(P.ink); background = null
            setPaddingRelative(dp(10), dp(12), dp(10), dp(12)); isSingleLine = true
            inputType = if (pass) InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                // Username: no auto-capitalization, no autocorrect/suggestions (visible-password variation is honoured by
                // keyboards that ignore NO_SUGGESTIONS); the app lowercases and converts Persian digits anyway.
                else InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            textDirection = View.TEXT_DIRECTION_LTR; textAlignment = View.TEXT_ALIGNMENT_VIEW_START
            contentDescription = label
            setOnFocusChangeListener { _, f ->
                box.background = if (f) u.outline(P.teal, 2, Color.WHITE, 14f) else u.outline(P.fieldLine, 1, Color.WHITE, 14f)
            }
        }
        box.addView(u.icon(iconRes, P.muted, 22))
        box.addView(edit, lp(0, WRAP, 1f))
        if (pass) {
            val eye = u.iconButton(R.drawable.vn_ic_eye, P.muted, "نمایش رمز") {}
            eye.setOnClickListener {
                // Compare the whole variation: VISIBLE_PASSWORD (0x90) also carries the PASSWORD bit (0x80).
                val hidden = edit.inputType and InputType.TYPE_MASK_VARIATION == InputType.TYPE_TEXT_VARIATION_PASSWORD
                val sel = edit.selectionEnd
                edit.inputType = if (hidden) InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                    else InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                edit.typeface = font
                if (sel >= 0) edit.setSelection(sel.coerceAtMost(edit.text.length))
                eye.setImageResource(if (hidden) R.drawable.vn_ic_eye_off else R.drawable.vn_ic_eye)
                eye.contentDescription = if (hidden) "پنهان کردن رمز" else "نمایش رمز"
            }
            box.addView(eye)
        }
        val wrap = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(u.text(label, 13.5f, true, P.navy).apply { setPaddingRelative(dp(2), 0, dp(2), dp(6)) })
            addView(box, lp(MATCH, WRAP))
        }
        return wrap to edit
    }

    internal fun showLogin(message: String? = null, prefillUser: String? = null) {
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(P.paper) }

        val hero = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER_HORIZONTAL
            background = GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(P.navyDeep, P.navy, Color.parseColor("#124E5A")))
            setPaddingRelative(dp(16), dp(8), dp(16), dp(64))
        }
        val top = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        top.addView(Space(this), lp(0, 1, 1f))
        top.addView(u.iconButton(R.drawable.vn_ic_info, Color.argb(210, 255, 255, 255), "درباره و به‌روزرسانی") { showAbout() })
        hero.addView(top, lp(MATCH, WRAP))
        hero.addView(u.mark(84).apply { elevation = u.dpf(6f) })
        u.gap(hero, 14)
        hero.addView(u.text("viranet", 30f, true, Color.WHITE).apply { letterSpacing = 0.02f; gravity = Gravity.CENTER }, lp(MATCH, WRAP))
        hero.addView(u.text("اتصال امن، ساده و پایدار", 14.5f, false, Color.argb(215, 255, 255, 255)).apply { gravity = Gravity.CENTER }, lp(MATCH, WRAP))
        root.addView(hero, lp(MATCH, WRAP))

        val card = u.card(22f, 22).apply { elevation = u.dpf(8f) }
        card.addView(u.text("ورود به حساب", 21f, true, P.ink))
        card.addView(u.text("نام کاربری و رمز عبور سرویس خود را وارد کنید.", 14f, false, P.muted).apply { setPaddingRelative(0, dp(2), 0, 0) })
        u.gap(card, 20)
        val (userBox, user) = field("نام کاربری", R.drawable.vn_ic_user, false)
        val (passBox, pass) = field("رمز عبور", R.drawable.vn_ic_lock, true)
        user.setText(prefillUser ?: "")
        user.imeOptions = EditorInfo.IME_ACTION_NEXT or EditorInfo.IME_FLAG_FORCE_ASCII
        pass.imeOptions = EditorInfo.IME_ACTION_DONE or EditorInfo.IME_FLAG_FORCE_ASCII
        card.addView(userBox, lp(MATCH, WRAP)); u.gap(card, 14)
        card.addView(passBox, lp(MATCH, WRAP))
        val errRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            background = u.fill(P.dangerSoft, 12f); setPaddingRelative(dp(12), dp(10), dp(12), dp(10))
        }
        val err = u.text(message ?: "", 14f, false, P.danger)
        errRow.addView(u.icon(R.drawable.vn_ic_alert, P.danger, 20))
        errRow.addView(err, lp(0, WRAP, 1f).apply { marginStart = dp(8) })
        errRow.visibility = if (message.isNullOrBlank()) View.GONE else View.VISIBLE
        u.gap(card, 12)
        card.addView(errRow, lp(MATCH, WRAP))
        u.gap(card, 12)
        val go = u.primary("ورود") {}
        card.addView(go, lp(MATCH, WRAP))
        val checking = u.text(Login.MSG_CHECKING_HINT, 13f, false, P.muted).apply { gravity = Gravity.CENTER; visibility = View.GONE; setPaddingRelative(0, dp(8), 0, 0) }
        card.addView(checking, lp(MATCH, WRAP))
        fun submit() {
            val name = Login.normalizeUser(user.text.toString()); val secret = Login.normalizePass(pass.text.toString())
            Login.inputProblem(name, secret)?.let { err.text = it; errRow.visibility = View.VISIBLE; return }
            // Same username/password as the last backend-confirmed login: open the dashboard now, verify in background.
            Login.quickAccount(prefs.getString("cred", null), prefs.getString("last_account", null), name, secret)?.takeIf { !unknownGroup(it) }?.let { a ->
                val confirmed = a.optString("username").trim().ifBlank { name }
                remember(confirmed, secret, a); prefs.edit().putString("cache", a.toString()).remove("acct_rejected").apply()
                account = a; showHome(); refresh(); return
            }
            go.isEnabled = false; go.text = Login.MSG_CHECKING; go.alpha = 0.85f; errRow.visibility = View.GONE
            checking.visibility = View.VISIBLE
            thread {
                val r = Login.attempt(name, secret)
                ui.post {
                    when (r) {
                        is Login.Outcome.Ok -> if (unknownGroup(r.account)) {
                            err.text = if (Servers.isWireGuard(r.account)) Login.MSG_WIREGUARD else Login.MSG_UNKNOWN_GROUP; errRow.visibility = View.VISIBLE; checking.visibility = View.GONE
                            go.isEnabled = true; go.text = "ورود"; go.alpha = 1f
                        } else {
                            // The VPN server gets the username exactly as the backend confirmed it.
                            val confirmed = r.account.optString("username").trim().ifBlank { name }
                            remember(confirmed, secret, r.account)
                            prefs.edit().putString("cache", r.account.toString()).remove("acct_rejected")
                                .putString("cred", Login.credKey(name, secret)).putString("last_account", r.account.toString()).apply()
                            account = r.account; showHome()
                        }
                        is Login.Outcome.Rejected -> {
                            err.text = r.message; errRow.visibility = View.VISIBLE; checking.visibility = View.GONE
                            go.isEnabled = true; go.text = "ورود"; go.alpha = 1f
                        }
                    }
                }
            }
        }
        go.setOnClickListener { submit() }
        pass.setOnEditorActionListener { _, a, _ -> if (a == EditorInfo.IME_ACTION_DONE) { submit(); true } else false }

        root.addView(card, lp(MATCH, WRAP).apply { marginStart = dp(18); marginEnd = dp(18); topMargin = -dp(44) })

        val buy = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER }
        buy.addView(u.text("حساب ندارید؟", 14f, false, P.muted))
        buy.addView(u.link("خرید اشتراک") { showBuy("new") })
        root.addView(buy, lp(MATCH, WRAP).apply { topMargin = dp(14) })
        root.addView(Space(this), lp(1, 0, 1f))
        root.addView(u.text(versionLabel(), 12f, false, P.faint).apply { gravity = Gravity.CENTER; setPaddingRelative(0, dp(16), 0, dp(4)) }, lp(MATCH, WRAP))
        root.addView(u.copyright(), lp(MATCH, WRAP))

        setScreen("login", scroller(root), null, topTarget = hero, darkTop = true)
        if (Config.hasBackend) thread { Api.warm() }
    }

    // ---------------------------------------------------------------- Home

    private fun refresh() {
        if (!Config.hasBackend) return
        val c = creds ?: return
        val name = c.user; val secret = c.pass
        if (name.isEmpty() || secret.isEmpty()) return
        thread {
            val r = try { Api.login(name, secret) } catch (e: ApiError) {
                // Silent background check. Offline, timeout, 5xx, 409, 429: no definite answer, the user stays on the
                // connect screen. Only a definite 401/403 is shown there, with «ورود دوباره»; the user is never thrown out.
                if (Login.definiteReject(e)) ui.post {
                    if (creds != c) return@post
                    prefs.edit().putString("acct_rejected", Login.rejection(e)).remove("cred").remove("last_account").apply()
                    if (screen == "home") renderHome()
                }
                null
            } catch (_: Exception) { null }
            if (r != null) ui.post {
                if (creds != c) return@post
                // The saved group follows the backend; an unknown group in a later reply keeps the last known one.
                Servers.accountGroup(r)?.let { g -> if (g != c.group) remember(c.user, c.pass, r) }
                prefs.edit().putString("cache", r.toString()).putString("last_account", r.toString()).remove("acct_rejected").apply()
                account = r
                if (screen == "home") renderHome()
            }
        }
    }

    private fun servers(): JSONArray = Servers.rowsFor(this, account, creds?.group)
    /** Unified build without a known group for this account: no servers, a clear message instead. */
    private fun groupUnknown() = Config.unified && Servers.groupForAccount(account, creds?.group) == null
    private fun rowById(s: JSONArray, id: Int): JSONObject? {
        for (i in 0 until s.length()) { val r = s.optJSONObject(i) ?: continue; if (r.optInt("id") == id) return r }
        return null
    }
    private fun ensureSelection(s: JSONArray) {
        if (rowById(s, selectedId) != null) return
        activeName?.let { n -> for (i in 0 until s.length()) { val r = s.optJSONObject(i) ?: continue
            if (r.optString("name") == n) { selectedId = r.optInt("id"); return } } }
        for (i in 0 until s.length()) { val r = s.optJSONObject(i) ?: continue
            if (Servers.connectable(r)) { selectedId = r.optInt("id"); return } }
        selectedId = s.optJSONObject(0)?.optInt("id") ?: -1
    }

    internal fun showHome() { renderHome() }

    /** Per-app tunnel choice. A live session keeps the previous list until the user reconnects. */
    internal fun showApps() {
        val root = AppsPage(this, u, prefs).root(
            connected = { phase == Phase.CONNECTED || phase == Phase.CONNECTING },
            onBack = { showHome() },
            onReconnect = { reconnectTunnel() },
        )
        setScreen("apps", root, { showHome() })
    }

    /** Starts the selected server again so [Vpn.start] installs the saved per-app list. */
    internal fun reconnectTunnel() {
        val row = rowById(servers(), selectedId)
        if (row == null || !Servers.connectable(row)) {
            toast("سروری برای اتصال دوباره انتخاب نشده است.")
            if (screen != "home") showHome()
            return
        }
        connect(row)
    }

    private fun tunnelAppsCard(): View {
        val sel = AppSplit.effective(this)
        val card = u.card(20f, 16).apply {
            background = u.ripple(u.fill(P.card, 20f), 0x2216324F)
            isClickable = true
            isFocusable = true
            contentDescription = AppSplit.TITLE
            setOnClickListener { showApps() }
        }
        val head = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        head.addView(u.icon(R.drawable.vn_ic_apps, P.teal, 22))
        head.addView(u.text(AppSplit.TITLE, 16f, true, P.ink).apply { setPaddingRelative(dp(10), 0, 0, 0) }, lp(0, WRAP, 1f))
        card.addView(head)
        card.addView(u.text(AppSplit.summary(sel, packageName), 14f, false, P.muted).apply { setPaddingRelative(0, dp(6), 0, 0) })
        val live = phase == Phase.CONNECTED || phase == Phase.CONNECTING
        if (live && AppSplit.needsReconnect(prefs, sel, packageName)) {
            u.gap(card, 10)
            card.addView(u.text(AppSplit.RECONNECT_HINT, 13.5f, false, P.amber))
            u.gap(card, 8)
            val again = u.secondary(AppSplit.RECONNECT_ACTION, P.amber) { reconnectTunnel() }
            again.contentDescription = AppSplit.RECONNECT_BUTTON_DESC
            card.addView(again, lp(MATCH, WRAP))
        }
        return card
    }

    private fun statusChip(): Triple<String, Int, Int> = when (phase) {
        Phase.CONNECTED -> Triple("متصل", P.teal, P.tealSoft)
        Phase.CONNECTING -> Triple("در حال اتصال", P.amber, P.amberSoft)
        Phase.STOPPING -> Triple("در حال قطع", P.muted, P.idleSoft)
        Phase.FAILED -> Triple("اتصال ناموفق", P.danger, P.dangerSoft)
        Phase.IDLE -> Triple("قطع", P.muted, P.idleSoft)
    }

    private fun detailText(): String = when (phase) {
        Phase.CONNECTED -> "ترافیک گوشی از تونل امن viranet عبور می‌کند."
        Phase.CONNECTING -> ConnectText.progress(progressState)
        Phase.STOPPING -> "در حال بستن تونل…"
        Phase.FAILED -> "برای تلاش دوباره، دکمه را بزنید."
        Phase.IDLE -> "برای اتصال، دکمه را بزنید."
    }

    internal fun renderHome() {
        val keepScroll = if (screen == "home") homeScroll?.scrollY ?: 0 else 0
        val list = servers()
        ensureSelection(list)
        val chosen = rowById(list, selectedId)

        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPaddingRelative(dp(16), dp(6), dp(16), dp(24)) }

        // Top bar: brand + about
        val bar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; minimumHeight = dp(56) }
        bar.addView(u.mark(34))
        bar.addView(u.text("viranet", 21f, true, P.navy).apply { setPaddingRelative(dp(10), 0, dp(10), 0); textDirection = View.TEXT_DIRECTION_LTR })
        bar.addView(Space(this), lp(0, 1, 1f))
        bar.addView(u.iconButton(R.drawable.vn_ic_info, P.muted, "درباره و به‌روزرسانی") { showAbout() })
        col.addView(bar, lp(MATCH, WRAP))

        // Background check got a definite "wrong password / not allowed": explain here, offer «ورود دوباره».
        prefs.getString("acct_rejected", null)?.takeIf { it.isNotBlank() }?.let { why ->
            val warn = u.card(18f, 14).apply { background = u.fill(P.dangerSoft, 18f) }
            val head = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            head.addView(u.icon(R.drawable.vn_ic_alert, P.danger, 22))
            head.addView(u.text(Login.MSG_REJECTED_TITLE, 15.5f, true, P.danger).apply { setPaddingRelative(dp(8), 0, 0, 0) }, lp(0, WRAP, 1f))
            warn.addView(head)
            warn.addView(u.text(why, 14f, false, P.ink).apply { setPaddingRelative(0, dp(6), 0, dp(10)) })
            warn.addView(u.primary(Login.RELOGIN, P.danger) { relogin() }, lp(MATCH, WRAP))
            col.addView(warn, lp(MATCH, WRAP).apply { bottomMargin = dp(10) })
        }
        u.gap(col, 6)

        // Status + big circular button
        val hero = u.card(24f, 20).apply { gravity = Gravity.CENTER_HORIZONTAL }
        val (chipText, chipFg, chipBg) = statusChip()
        val chip = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            background = u.fill(chipBg, 50f); setPaddingRelative(dp(14), dp(6), dp(14), dp(6))
            addView(View(this@MainActivity).apply { background = u.oval(chipFg) }, lp(dp(8), dp(8)))
            addView(u.text(chipText, 14f, true, chipFg).apply { setPaddingRelative(dp(8), 0, 0, 0) })
        }
        hero.addView(chip, lp(WRAP, WRAP))
        u.gap(hero, 18)

        val live = phase == Phase.CONNECTED || phase == Phase.CONNECTING
        val ringColor = when (phase) { Phase.CONNECTED -> P.tealSoft; Phase.CONNECTING -> P.amberSoft; Phase.FAILED -> P.dangerSoft; else -> P.idleSoft }
        val coreColor = when (phase) { Phase.CONNECTED -> P.teal; Phase.CONNECTING -> P.amber; Phase.STOPPING -> P.faint; else -> P.navy }
        val ready = chosen != null && Servers.connectable(chosen)
        val frame = FrameLayout(this)
        val ring = View(this).apply { background = u.oval(ringColor) }
        frame.addView(ring, FrameLayout.LayoutParams(dp(196), dp(196), Gravity.CENTER))
        val core = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER
            background = u.ripple(u.oval(coreColor), 0x33FFFFFF); elevation = u.dpf(6f)
            isClickable = true; isFocusable = true
            contentDescription = if (live) "قطع اتصال" else "اتصال"
            addView(u.icon(R.drawable.vn_ic_power, Color.WHITE, 46))
            addView(u.text(when (phase) { Phase.CONNECTED -> "قطع اتصال"; Phase.CONNECTING -> "لغو"; Phase.STOPPING -> "صبر کنید"
                else -> "اتصال" }, 17f, true, Color.WHITE).apply { gravity = Gravity.CENTER; setPaddingRelative(0, dp(4), 0, 0) })
            isEnabled = phase != Phase.STOPPING && (live || ready)
            alpha = if (isEnabled) 1f else 0.5f
            setOnClickListener { onCircle() }
        }
        frame.addView(core, FrameLayout.LayoutParams(dp(156), dp(156), Gravity.CENTER))
        hero.addView(frame, lp(dp(204), dp(204)))
        if (phase == Phase.CONNECTING) {
            pulse = ObjectAnimator.ofPropertyValuesHolder(ring,
                PropertyValuesHolder.ofFloat(View.SCALE_X, 0.92f, 1.04f), PropertyValuesHolder.ofFloat(View.SCALE_Y, 0.92f, 1.04f)).apply {
                duration = 900; repeatMode = ValueAnimator.REVERSE; repeatCount = ValueAnimator.INFINITE; start()
            }
        }
        u.gap(hero, 14)
        val chosenName = chosen?.optString("name").orEmpty()
        hero.addView(u.text(chosenName, 18f, true, P.ink).apply { gravity = Gravity.CENTER })
        detailView = u.text(detailText(), 14f, false, P.muted).apply { gravity = Gravity.CENTER; setPaddingRelative(0, dp(2), 0, 0) }
        hero.addView(detailView, lp(MATCH, WRAP))
        if (!ready && chosen != null) hero.addView(u.text(ConnectText.failure(Fail.NO_PROFILE), 13f, false, P.danger).apply { gravity = Gravity.CENTER })
        col.addView(hero, lp(MATCH, WRAP))

        // Failure explanation (screenshot-friendly)
        if (phase == Phase.FAILED && failKind != null) {
            u.gap(col, 12)
            val box = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL; background = u.outline(Color.parseColor("#F2C4C0"), 1, P.dangerSoft, 16f)
                setPaddingRelative(dp(16), dp(14), dp(16), dp(14))
            }
            val head = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            head.addView(u.icon(R.drawable.vn_ic_alert, P.danger, 22))
            head.addView(u.text(ConnectText.headline(failKind!!), 15.5f, true, P.danger).apply { setPaddingRelative(dp(8), 0, 0, 0) })
            box.addView(head)
            val why = if (failKind == Fail.WRONG_VERSION) ConnectText.wrongVersion(account.optString("group"), Config.serverGroup) else ConnectText.failure(failKind!!)
            box.addView(u.text(why, 14f, false, P.ink).apply { setPaddingRelative(0, dp(6), 0, 0) })
            failDetail?.takeIf { it.isNotBlank() }?.let {
                box.addView(u.text("جزئیات فنی", 12f, true, P.muted).apply { setPaddingRelative(0, dp(10), 0, dp(2)) })
                box.addView(TextView(this).apply {
                    text = it; textSize = 12f; typeface = Typeface.MONOSPACE; setTextColor(P.ink)
                    textDirection = View.TEXT_DIRECTION_LTR; textAlignment = View.TEXT_ALIGNMENT_VIEW_START
                    setTextIsSelectable(true)
                })
            }
            if (ConnectText.suggestsOtherServer(failKind!!)) {
                box.addView(u.secondary("انتخاب سرور دیگر") { showServerList() }.apply { contentDescription = "انتخاب سرور دیگر" },
                    lp(MATCH, WRAP).apply { topMargin = dp(12) })
            }
            col.addView(box, lp(MATCH, WRAP))
        }

        // Traffic
        u.gap(col, 12)
        val stats = u.card(20f, 16)
        val grid = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        fun tile(iconRes: Int, tint: Int, title: String): Triple<LinearLayout, TextView, TextView> {
            val v = u.text("—", 21f, true, P.ink)
            val t = u.text("—", 12.5f, false, P.muted)
            val box = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL; background = u.fill(P.paper, 14f); setPaddingRelative(dp(12), dp(12), dp(12), dp(12))
                val h = LinearLayout(this@MainActivity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                h.addView(View(this@MainActivity).apply { background = u.oval(Color.WHITE) }.let { dot ->
                    FrameLayout(this@MainActivity).apply {
                        addView(dot, FrameLayout.LayoutParams(dp(28), dp(28)))
                        addView(u.icon(iconRes, tint, 18), FrameLayout.LayoutParams(dp(18), dp(18), Gravity.CENTER))
                    }
                }, lp(dp(28), dp(28)))
                h.addView(u.text(title, 13f, true, P.muted).apply { setPaddingRelative(dp(8), 0, 0, 0) })
                addView(h)
                addView(v.apply { setPaddingRelative(0, dp(8), 0, 0) })
                addView(t)
            }
            return Triple(box, v, t)
        }
        val (dBox, dV, dT) = tile(R.drawable.vn_ic_down, P.teal, "دریافت")
        val (uBox, uV, uT) = tile(R.drawable.vn_ic_up, P.navy, "ارسال")
        grid.addView(dBox, lp(0, WRAP, 1f))
        grid.addView(Space(this), lp(dp(10), 1))
        grid.addView(uBox, lp(0, WRAP, 1f))
        stats.addView(grid, lp(MATCH, WRAP))
        downView = dV; upView = uV; downTotalView = dT; upTotalView = uT
        u.gap(stats, 12)
        val ipRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPaddingRelative(dp(4), 0, dp(4), 0) }
        ipRow.addView(u.icon(R.drawable.vn_ic_shield, P.teal, 20))
        ipRow.addView(u.text("آی‌پی تونل", 14f, false, P.muted).apply { setPaddingRelative(dp(8), 0, 0, 0) }, lp(0, WRAP, 1f))
        tunnelView = TextView(this).apply { textSize = 15f; typeface = bold; setTextColor(P.ink); textDirection = View.TEXT_DIRECTION_LTR }
        ipRow.addView(tunnelView)
        stats.addView(ipRow, lp(MATCH, WRAP))
        u.gap(stats, 8)
        // The exit place appears only after connect: flag, city and IP, without a title.
        if (phase == Phase.CONNECTED) {
            val exitText = exitLine ?: "در حال پیدا کردن شهر…"
            val srv = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPaddingRelative(dp(4), 0, dp(4), 0) }
            srv.addView(u.text(exitText, 15f, exitLine != null, P.ink).apply { textDirection = View.TEXT_DIRECTION_LTR })
            stats.addView(srv, lp(MATCH, WRAP))
            ensureExit()
        }
        col.addView(stats, lp(MATCH, WRAP))

        // One compact server menu instead of a radio row per server, so the home screen stays short.
        u.gap(col, 12)
        val sv = u.card(16f, 12)
        serversCard = sv
        serverSpinner = null
        if (groupUnknown()) {
            val wg = Servers.isWireGuard(account)
            sv.addView(u.text(if (wg) Login.MSG_WIREGUARD_TITLE else Login.MSG_UNKNOWN_GROUP_TITLE, 15f, true, P.danger))
            sv.addView(u.text(if (wg) Login.MSG_WIREGUARD else Login.MSG_UNKNOWN_GROUP, 14f, false, P.ink).apply { setPaddingRelative(0, dp(4), 0, dp(10)) })
            sv.addView(u.primary(Login.RELOGIN, P.danger) { relogin() }, lp(MATCH, WRAP))
        } else if (list.length() == 0) {
            sv.addView(u.text("سرورها", 15f, true, P.ink))
            sv.addView(u.text("سروری برای این نسخه ثبت نشده است.", 14f, false, P.danger))
        } else {
            val choices = ArrayList<ServerChoice>()
            var selected = 0
            for (i in 0 until list.length()) {
                val s = list.optJSONObject(i) ?: continue
                val name = s.optString("name"); if (name.isBlank()) continue
                if (s.optInt("id") == selectedId) selected = choices.size
                choices.add(ServerChoice(s, name))
            }
            val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            row.addView(u.text("سرورها", 14f, true, P.navy).apply { setPaddingRelative(0, 0, dp(8), 0) })
            val field = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                background = u.outline(P.fieldLine, 1, P.paper, 12f)
                minimumHeight = dp(48)
                setPaddingRelative(dp(4), 0, dp(6), 0)
            }
            val spin = Spinner(this).apply {
                layoutDirection = View.LAYOUT_DIRECTION_RTL
                contentDescription = "انتخاب سرور"
                minimumHeight = dp(48)
                background = null
                adapter = ServerMenu(this@MainActivity, font, choices)
                setSelection(selected)
                onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                    override fun onItemSelected(parent: AdapterView<*>, view: View?, pos: Int, id: Long) {
                        val choice = parent.getItemAtPosition(pos) as? ServerChoice ?: return
                        onRow(choice.row)
                    }
                    override fun onNothingSelected(parent: AdapterView<*>) {}
                }
            }
            serverSpinner = spin
            field.addView(spin, lp(0, WRAP, 1f))
            val chevron = u.icon(R.drawable.vn_ic_chevron, P.navy, 18)
            chevron.setOnClickListener { spin.performClick() }
            field.addView(chevron)
            row.addView(field, lp(0, WRAP, 1f))
            sv.addView(row, lp(MATCH, WRAP))
        }
        col.addView(sv, lp(MATCH, WRAP))

        u.gap(col, 12)
        col.addView(tunnelAppsCard(), lp(MATCH, WRAP))

        // Account
        u.gap(col, 12)
        val acc = u.card(20f, 16)
        val who = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        who.addView(u.icon(R.drawable.vn_ic_user, P.navy, 22))
        who.addView(u.text(user(), 16f, true, P.ink).apply {
            setPaddingRelative(dp(10), 0, 0, 0)
            textDirection = View.TEXT_DIRECTION_LTR
        })
        acc.addView(who)
        val status = account.optString("status", "")
        val expire = account.optString("expire_at_jalali", "")
        val daysLeft = remainingDays(account)
        if (!account.optBoolean("offline") && (status.isNotBlank() || expire.isNotBlank() || daysLeft.isNotEmpty())) {
            val head = ArrayList<String>()
            if (status.isNotBlank()) head.add("اشتراک: $status")
            account.optJSONArray("status_badges")?.let { b ->
                (0 until b.length()).map { b.optString(it).trim() }.filter { it.isNotEmpty() && it != status }.forEach { head.add(it) }
            }
            val whenLine = ArrayList<String>()
            if (expire.isNotBlank()) whenLine.add("انقضا: " + Fmt.jalaliDate(expire))
            if (daysLeft.isNotEmpty()) whenLine.add(daysLeft)
            val color = if (status == "فعال") P.teal else P.muted
            if (head.isNotEmpty()) acc.addView(u.text(head.joinToString("  ·  "), 14f, false, color).apply { setPaddingRelative(0, dp(6), 0, 0) })
            if (whenLine.isNotEmpty()) acc.addView(u.text(whenLine.joinToString("  ·  "), 14f, false, color).apply { setPaddingRelative(0, dp(2), 0, 0) })
        }
        val backendGroup = account.optString("group")
        if (!account.optBoolean("offline") && backendGroup.isNotBlank() && !Servers.backendMatches(backendGroup, Config.serverGroup))
            acc.addView(u.text(ConnectText.wrongVersion(backendGroup, Config.serverGroup), 13.5f, true, P.danger).apply { setPaddingRelative(0, dp(6), 0, 0) })
        u.gap(acc, 12)
        val actions = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        actions.addView(u.secondary("تمدید اشتراک") { showBuy("renew") }, lp(0, WRAP, 1f))
        actions.addView(Space(this), lp(dp(10), 1))
        actions.addView(logoutButton(), lp(0, WRAP, 1f))
        acc.addView(actions, lp(MATCH, WRAP))
        col.addView(acc, lp(MATCH, WRAP))
        col.addView(u.text(versionLabel(), 12f, false, P.faint).apply { gravity = Gravity.CENTER; setPaddingRelative(0, dp(12), 0, 0) }, lp(MATCH, WRAP))
        col.addView(u.link("گزارش اتصال", P.muted, 13f) { copyConnectionLog() }.apply {
            gravity = Gravity.CENTER
            minHeight = 0
            setPaddingRelative(dp(8), dp(2), dp(8), dp(4))
        }, lp(MATCH, WRAP))
        col.addView(u.copyright(), lp(MATCH, WRAP))

        val scroll = scroller(col)
        setScreen("home", scroll, null)
        homeScroll = scroll
        if (keepScroll > 0) scroll.post { scroll.scrollTo(0, keepScroll) }
        paintMetrics()
    }

    private fun paintMetrics() {
        val on = phase == Phase.CONNECTED
        val (dv, du) = if (on) Fmt.rate(downBps) else ("—" to "")
        val (uv, uu) = if (on) Fmt.rate(upBps) else ("—" to "")
        downView?.text = u.valueUnit(dv, du)
        upView?.text = u.valueUnit(uv, uu)
        downTotalView?.text = if (on && totalIn >= 0) "مجموع: " + Fmt.total(totalIn) else "مجموع: —"
        upTotalView?.text = if (on && totalOut >= 0) "مجموع: " + Fmt.total(totalOut) else "مجموع: —"
        tunnelView?.text = if (on && !tunnelIp.isNullOrBlank()) tunnelIp else "—"
    }

    /** One lookup per connection. The request leaves through the tunnel, so the answer is the exit, not the entry. */
    private fun ensureExit() {
        if (exitLine != null || exitPending) return
        exitPending = true
        val gen = exitGen
        Thread {
            val line = try { ExitPlace.lookup() } catch (_: Exception) { null }
            runOnUiThread {
                if (gen != exitGen || isDestroyed) return@runOnUiThread
                exitPending = false
                if (phase != Phase.CONNECTED) return@runOnUiThread
                exitLine = line ?: "مکان مشخص نشد"
                refreshHome()
            }
        }.start()
    }

    private fun resetTraffic() {
        sampleIn = -1L; sampleOut = -1L; sampleAt = 0L
        downBps = -1.0; upBps = -1.0; totalIn = -1L; totalOut = -1L; tunnelIp = null
        exitLine = null; exitPending = false; exitGen++
        paintMetrics()
    }

    private fun logoutButton(): View = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER
        background = u.ripple(u.outline(P.danger, 1, Color.WHITE, 14f), 0x22B3261E)
        setPaddingRelative(dp(12), dp(10), dp(12), dp(10)); minimumHeight = dp(46)
        isClickable = true; isFocusable = true; contentDescription = Login.LOGOUT
        addView(u.icon(R.drawable.vn_ic_logout, P.danger, 20))
        addView(u.text(Login.LOGOUT, 15f, true, P.danger).apply { setPaddingRelative(dp(8), 0, 0, 0) })
        setOnClickListener { confirmLogout() }
    }

    /** In-app offer on every open. «بعداً» hides it only until the next launch. */
    private fun offerUpdate(up: Updater.Info) {
        if (updateOfferDismissed || isFinishing || isDestroyed) return
        if (screen == "درباره و به‌روزرسانی") return
        val d = android.app.Dialog(this)
        d.requestWindowFeature(android.view.Window.FEATURE_NO_TITLE)
        val box = u.card(22f, 20).apply { layoutDirection = View.LAYOUT_DIRECTION_RTL }
        box.addView(u.text("به‌روزرسانی", 18f, true, P.ink))
        u.gap(box, 8)
        box.addView(u.text("نسخه جدید ورژن " + Fmt.fa(up.name) + " آماده است.", 14.5f, false, P.ink))
        u.gap(box, 18)
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val action = when {
            Updater.ready(this, up) -> "نصب"
            Updater.hasPartial(this, up) -> "ادامه دانلود"
            else -> "دانلود"
        }
        row.addView(u.primary(action) {
            updateOfferDismissed = true
            d.dismiss()
            showAbout(startUpdate = true)
        }, lp(0, WRAP, 1f))
        row.addView(Space(this), lp(dp(10), 1))
        row.addView(u.secondary("بعداً", P.navy) {
            updateOfferDismissed = true
            d.dismiss()
        }, lp(0, WRAP, 1f))
        box.addView(row, lp(MATCH, WRAP))
        d.setContentView(box)
        d.setOnCancelListener { updateOfferDismissed = true }
        d.window?.setBackgroundDrawable(android.graphics.drawable.ColorDrawable(Color.TRANSPARENT))
        d.window?.decorView?.layoutDirection = View.LAYOUT_DIRECTION_RTL
        d.show()
        d.window?.setLayout((resources.displayMetrics.widthPixels * 0.88).toInt(), ViewGroup.LayoutParams.WRAP_CONTENT)
    }

    /** «خروج» asks first: it disconnects the VPN and deletes the saved username/password from this phone. */
    internal fun confirmLogout() {
        val d = android.app.Dialog(this)
        d.requestWindowFeature(android.view.Window.FEATURE_NO_TITLE)
        val box = u.card(22f, 20).apply { layoutDirection = View.LAYOUT_DIRECTION_RTL }
        box.addView(u.text(Login.LOGOUT_TITLE, 18f, true, P.ink))
        u.gap(box, 8)
        box.addView(u.text(Login.LOGOUT_BODY, 14.5f, false, P.muted))
        u.gap(box, 18)
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        row.addView(u.primary(Login.LOGOUT, P.danger) { d.dismiss(); logout() }, lp(0, WRAP, 1f))
        row.addView(Space(this), lp(dp(10), 1))
        row.addView(u.secondary("انصراف", P.navy) { d.dismiss() }, lp(0, WRAP, 1f))
        box.addView(row, lp(MATCH, WRAP))
        d.setContentView(box)
        d.window?.setBackgroundDrawable(android.graphics.drawable.ColorDrawable(Color.TRANSPARENT))
        d.window?.decorView?.layoutDirection = View.LAYOUT_DIRECTION_RTL
        d.show()
        d.window?.setLayout((resources.displayMetrics.widthPixels * 0.88).toInt(), ViewGroup.LayoutParams.WRAP_CONTENT)
    }

    internal fun logout() {
        if (phase == Phase.CONNECTED || phase == Phase.CONNECTING) { Vpn.stop(this); lastStopAt = SystemClock.elapsedRealtime() }
        cancelTimers(); phase = Phase.IDLE; failKind = null; failDetail = null; activeName = null; resetTraffic()
        wipeSession()
        showLogin()
    }

    /** Backend said definitely «wrong password / not allowed» in the background check: say so, offer re-login. */
    private fun relogin() {
        val name = user(); val why = prefs.getString("acct_rejected", null)
        if (phase == Phase.CONNECTED || phase == Phase.CONNECTING) { Vpn.stop(this); lastStopAt = SystemClock.elapsedRealtime() }
        cancelTimers(); phase = Phase.IDLE; failKind = null; failDetail = null; activeName = null; resetTraffic()
        wipeSession()
        showLogin(why, prefillUser = name)
    }

    // ---------------------------------------------------------------- Connect

    private fun onCircle() {
        when (phase) {
            Phase.CONNECTED, Phase.CONNECTING -> disconnect()
            Phase.STOPPING -> {}
            else -> rowById(servers(), selectedId)?.let { connect(it) }
        }
    }

    private fun onRow(s: JSONObject) {
        val id = s.optInt("id")
        if (id == selectedId) return
        selectedId = id; prefs.edit().putInt("sel_id", id).apply()
        if (phase == Phase.CONNECTED || phase == Phase.CONNECTING) connect(s) else {
            if (phase == Phase.FAILED) { phase = Phase.IDLE; failKind = null; failDetail = null }
            renderHome()
        }
    }

    /** Brings the server menu into view and opens it (from the "server unreachable" card). */
    internal fun showServerList() {
        val sc = homeScroll; val card = serversCard; val spin = serverSpinner
        if (sc != null && card != null) sc.post { sc.smoothScrollTo(0, (card.top - dp(8)).coerceAtLeast(0)) }
        spin?.performClick()
    }

    private fun cancelTimers() {
        ui.removeCallbacks(watchdog); ui.removeCallbacks(fallback); ui.removeCallbacks(exitCheck); ui.removeCallbacks(stopSettle)
        ui.removeCallbacks(resync)
    }

    private fun connect(row: JSONObject) {
        val name = row.optString("name")
        val profiles = Servers.profilesOf(row)
        cancelTimers()
        activeName = name; prefs.edit().putString("active_name", name).apply()
        failKind = null; failDetail = null; progressState = null
        launched = false; sawDowngrade = false; byteBaseIn = -1L; byteBaseOut = -1L
        levelAtStart = try { VpnStatus.getLastLevel() } catch (_: Exception) { ConnectionStatus.LEVEL_NOTCONNECTED }
        resetTraffic()
        if (profiles.isEmpty()) { fail(Fail.NO_PROFILE); return }
        if (user().isBlank() || pass().isEmpty()) { fail(Fail.NO_CREDENTIALS); return }
        phase = Phase.CONNECTING
        connectStartedAt = System.currentTimeMillis()
        connectMono = SystemClock.elapsedRealtime()
        pending = profiles
        val ask = try { VpnService.prepare(this) } catch (e: Exception) { fail(Fail.SERVICE, e.javaClass.simpleName); return }
        renderHome()
        watchConnection()
        if (ask != null) {
            try { startActivityForResult(ask, REQ_VPN) } catch (e: Exception) { pending = null; fail(Fail.PERMISSION, e.javaClass.simpleName) }
        } else beginTunnel()
    }

    override fun onActivityResult(req: Int, res: Int, data: Intent?) {
        super.onActivityResult(req, res, data)
        if (req == REQ_RECEIPT) { if (res == RESULT_OK) data?.data?.let { uploadReceipt(it) }; return }
        if (req != REQ_VPN) return
        if (phase != Phase.CONNECTING) { pending = null; return }
        if (res == RESULT_OK) beginTunnel() else { pending = null; fail(Fail.PERMISSION) }
    }

    private fun beginTunnel() {
        val p = pending ?: return
        pending = null
        // Same server, several transports (s7: UDP 71 + TCP 70): one profile with every remote, OpenVPN walks them.
        // Profiles that cannot share a session are tried one after another instead.
        attempts = OvpnMerge.merge(p)?.let { listOf(it) } ?: p
        attemptAt = 0
        ui.postDelayed(watchdog, CONNECT_TIMEOUT_MS * attempts.size.coerceAtLeast(1))
        startAttempt()
    }

    private fun startAttempt() {
        if (phase != Phase.CONNECTING) return
        val wait = lastStopAt + STOP_SETTLE_MS - SystemClock.elapsedRealtime()
        if (lastStopAt > 0 && wait > 0) { ui.postDelayed({ startAttempt() }, wait); return }
        val ovpn = attempts.getOrNull(attemptAt) ?: return
        unreachableHits = 0
        remotesInAttempt = OvpnMerge.remotesOf(ovpn).size.coerceAtLeast(1)
        launched = true
        try {
            Vpn.start(this, activeName ?: "viranet", ovpn, user(), pass())
            // Vpn.start records the list this session will install. The connecting screen was drawn
            // before that, so rebuild it or the reconnect banner stays up after the new list is in.
            if (screen == "home") renderHome()
        } catch (e: Vpn.StartError) {
            if (attemptAt < attempts.size - 1) { nextAttempt(); return }
            fail(e.kind, e.message?.takeIf { it != e.kind.name }); return
        } catch (e: Exception) {
            fail(Fail.SERVICE, e.javaClass.simpleName); return
        }
        ui.removeCallbacks(fallback)
        if (attempts.size > 1) ui.postDelayed(fallback, FALLBACK_MS)
    }

    private fun nextAttempt() {
        if (phase != Phase.CONNECTING || attempts.size < 2) return
        if (attemptAt >= attempts.size - 1) return // the watchdog reports the timeout
        attemptAt++
        startAttempt() // OpenVPNService replaces the running session itself
    }

    private fun disconnect() {
        cancelTimers()
        launched = false
        phase = Phase.STOPPING
        Vpn.stop(this); lastStopAt = SystemClock.elapsedRealtime()
        activeName = null; prefs.edit().remove("active_name").apply()
        resetTraffic()
        ui.postDelayed(stopSettle, 4_000)
        refreshHome()
    }

    /** Copies the OpenVPN log (no passwords: OpenVPN masks them) so support can see PUSH_REPLY and the installed routes. */
    private fun copyConnectionLog() {
        val items = try { VpnStatus.getlogbuffer() } catch (_: Exception) { emptyArray() }
        val fmt = java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.US)
        val text = items.takeLast(400).joinToString("\n") { li ->
            fmt.format(java.util.Date(li.logtime)) + " " + (try { li.getString(this) } catch (_: Exception) { "" })
        }
        val head = "viranet " + (try { Updater.currentName(this) } catch (_: Exception) { "" }) + " · Android " + Build.VERSION.RELEASE + " · " + Build.MANUFACTURER + " " + Build.MODEL
        val cm = getSystemService(CLIPBOARD_SERVICE) as ClipboardManager
        cm.setPrimaryClip(android.content.ClipData.newPlainText("viranet-log", Login.redact(head + "\n" + text, pass())))
        toast(if (items.isEmpty()) "گزارشی ثبت نشده است؛ یک بار وصل شوید و دوباره کپی کنید." else "گزارش اتصال کپی شد؛ آن را برای پشتیبانی بفرستید.")
    }

    /** Most useful recent OpenVPN log line since this attempt started (connection problems first, then errors). */
    private fun recentLogLine(): String? {
        val items = try { VpnStatus.getlogbuffer() } catch (_: Exception) { return null }
        var anyError: String? = null
        for (i in items.indices.reversed()) {
            val it = items[i]
            if (it.logtime < connectStartedAt - 1000) break
            val text = try { it.getString(this) } catch (_: Exception) { continue }
            if (ConnectText.classify(text) != null) return ConnectText.clip(text)
            if (anyError == null && it.logLevel == VpnStatus.LogLevel.ERROR) anyError = ConnectText.clip(text)
        }
        return anyError
    }

    /** A plain server rejection after a backend-confirmed login: use the account state from the login reply. */
    private fun refineAuth(kind: Fail): Fail {
        val h = Login.hints(account)
        val g = account.optString("group")
        if (kind == Fail.AUTH && g.isNotBlank() && !Servers.backendMatches(g, Config.serverGroup)) return Fail.WRONG_VERSION
        return ConnectText.refineAuth(kind, Login.isConfirmedSession(account), h.expired, h.inactive)
    }

    internal fun fail(kind: Fail, detail: String? = null) {
        cancelTimers()
        val log = recentLogLine()
        val classified = if (kind == Fail.TIMEOUT || kind == Fail.EXITED) ConnectText.classify(log) ?: kind else kind
        val refined = refineAuth(classified)
        val running = phase == Phase.CONNECTING && kind != Fail.PERMISSION && kind != Fail.NO_PROFILE && kind != Fail.NO_CREDENTIALS
        if (running) { Vpn.stop(this); lastStopAt = SystemClock.elapsedRealtime() }
        failKind = refined
        failDetail = detail?.let { ConnectText.clip(it) } ?: log
        phase = Phase.FAILED
        activeName = null; prefs.edit().remove("active_name").apply()
        resetTraffic()
        refreshHome()
    }

    override fun updateByteCount(`in`: Long, out: Long, diffIn: Long, diffOut: Long) {
        ui.post {
            if (isDestroyed) return@post
            // Tun bytes only move once the data channel is up. A missed CONNECTED state still shows up here.
            if (phase == Phase.CONNECTING && launched) {
                if (byteBaseIn < 0) { byteBaseIn = `in`; byteBaseOut = out }
                else if (`in` > byteBaseIn || out > byteBaseOut) {
                    byteBaseIn = `in`; byteBaseOut = out
                    val msg = try { VpnStatus.getLastStateMessage() } catch (_: Exception) { null }
                    onVpnState("CONNECTED", msg, ConnectionStatus.LEVEL_CONNECTED)
                }
            }
            if (phase != Phase.CONNECTED) return@post
            val now = SystemClock.elapsedRealtime()
            if (sampleIn >= 0 && (`in` < sampleIn || out < sampleOut)) { sampleIn = -1L; sampleOut = -1L; sampleAt = 0L; downBps = -1.0; upBps = -1.0 }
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

    override fun updateState(state: String?, log: String?, res: Int, level: ConnectionStatus?, i: Intent?) {
        ui.post { onVpnState(state, log, level ?: return@post) }
    }

    internal fun onVpnState(state: String?, log: String?, level: ConnectionStatus) {
        if (isDestroyed) return
        // Management sometimes reports the word CONNECTED with a connecting level. Trust the word.
        val effective = if (state.equals("CONNECTED", true) &&
            level != ConnectionStatus.LEVEL_AUTH_FAILED && level != ConnectionStatus.LEVEL_NOTCONNECTED)
            ConnectionStatus.LEVEL_CONNECTED else level
        vpnState = effective
        if (phase == Phase.CONNECTING && effective != ConnectionStatus.LEVEL_CONNECTED &&
            effective != ConnectionStatus.LEVEL_NOTCONNECTED) sawDowngrade = true
        when (effective) {
            ConnectionStatus.LEVEL_CONNECTED -> {
                Fmt.tunnelFromState(state, log)?.let { tunnelIp = it }
                // Still waiting out the previous stop, or the user asked to disconnect: not this attempt.
                if (phase == Phase.STOPPING || (phase == Phase.CONNECTING && !launched)) return
                if (phase != Phase.CONNECTED) {
                    cancelTimers(); failKind = null; failDetail = null
                    if (activeName == null) activeName = prefs.getString("active_name", null)
                    phase = Phase.CONNECTED
                    refreshHome()
                } else paintMetrics()
            }
            // ics-openvpn reports a rejected key password as AUTH_FAILED with "Private Key" in the message, and a
            // server rejection as "Auth ['<server reason>']" (e.g. MikroTik "user X is already active").
            ConnectionStatus.LEVEL_AUTH_FAILED -> if (phase == Phase.CONNECTING || phase == Phase.CONNECTED)
                fail(if (log?.contains("Private Key", ignoreCase = true) == true) Fail.KEY else ConnectText.authReason(log),
                    log?.takeIf { it.isNotBlank() }?.let { "AUTH_FAILED: $it" })
            ConnectionStatus.LEVEL_WAITING_FOR_USER_INPUT -> if (phase == Phase.CONNECTING) fail(Fail.PERMISSION)
            ConnectionStatus.LEVEL_NOTCONNECTED -> when (phase) {
                Phase.STOPPING -> { cancelTimers(); launched = false; phase = Phase.IDLE; refreshHome() }
                Phase.CONNECTING -> if (launched) { ui.removeCallbacks(exitCheck); ui.postDelayed(exitCheck, EXIT_RECHECK_MS) }
                Phase.CONNECTED -> { cancelTimers(); launched = false; phase = Phase.IDLE; activeName = null; resetTraffic(); refreshHome() }
                else -> {}
            }
            ConnectionStatus.LEVEL_NONETWORK -> if (phase == Phase.CONNECTING || phase == Phase.CONNECTED) {
                progressState = "NONETWORK"
                if (phase == Phase.CONNECTED) {
                    phase = Phase.CONNECTING; launched = true; sawDowngrade = true
                    refreshHome(); watchConnection()
                } else detailView?.text = detailText()
            }
            else -> if (phase == Phase.CONNECTING) {
                ui.removeCallbacks(exitCheck)
                // OpenVPN restarts with "server_poll" (UDP: no answer within connect-timeout) or "connection-failed"
                // (TCP connect timed out / refused). Once every remote of this attempt failed, the server is down.
                if (state.equals("RECONNECTING", true) && ConnectText.classify(log) == Fail.UNREACHABLE) {
                    unreachableHits++
                    if (unreachableHits >= remotesInAttempt) {
                        if (attempts.size > 1 && attemptAt < attempts.size - 1) nextAttempt()
                        else fail(Fail.UNREACHABLE, recentLogLine() ?: log?.substringBefore(",,")?.let { "RECONNECTING: $it" })
                        return
                    }
                }
                progressState = state
                detailView?.text = detailText()
            }
        }
    }

    override fun setConnectedVPN(uuid: String?) {}

    // ---------------------------------------------------------------- About / purchase / order

    private fun loggedIn() = creds != null && Login.isConfirmedSession(cached())
    private fun home() { if (loggedIn()) { account = cached(); showHome() } else showLogin(prefillUser = creds?.user) }

    private val defaultUserPanelUrl = "https://nvlshop.site/shop"
    private val defaultSupportTelegram = "https://t.me/silentpingvpn"
    private var userPanelUrlValue = defaultUserPanelUrl
    private var supportUrlValue = defaultSupportTelegram

    private fun rememberClientLinks(cfg: JSONObject) {
        val url = cfg.optString("user_panel_url").trim()
        if (url.startsWith("https://", true) && url.length <= 300 && !url.any { it.isWhitespace() }) userPanelUrlValue = url
        val telegram = cfg.optString("support_telegram").trim()
        if (telegram.startsWith("https://", true) && telegram.length <= 300 && !telegram.any { it.isWhitespace() }) supportUrlValue = telegram
    }

    private fun refreshClientLinks() {
        if (!Config.hasBackend) return
        thread {
            val cfg = try { Api.config() as? JSONObject } catch (_: Exception) { null } ?: return@thread
            ui.post { rememberClientLinks(cfg) }
        }
    }

    private fun userPanelUrl(): String = userPanelUrlValue.ifBlank { defaultUserPanelUrl }

    /** Same line as Windows: the number the panel sent, in Persian digits. Hidden when the field is absent. */
    private fun remainingDays(account: JSONObject): String {
        if (!account.has("remaining_days") || account.isNull("remaining_days")) return ""
        val raw = account.opt("remaining_days")
        val text = when (raw) {
            is Number -> {
                val n = raw.toDouble()
                if (n.isNaN()) return ""
                if (n % 1.0 == 0.0) n.toLong().toString() else raw.toString()
            }
            else -> raw?.toString()?.trim().orEmpty()
        }
        if (text.isEmpty() || text == "null") return ""
        return Fmt.fa(text) + " روز مانده"
    }

    private fun supportUrl(): String = supportUrlValue.ifBlank { defaultSupportTelegram }

    private fun openExternal(url: String) {
        try { startActivity(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url))) } catch (_: Exception) { toast("برنامه‌ای برای باز کردن این لینک پیدا نشد.") }
    }

    internal fun showAbout(startUpdate: Boolean = false) = subPage("درباره و به‌روزرسانی", { home() }) { c ->
        Updater.discardInstalled(this)
        val head = u.card(20f, 20).apply { gravity = Gravity.CENTER_HORIZONTAL }
        head.addView(u.mark(64))
        u.gap(head, 10)
        head.addView(u.text("viranet", 22f, true, P.navy).apply { gravity = Gravity.CENTER }, lp(MATCH, WRAP))
        head.addView(u.text(versionLabel() + " · کد " + Fmt.fa(try { Updater.currentCode(this) } catch (_: Exception) { 0 }), 14f, false, P.muted).apply { gravity = Gravity.CENTER }, lp(MATCH, WRAP))
        c.addView(head, lp(MATCH, WRAP))
        u.gap(c, 12)
        val box = u.card(20f, 18)
        val st = u.text(if (Config.hasBackend) "برای دیدن نسخهٔ جدید، بررسی را بزنید." else
            "بررسی خودکار نسخهٔ جدید در این نسخه فعال نیست. نسخه‌های تازه را از پشتیبانی viranet دریافت کنید.", 14.5f)
        box.addView(st)
        c.addView(box, lp(MATCH, WRAP))
        val notesCard = u.card(20f, 18)
        notesCard.visibility = View.GONE
        notesCard.addView(u.text("توضیحات", 15f, true, P.navy))
        u.gap(notesCard, 6)
        val notesBody = u.text("", 14.5f, false, P.ink)
        notesCard.addView(notesBody)
        val notesLp = lp(MATCH, WRAP)
        notesLp.topMargin = dp(12)
        c.addView(notesCard, notesLp)
        fun showNotes(text: String) {
            val clean = text.trim()
            if (clean.isEmpty() || !notesCard.isAttachedToWindow) {
                if (notesCard.isAttachedToWindow) notesCard.visibility = View.GONE
                return
            }
            notesBody.text = clean
            notesCard.visibility = View.VISIBLE
        }
        if (Config.hasBackend) thread {
            val text = try { Updater.releaseNotes() } catch (_: Exception) { "" }
            ui.post { showNotes(text) }
        }
        u.gap(c, 12)
        val actions = u.card(20f, 18)
        actions.addView(u.primary("پشتیبانی") { openExternal(supportUrl()) }, lp(MATCH, WRAP))
        u.gap(actions, 10)
        actions.addView(u.secondary("صفحه کاربری") { openExternal(userPanelUrl()) }, lp(MATCH, WRAP))
        c.addView(actions, lp(MATCH, WRAP))
        refreshClientLinks()
        if (!Config.hasBackend) return@subPage
        val bar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            visibility = View.GONE
            max = 1000
            isIndeterminate = false
            progressTintList = ColorStateList.valueOf(P.teal)
            progressBackgroundTintList = ColorStateList.valueOf(P.line)
        }
        u.gap(box, 12); box.addView(bar, lp(MATCH, dp(8)))
        u.gap(head, 12)
        val b = u.primary("بررسی به‌روزرسانی") {}
        head.addView(b, lp(MATCH, WRAP))
        var busy = false
        fun showProgress(done: Long, total: Long) {
            bar.visibility = View.VISIBLE
            if (total > 0) {
                val pct = ((done * 1000L) / total).toInt().coerceIn(0, 1000)
                bar.isIndeterminate = false
                bar.progress = pct
                st.text = "در حال دریافت… " + Fmt.fa(pct / 10) + "٪"
            } else {
                bar.isIndeterminate = true
                st.text = "در حال دریافت… " + Fmt.total(done)
            }
            st.setTextColor(P.ink)
        }
        // The file is on disk. The button is «نصب»; a tap opens the installer.
        fun paintReady(name: String) {
            bar.progress = 1000
            bar.visibility = View.GONE
            st.text = "نسخه جدید ورژن " + Fmt.fa(name) + " آماده است."
            st.setTextColor(P.ink)
            b.isEnabled = true
            b.text = "نصب"
        }
        fun installNow(up: Updater.Info) {
            val r = try { Updater.install(this, up); null } catch (e: Exception) { e.message ?: "خطا" }
            if (st.isAttachedToWindow && r != null) {
                st.text = r; st.setTextColor(P.danger)
                b.isEnabled = true; b.text = "نصب"
            }
        }
        fun runDownload(up: Updater.Info) {
            if (busy) return
            busy = true
            b.isEnabled = false
            b.text = "در حال دریافت…"
            showProgress(Updater.partialBytes(this, up), -1)
            thread {
                val r = try {
                    Updater.download(this, up) { done, total -> runOnUiThread { if (st.isAttachedToWindow) showProgress(done, total) } }
                    null
                } catch (e: Exception) { e.message ?: "خطا" }
                runOnUiThread {
                    busy = false
                    if (!st.isAttachedToWindow) return@runOnUiThread
                    if (r != null && !Updater.ready(this, up)) {
                        // A cut download stays on disk; the next tap continues from the same byte.
                        val partial = Updater.hasPartial(this, up)
                        b.isEnabled = true
                        b.text = if (partial) "ادامه دانلود" else "دانلود"
                        bar.visibility = View.GONE
                        st.setTextColor(P.danger)
                        st.text = if (partial) "دریافت قطع شد. ادامه از همان نقطه انجام می‌شود." else r
                    } else {
                        paintReady(up.name)
                        installNow(up)
                    }
                }
            }
        }
        fun runCheck(download: Boolean) {
            if (busy) return
            b.isEnabled = false
            b.text = "در حال بررسی…"
            st.setTextColor(P.ink)
            st.text = "در حال بررسی نسخهٔ جدید…"
            thread {
                var err: String? = null
                val up = try { Updater.check(this, force = true) } catch (e: Exception) { err = e.message ?: "بررسی نسخه ناموفق بود."; null }
                runOnUiThread {
                    if (!st.isAttachedToWindow) return@runOnUiThread
                    if (err != null) {
                        st.text = err; st.setTextColor(P.danger)
                        b.isEnabled = true; b.text = "بررسی به‌روزرسانی"
                        return@runOnUiThread
                    }
                    if (up == null) {
                        st.text = "شما آخرین نسخه را دارید."; st.setTextColor(P.ink)
                        b.isEnabled = true; b.text = "بررسی به‌روزرسانی"
                        return@runOnUiThread
                    }
                    showNotes(up.notes)
                    b.setOnClickListener { if (Updater.ready(this, up)) installNow(up) else runDownload(up) }
                    when {
                        Updater.ready(this, up) && download -> installNow(up)
                        Updater.ready(this, up) -> paintReady(up.name)
                        download -> runDownload(up)
                        else -> {
                            val partial = Updater.hasPartial(this, up)
                            b.isEnabled = true
                            b.text = if (partial) "ادامه دانلود" else "دانلود"
                            st.setTextColor(P.ink)
                            st.text = if (partial) "دریافت قطع شد. ادامه از همان نقطه انجام می‌شود."
                                else "نسخه جدید ورژن " + Fmt.fa(up.name) + " آماده است."
                        }
                    }
                }
            }
        }
        b.setOnClickListener { runCheck(false) }
        if (startUpdate) runCheck(true)
    }

    private fun simpleField(label: String, num: Boolean): Pair<LinearLayout, EditText> {
        val edit = EditText(this).apply {
            typeface = font; textSize = 16f; setTextColor(P.ink); minHeight = dp(52)
            background = u.outline(P.fieldLine, 1, Color.WHITE, 14f); setPaddingRelative(dp(14), dp(10), dp(14), dp(10))
            inputType = if (num) InputType.TYPE_CLASS_NUMBER else InputType.TYPE_CLASS_TEXT
            textDirection = View.TEXT_DIRECTION_LTR; textAlignment = View.TEXT_ALIGNMENT_VIEW_START
            contentDescription = label
        }
        val wrap = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(u.text(label, 13.5f, true, P.navy).apply { setPaddingRelative(dp(2), dp(8), dp(2), dp(6)) })
            addView(edit, lp(MATCH, WRAP))
        }
        return wrap to edit
    }

    private fun errorCard(c: LinearLayout, message: String, retry: (() -> Unit)?) {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; background = u.outline(Color.parseColor("#F2C4C0"), 1, P.dangerSoft, 16f)
            setPaddingRelative(dp(16), dp(14), dp(16), dp(14))
        }
        val head = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        head.addView(u.icon(R.drawable.vn_ic_alert, P.danger, 22))
        head.addView(u.text(message, 14.5f, false, P.ink).apply { setPaddingRelative(dp(10), 0, 0, 0) }, lp(0, WRAP, 1f))
        box.addView(head)
        if (retry != null) { u.gap(box, 12); box.addView(u.secondary("تلاش دوباره") { retry() }, lp(MATCH, WRAP)) }
        c.addView(box, lp(MATCH, WRAP))
    }

    internal fun showBuy(kind: String) {
        val back = { home() }
        subPage(if (kind == "new") "خرید اشتراک" else "تمدید اشتراک", back) { c ->
            val wait = u.text("در حال دریافت اطلاعات…", 14.5f, false, P.muted); c.addView(wait)
            thread {
                val r: Any = try { Api.config() } catch (e: ApiError) { e } catch (e: Exception) { ApiError(ApiError.MSG_UNREACHABLE) }
                ui.post {
                    c.removeView(wait)
                    if (r is ApiError) {
                        errorCard(c, r.message ?: ApiError.MSG_UNREACHABLE, if (r.notConfigured) null else ({ showBuy(kind) }))
                        u.gap(c, 12); c.addView(u.link("بازگشت", P.navy) { back() }, lp(MATCH, WRAP))
                        return@post
                    }
                    buyForm(c, kind, r as JSONObject)
                    rememberClientLinks(r)
                }
            }
        }
    }

    private fun buyForm(c: LinearLayout, kind: String, cfg: JSONObject) {
        val plans = cfg.optJSONArray("plans") ?: JSONArray()
        val methods = cfg.optJSONObject("methods")
        val cardOn = methods == null || methods.optBoolean("card", true)
        val baleOn = methods != null && methods.optBoolean("bale")
        val bankOn = methods != null && methods.optBoolean("bank")
        val prices = HashMap<Int, Long>()
        val group = RadioGroup(this)
        val shown = Shop.visible(plans, kind, account)
        for (p in shown) {
            val price = if (kind == "renew" && p.has("renew_toman")) p.optLong("renew_toman") else p.optLong("price_toman")
            prices[p.getInt("id")] = price
            group.addView(RadioButton(this).apply {
                id = p.getInt("id"); typeface = font; textSize = 16f; minimumHeight = dp(48)
                text = p.getString("title") + " — " + Fmt.money(price) + " تومان"
            })
        }
        if (group.childCount == 1) group.check((group.getChildAt(0) as RadioButton).id)
        val plansCard = u.card(20f, 16)
        plansCard.addView(u.text(if (kind == "renew") "پلن این حساب" else "انتخاب پلن", 15f, true, P.navy))
        if (group.childCount == 0) plansCard.addView(u.text(
            if (kind == "renew") "پلنی برای تمدید این حساب پیدا نشد." else "فعلاً پلنی برای این بخش تعریف نشده است.",
            14f, false, P.muted))
        plansCard.addView(group)
        c.addView(plansCard, lp(MATCH, WRAP)); u.gap(c, 12)
        val methodGroup = RadioGroup(this)
        if (cardOn) methodGroup.addView(RadioButton(this).apply { id = 9101; text = "کارت به کارت"; typeface = font; textSize = 15f })
        if (baleOn) methodGroup.addView(RadioButton(this).apply { id = 9102; text = "پرداخت بله"; typeface = font; textSize = 15f })
        if (bankOn) methodGroup.addView(RadioButton(this).apply { id = 9103; text = "درگاه بانک"; typeface = font; textSize = 15f })
        if (methodGroup.childCount > 0) methodGroup.check((methodGroup.getChildAt(0) as RadioButton).id)
        fun selectedMethod() = when (methodGroup.checkedRadioButtonId) {
            9102 -> "bale"
            9103 -> "bank"
            else -> "card"
        }
        if (methodGroup.childCount > 1) {
            val methodsCard = u.card(20f, 16)
            methodsCard.addView(u.text("روش پرداخت", 15f, true, P.navy))
            methodsCard.addView(methodGroup)
            c.addView(methodsCard, lp(MATCH, WRAP)); u.gap(c, 12)
        }
        val err = u.text("", 14f, false, P.danger).apply { visibility = View.GONE; setPaddingRelative(0, dp(8), 0, 0) }
        val send = u.primary("صدور فاکتور") {}
        send.setOnClickListener {
            if (group.checkedRadioButtonId == -1) { err.text = "یک پلن انتخاب کنید."; err.visibility = View.VISIBLE; return@setOnClickListener }
            val method = selectedMethod()
            val amount = prices[group.checkedRadioButtonId] ?: 0L
            err.visibility = View.GONE; send.isEnabled = false; send.text = "در حال صدور…"
            thread {
                val r: Any = try {
                    Api.order(kind, group.checkedRadioButtonId, "", "", user(), pass(), method, amount)
                } catch (e: Exception) { e.message ?: ApiError.MSG_UNREACHABLE }
                ui.post {
                    if (r is JSONObject) {
                        prefs.edit().putInt("order_id", r.getInt("id")).putString("order_token", r.getString("token")).apply()
                        showOrder()
                    } else { err.text = r.toString(); err.visibility = View.VISIBLE; send.isEnabled = true; send.text = "صدور فاکتور" }
                }
            }
        }
        val form = u.card(20f, 16)
        form.addView(err); u.gap(form, 8); form.addView(send, lp(MATCH, WRAP))
        c.addView(form, lp(MATCH, WRAP))
        if (cfg.optString("support_text").isNotBlank()) { u.gap(c, 12); c.addView(u.text(cfg.optString("support_text"), 14f, false, P.muted)) }
        if (prefs.contains("order_id")) { u.gap(c, 12); addOpenOrder(c) }
    }

    /** An unpaid order gets its own card; one still being checked keeps the tracking link. */
    private fun addOpenOrder(c: LinearLayout) {
        val host = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        c.addView(host, lp(MATCH, WRAP))
        val id = prefs.getInt("order_id", 0)
        val tok = prefs.getString("order_token", "") ?: ""
        thread {
            val o = try { Api.orderStatus(id, tok) } catch (e: Exception) { null }
            ui.post {
                val status = o?.optString("status")
                if (status == "pending" && o?.optBoolean("receipt") == false) {
                    val card = u.card(20f, 16)
                    card.addView(u.text("شما یک سفارش پرداخت نشده دارید", 15f, true, P.amber).apply { gravity = Gravity.CENTER }, lp(MATCH, WRAP))
                    u.gap(card, 10)
                    card.addView(u.primary("تکمیل سفارش") { showOrder() }, lp(MATCH, WRAP))
                    host.addView(card, lp(MATCH, WRAP))
                } else if (status !in listOf("done", "rejected", "expired", "cancelled")) {
                    host.addView(u.link("پیگیری آخرین سفارش", P.navy) { showOrder() }, lp(MATCH, WRAP))
                }
            }
        }
    }

    private fun confirmCancel() {
        android.app.AlertDialog.Builder(this)
            .setMessage("این سفارش لغو شود؟ اگر مبلغ را واریز کرده‌اید لغو نکنید.")
            .setNegativeButton("خیر", null)
            .setPositiveButton("لغو سفارش") { _, _ ->
                val id = prefs.getInt("order_id", 0)
                val tok = prefs.getString("order_token", "") ?: ""
                thread {
                    val error = try { Api.cancelOrder(id, tok); null } catch (e: Exception) { e.message ?: ApiError.MSG_UNREACHABLE }
                    ui.post {
                        Toast.makeText(this, error ?: "سفارش لغو شد.", Toast.LENGTH_LONG).show()
                        if (error == null) { prefs.edit().remove("order_id").apply(); home() }
                    }
                }
            }.show()
    }

    private fun billStep(status: String) = when (status) {
        "done" -> 3
        "processing", "review", "paid" -> 2
        "pending" -> 1
        else -> 0
    }

    private fun billStatus(o: JSONObject): String {
        val status = o.optString("status")
        val receipt = o.optBoolean("receipt")
        return when {
            status == "done" -> "تکمیل شد"
            (status == "review" || status == "processing") && receipt -> "در حال تکمیل"
            status == "review" || status == "processing" || status == "paid" -> "در حال تأیید"
            status == "pending" -> "در انتظار واریز"
            else -> o.optString("status_fa")
        }
    }

    private fun billLead(o: JSONObject): String {
        val status = o.optString("status")
        val receipt = o.optBoolean("receipt")
        return when {
            status == "done" -> "سفارش شما کامل شد."
            status == "cancelled" -> "سفارش لغو شد. اگر مبلغی واریز کرده‌اید با پشتیبانی تماس بگیرید."
            (status == "review" || status == "processing") && receipt -> "رسید ارسال شد. سفارش در حال تکمیل است."
            status == "review" || status == "processing" || status == "paid" -> "واریز ثبت شد. سفارش در حال تکمیل است."
            status == "pending" && receipt -> "رسید ارسال شد. سفارش تا دیده شدن واریز منتظر می‌ماند."
            status == "pending" && o.has("pay_left") && o.optLong("pay_left") == 0L -> "مهلت واریز تمام شد."
            status == "pending" -> "مبلغ دقیق فاکتور را به یکی از شماره‌های واریز زیر منتقل کنید."
            else -> ""
        }
    }

    private fun billRial(o: JSONObject): Long {
        val rial = o.optLong("rial")
        if (rial > 0) return rial
        val amount = o.optLong("amount")
        return if (amount > 0) amount * 10 else 0L
    }

    private fun groupCard(raw: String): String {
        val digits = raw.filter { it.isDigit() }.ifEmpty { raw.trim() }
        return digits.chunked(4).joinToString(" ")
    }

    /** Same four steps as the user panel: صدور، واریز، بررسی، تکمیل. */
    private fun billSteps(step: Int): LinearLayout {
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        listOf("صدور", "واریز", "بررسی", "تکمیل").forEachIndexed { index, label ->
            val col = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER_HORIZONTAL
            }
            val on = index <= step
            col.addView(View(this).apply { background = u.fill(if (on) P.teal else P.idleSoft, 99f) },
                LinearLayout.LayoutParams(MATCH, dp(5)).apply { marginStart = dp(3); marginEnd = dp(3) })
            col.addView(u.text(label, 12f, index == step, if (on) P.teal else P.muted).apply {
                gravity = Gravity.CENTER
                setPaddingRelative(0, dp(6), 0, 0)
            })
            row.addView(col, lp(0, WRAP, 1f))
        }
        return row
    }

    private fun copyText(label: String, value: String, done: String) {
        (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText(label, value))
        toast(done)
    }

    /**
     * The invoice may already know the new expiry before the login memory does.
     * Paint that date now and drop the old «روز مانده» so ۷۷ روز next to a new date cannot linger.
     */
    private fun daysFromJalali(raw: String): Int? {
        val ascii = raw.trim()
            .map { ch -> "۰۱۲۳۴۵۶۷۸۹".indexOf(ch).let { if (it >= 0) '0' + it else ch } }
            .joinToString("")
            .map { ch -> "٠١٢٣٤٥٦٧٨٩".indexOf(ch).let { if (it >= 0) '0' + it else ch } }
            .joinToString("")
        val m = Regex("(\\d{4})\\D+(\\d{1,2})\\D+(\\d{1,2})").find(ascii) ?: return null
        val y = m.groupValues[1].toInt(); val mo = m.groupValues[2].toInt(); val d = m.groupValues[3].toInt()
        val cal = java.util.Calendar.getInstance(java.util.TimeZone.getTimeZone("Asia/Tehran"))
        if (y in 1300..1499) {
            var jy = y - 979; val jm = mo - 1; val jd = d - 1
            var jdn = 365 * jy + jy / 33 * 8 + ((jy % 33) + 3) / 4
            for (i in 0 until jm) jdn += if (i < 6) 31 else 30
            jdn += jd
            var g = jdn + 79
            var gy = 1600 + 400 * (g / 146097); g %= 146097
            var leap = true
            if (g >= 36525) { g--; gy += 100 * (g / 36524); g %= 36524; if (g >= 365) g++ else leap = false }
            gy += 4 * (g / 1461); g %= 1461
            if (g >= 366) { leap = false; g--; gy += g / 365; g %= 365 }
            var gd = g + 1
            val md = intArrayOf(0, 31, if (leap) 29 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
            var gm = 1
            while (gm <= 12 && gd > md[gm]) { gd -= md[gm]; gm++ }
            cal.set(gy, gm - 1, gd, 0, 0, 0)
        } else cal.set(y, mo - 1, d, 0, 0, 0)
        cal.set(java.util.Calendar.MILLISECOND, 0)
        val end = cal.timeInMillis
        val now = java.util.Calendar.getInstance(java.util.TimeZone.getTimeZone("Asia/Tehran"))
        now.set(java.util.Calendar.HOUR_OF_DAY, 0); now.set(java.util.Calendar.MINUTE, 0)
        now.set(java.util.Calendar.SECOND, 0); now.set(java.util.Calendar.MILLISECOND, 0)
        return ((end - now.timeInMillis) / 86400000L).toInt()
    }

    private fun paintExpire(acc: JSONObject, exp: String) {
        acc.put("expire_at_jalali", exp)
        val days = daysFromJalali(exp)
        if (days == null) acc.remove("remaining_days") else acc.put("remaining_days", days)
    }

    private fun patchRenewed(o: JSONObject) {
        val exp = o.optString("expire_at_jalali").trim()
        if (exp.isEmpty() || !prefs.contains("cache")) return
        val acc = cached()
        paintExpire(acc, exp)
        val raw = acc.toString()
        prefs.edit().putString("cache", raw).putString("last_account", raw).apply()
        account = acc
    }

    /** «ورود به حساب» waits for a fresh login, then opens home. The server drops its six-hour memory when the order is done. */
    private fun enterAfterOrder(o: JSONObject) {
        val pass = if (o.isNull("password")) "" else o.optString("password")
        val name = o.optString("username")
        if (pass.isNotBlank() && name.isNotBlank()) remember(name, pass, null)
        patchRenewed(o)
        val c = creds
        if (c == null || c.user.isEmpty() || c.pass.isEmpty()) { home(); return }
        thread {
            val r = try { Api.login(c.user, c.pass) } catch (_: Exception) { null }
            ui.post {
                if (creds != c) return@post
                if (r != null) {
                    val exp = o.optString("expire_at_jalali").trim()
                    if (exp.isNotEmpty() && r.optString("expire_at_jalali").trim() != exp) {
                        paintExpire(r, exp)
                    }
                    Servers.accountGroup(r)?.let { g -> if (g != c.group) remember(c.user, c.pass, r) }
                    val raw = r.toString()
                    prefs.edit().putString("cache", raw).putString("last_account", raw).remove("acct_rejected").apply()
                    account = r
                }
                home()
            }
        }
    }

    private val REQ_RECEIPT = 7301
    private var receiptNote = ""

    private fun uploadReceipt(uri: android.net.Uri) {
        val id = prefs.getInt("order_id", 0)
        val tok = prefs.getString("order_token", "") ?: ""
        receiptNote = "در حال ارسال رسید…"
        thread {
            val note = try {
                val bytes = contentResolver.openInputStream(uri)!!.use { input ->
                    val out = java.io.ByteArrayOutputStream()
                    val buf = ByteArray(65536)
                    while (out.size() <= 4_000_000) { val n = input.read(buf); if (n < 0) break; out.write(buf, 0, n) }
                    out.toByteArray()
                }
                Api.sendReceipt(id, tok, bytes)
                "رسید ارسال شد و به مدیر اطلاع داده می‌شود."
            } catch (e: Exception) { e.message ?: "ارسال رسید ناموفق بود." }
            ui.post { receiptNote = note; Toast.makeText(this, note, Toast.LENGTH_LONG).show() }
        }
    }

    private fun addPayTimer(box: LinearLayout, o: JSONObject) {
        if (!o.has("pay_left")) return
        val start = android.os.SystemClock.elapsedRealtime()
        val payEnd = start + o.optLong("pay_left") * 1000
        val cancelEnd = payEnd + o.optLong("grace_left") * 1000
        val label = u.text("", 14f, true, P.ink).apply { gravity = Gravity.CENTER; setPaddingRelative(0, dp(12), 0, 0) }
        val clock = u.text("", 30f, true, P.teal).apply { gravity = Gravity.CENTER; textDirection = View.TEXT_DIRECTION_LTR }
        box.addView(label, lp(MATCH, WRAP))
        box.addView(clock, lp(MATCH, WRAP))
        fun tick() {
            val now = android.os.SystemClock.elapsedRealtime()
            val grace = now >= payEnd
            val left = (((if (grace) cancelEnd else payEnd) - now + 999) / 1000).coerceAtLeast(0)
            label.text = if (!grace) "زمان باقیمانده برای واریز و تکمیل سفارش"
                else "اگر واریز انجام داده‌اید، رسید را بفرستید تا به مدیر اطلاع داده شود"
            clock.text = Fmt.fa(String.format(java.util.Locale.US, "%02d:%02d", left / 60, left % 60))
            if (grace) clock.setTextColor(P.amber)
        }
        tick()
        ui.postDelayed(object : Runnable {
            override fun run() { if (clock.isAttachedToWindow) { tick(); ui.postDelayed(this, 1000) } }
        }, 1000)
    }

    private fun paintBill(host: LinearLayout, o: JSONObject) {
        val status = o.optString("status")
        val box = u.card(20f, 18)
        box.addView(billSteps(billStep(status)))
        val lead = billLead(o)
        if (lead.isNotEmpty()) {
            box.addView(u.text(lead, 15f, true, if (status == "done") P.teal else P.ink).apply {
                setPaddingRelative(0, dp(12), 0, 0)
            })
        }
        val head = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPaddingRelative(0, dp(12), 0, 0)
        }
        val title = (if (o.optString("kind") == "renew") "تمدید " else "خرید ") + o.optString("plan")
        head.addView(u.text(title, 16f, true, P.ink), lp(0, WRAP, 1f))
        val pillColor = when (status) {
            "done" -> P.teal
            "processing", "review", "paid" -> P.amber
            else -> P.muted
        }
        val pillBg = when (status) {
            "done" -> P.tealSoft
            "processing", "review", "paid" -> P.amberSoft
            else -> P.idleSoft
        }
        head.addView(u.text(billStatus(o), 12f, true, pillColor).apply {
            background = u.fill(pillBg, 99f)
            setPaddingRelative(dp(10), dp(4), dp(10), dp(4))
        })
        box.addView(head)
        val discount = o.optLong("discount_toman")
        if (discount > 0) {
            val base = o.optLong("base_amount").let { if (it > 0) it else o.optLong("amount") + discount }
            val code = o.optString("coupon_code")
            val extra = if (code.isNotBlank()) " ($code)" else ""
            box.addView(u.text(
                "مبلغ پایه: " + Fmt.money(base) + " تومان · تخفیف: " + Fmt.money(discount) + " تومان" + extra,
                13f, false, P.muted
            ).apply { setPaddingRelative(0, dp(8), 0, 0) })
        }
        val rial = billRial(o)
        if (rial > 0) {
            u.gap(box, 12)
            val sum = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                background = u.fill(P.idleSoft, 16f)
                setPaddingRelative(dp(14), dp(12), dp(14), dp(12))
            }
            val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            row.addView(u.text("مبلغ قابل واریز", 13f, false, P.muted), lp(0, WRAP, 1f))
            row.addView(u.text("کپی مبلغ", 13f, true, P.teal).apply {
                setPaddingRelative(dp(8), dp(4), dp(8), dp(4))
                isClickable = true
                setOnClickListener { copyText("amount", rial.toString(), "مبلغ کپی شد.") }
            })
            sum.addView(row)
            sum.addView(u.text(Fmt.money(rial) + " ریال", 22f, true, P.teal).apply { setPaddingRelative(0, dp(4), 0, 0) })
            box.addView(sum)
            val baseRial = o.optLong("amount") * 10
            val unique = o.optBoolean("unique_amount") || (baseRial > 0 && rial != baseRial)
            if (unique && status == "pending") {
                box.addView(u.text("لطفاً مبلغ را دقیق واریز نمایید", 13.5f, true, P.amber).apply {
                    setPaddingRelative(0, dp(8), 0, 0)
                })
            }
        }
        val showCard = (status == "pending" || status == "processing" || status == "review") && !(o.has("pay_left") && o.optLong("pay_left") == 0L)
        val number = o.optString("card")
        if (showCard && number.isNotBlank()) {
            u.gap(box, 12)
            val pay = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                background = GradientDrawable(
                    GradientDrawable.Orientation.TL_BR,
                    intArrayOf(0xFF0F3A5E.toInt(), 0xFF1A82AC.toInt())
                ).apply { cornerRadius = u.dpf(18f) }
                setPaddingRelative(dp(16), dp(14), dp(16), dp(14))
            }
            pay.addView(u.text("کارت ویراکارت", 13f, false, Color.WHITE).apply { alpha = 0.85f })
            pay.addView(u.text(Fmt.fa(groupCard(number)), 20f, true, Color.WHITE).apply {
                textDirection = View.TEXT_DIRECTION_LTR
                setPaddingRelative(0, dp(6), 0, dp(8))
            })
            val digits = number.filter { it.isDigit() }.ifEmpty { number.trim() }
            val who = listOf(o.optString("bank"), o.optString("holder")).filter { it.isNotBlank() }.joinToString(" — ")
            if (who.isNotEmpty()) pay.addView(u.text(who, 14f, true, Color.WHITE).apply { setPaddingRelative(0, 0, 0, dp(10)) })
            pay.addView(u.text("کپی شماره کارت", 14f, true, Color.WHITE).apply {
                gravity = Gravity.CENTER
                minHeight = dp(40)
                background = u.fill(0x29FFFFFF, 12f)
                setOnClickListener { copyText("card", digits, "شماره کارت کپی شد.") }
            })
            listOf("شماره حساب" to o.optString("account_number", ""),
                "شماره شبا" to o.optString("iban", "")).forEach { (label, raw) ->
                if (raw.isNotBlank() && raw != "null") {
                    u.gap(pay, 12)
                    pay.addView(u.text(label, 13f, false, Color.WHITE).apply { alpha = 0.85f })
                    pay.addView(u.text(raw, 16f, true, Color.WHITE).apply {
                        textDirection = View.TEXT_DIRECTION_LTR
                        setPaddingRelative(0, dp(6), 0, dp(8))
                    }, lp(MATCH, WRAP))
                    pay.addView(u.text("کپی $label", 14f, true, Color.WHITE).apply {
                        gravity = Gravity.CENTER
                        minHeight = dp(40)
                        background = u.fill(0x29FFFFFF, 12f)
                        setOnClickListener { copyText(label, raw, "$label کپی شد.") }
                    })
                }
            }
            box.addView(pay)
        } else if (status == "pending" && !(o.has("pay_left") && o.optLong("pay_left") == 0L)) {
            box.addView(u.text("شماره کارت این فاکتور دیگر فعال نیست. برای واریز با پشتیبانی تماس بگیرید.", 14f, false, P.muted).apply {
                setPaddingRelative(0, dp(10), 0, 0)
            })
        }
        addPayTimer(box, o)
        if (status == "pending" && !o.optBoolean("receipt")) {
            u.gap(box, 12)
            box.addView(u.primary("ارسال عکس رسید") {
                val pick = Intent(Intent.ACTION_GET_CONTENT).setType("image/*").addCategory(Intent.CATEGORY_OPENABLE)
                try { startActivityForResult(pick, REQ_RECEIPT) } catch (e: Exception) { Toast.makeText(this, "برنامه‌ای برای انتخاب عکس پیدا نشد.", Toast.LENGTH_LONG).show() }
            }, lp(MATCH, WRAP))
            if (receiptNote.isNotEmpty()) box.addView(u.text(receiptNote, 13f, false, P.muted))
            u.gap(box, 8)
            box.addView(u.secondary("لغو سفارش", P.danger) { confirmCancel() }, lp(MATCH, WRAP))
        }
        if (status == "done") {
            patchRenewed(o)
            val rows = listOf(
                "نام کاربری" to o.optString("username"),
                "رمز عبور" to if (o.isNull("password")) "" else o.optString("password"),
                "انقضا" to o.optString("expire_at_jalali").trim().let { if (it.isEmpty()) "" else Fmt.jalaliDate(it) }
            ).filter { it.second.isNotBlank() }
            if (rows.isNotEmpty()) u.gap(box, 12)
            rows.forEach { (label, value) ->
                val line = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                line.addView(u.text(label, 13f, false, P.muted))
                line.addView(u.text(value, 15f, true, P.ink).apply {
                    setPaddingRelative(dp(8), dp(2), 0, dp(2))
                    if (label != "انقضا") textDirection = View.TEXT_DIRECTION_LTR
                }, lp(0, WRAP, 1f))
                box.addView(line)
            }
            u.gap(box, 12)
            box.addView(u.primary("ورود به حساب") { enterAfterOrder(o) }, lp(MATCH, WRAP))
            prefs.edit().remove("order_id").apply()
        } else if (o.optString("username").isNotBlank()) {
            box.addView(u.text("نام کاربری: " + o.optString("username"), 14f, false, P.muted).apply {
                setPaddingRelative(0, dp(8), 0, 0)
            })
        }
        host.addView(box, lp(MATCH, WRAP))
    }

    private fun showOrder() = subPage("پیگیری سفارش", { home() }) { c ->
        val host = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        c.addView(host, lp(MATCH, WRAP))
        val id = prefs.getInt("order_id", 0)
        val tok = prefs.getString("order_token", "") ?: ""
        fun poll() {
            thread {
                val r: Any = try { Api.orderStatus(id, tok) } catch (e: Exception) { e.message ?: ApiError.MSG_UNREACHABLE }
                ui.post {
                    if (!host.isAttachedToWindow) return@post
                    host.removeAllViews()
                    if (r !is JSONObject) {
                        host.addView(u.text(r.toString(), 15f, false, P.danger))
                        ui.postDelayed({ if (host.isAttachedToWindow) poll() }, 8000)
                        return@post
                    }
                    paintBill(host, r)
                    val status = r.optString("status")
                    if (status != "done" && status != "rejected" && status != "expired" && status != "cancelled")
                        ui.postDelayed({ if (host.isAttachedToWindow) poll() }, 5000)
                }
            }
        }
        poll()
    }

    // ---------------------------------------------------------------- Test hooks (layout captures only)

    /** Puts the home screen into a given state without a VPN; used by the layout-capture tests. */
    internal fun previewHome(p: Phase, kind: Fail? = null, detail: String? = null, progress: String? = null,
                             down: Double = -1.0, up: Double = -1.0, tin: Long = -1, tout: Long = -1, ip: String? = null) {
        phase = p; failKind = kind; failDetail = detail; progressState = progress
        downBps = down; upBps = up; totalIn = tin; totalOut = tout; tunnelIp = ip
        if (p == Phase.CONNECTED) activeName = rowById(servers(), selectedId)?.optString("name")
        renderHome()
        pulse?.cancel()
    }

    private class ServerChoice(val row: JSONObject, val label: String) {
        override fun toString() = row.optString("name").ifBlank { label }
    }

    /** Closed row shows the current server; the dropdown lists the account's servers only. */
    private class ServerMenu(ctx: Context, private val font: Typeface, items: List<ServerChoice>) :
        ArrayAdapter<ServerChoice>(ctx, 0, items) {
        private fun dp(v: Int) = (v * context.resources.displayMetrics.density).toInt()
        override fun getView(pos: Int, convert: View?, parent: ViewGroup) = line(pos)
        override fun getDropDownView(pos: Int, convert: View?, parent: ViewGroup) = line(pos)
        private fun line(pos: Int) = TextView(context).apply {
            text = getItem(pos)?.label.orEmpty()
            typeface = font
            textSize = 16f
            setTextColor(Palette.ink)
            textDirection = View.TEXT_DIRECTION_ANY_RTL
            gravity = Gravity.CENTER_VERTICAL
            setPaddingRelative(dp(12), dp(8), dp(12), dp(8))
            minHeight = dp(48)
        }
    }
}
