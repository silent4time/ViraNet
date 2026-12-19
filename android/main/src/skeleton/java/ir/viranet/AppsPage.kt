package ir.viranet

import android.app.Activity
import android.content.SharedPreferences
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.text.Editable
import android.text.TextUtils
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import de.blinkt.openvpn.R

/**
 * «برنامه‌های تونل»: mode, search, system-app toggle, and the installed-app list.
 * The choice is written to [AppSplit] on every change. A live tunnel is not restarted
 * from here; the screen says a reconnect is required and offers the button.
 */
internal class AppsPage(private val activity: Activity, private val u: Ui, private val prefs: SharedPreferences) {
    private class Row(val app: AppSplit.AppEntry, val root: LinearLayout, val box: CheckBox)

    fun root(connected: () -> Boolean, onBack: () -> Unit, onReconnect: () -> Unit): View {
        val stored = AppSplit.load(prefs)
        val loaded = AppSplit.effective(activity)
        if (loaded.packages != stored.normalized().packages) AppSplit.save(prefs, loaded)
        var mode = loaded.mode
        val selected = loaded.packages.toMutableSet()
        var query = ""
        var showSystem = AppSplit.showSystem(prefs)
        var builtSystem = false
        var mute = false
        val rows = ArrayList<Row>()
        val apps = AppSplit.loadApps(activity.packageManager, activity.packageName)
        val pm = activity.packageManager

        val page = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Palette.paper)
            layoutDirection = View.LAYOUT_DIRECTION_RTL
        }
        val bar = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPaddingRelative(u.dp(8), u.dp(4), u.dp(16), u.dp(4))
            minimumHeight = u.dp(52)
        }
        bar.addView(u.iconButton(R.drawable.vn_ic_back, Palette.navy, "بازگشت", onBack))
        bar.addView(u.text(AppSplit.TITLE, 18f, true, Palette.navy).apply { setPaddingRelative(u.dp(4), 0, 0, 0) },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        page.addView(bar, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        val col = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPaddingRelative(u.dp(16), u.dp(4), u.dp(16), u.dp(24))
        }
        col.addView(u.text("مشخص کنید کدام برنامه‌ها از تونل بروند و کدام مستقیم.", 14f, false, Palette.muted))
        u.gap(col, 12)

        val listHint = u.text(AppSplit.listHint(mode), 13.5f, true, Palette.teal)
        val count = u.text("", 12.5f, false, Palette.faint)
        val empty = u.text("", 14f, false, Palette.muted).apply {
            gravity = Gravity.CENTER
            setPaddingRelative(0, u.dp(18), 0, u.dp(8))
            visibility = View.GONE
        }
        val rowsBox = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }

        fun current() = AppSplit.Selection(mode, selected.toSet())

        val banner = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            background = u.fill(Palette.amberSoft, 14f)
            setPaddingRelative(u.dp(14), u.dp(12), u.dp(14), u.dp(12))
            visibility = View.GONE
        }
        banner.addView(u.text(AppSplit.RECONNECT_HINT, 13.5f, false, Palette.amber))
        val again = u.secondary(AppSplit.RECONNECT_ACTION, Palette.amber) { onReconnect() }
        again.contentDescription = AppSplit.RECONNECT_BUTTON_DESC
        banner.addView(again, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            topMargin = u.dp(8)
        })

        fun updateBanner() {
            val live = connected() && AppSplit.needsReconnect(prefs, current(), activity.packageName)
            banner.visibility = if (live) View.VISIBLE else View.GONE
        }

        fun applyVisibility() {
            var n = 0
            for (r in rows) {
                val show = AppSplit.shown(r.app, query, showSystem)
                r.root.visibility = if (show) View.VISIBLE else View.GONE
                if (show) n++
            }
            empty.visibility = if (n == 0) View.VISIBLE else View.GONE
            empty.text = if (query.isBlank()) AppSplit.EMPTY_LIST else AppSplit.EMPTY_SEARCH
            count.text = Fmt.fa(n) + " برنامه در فهرست  ·  " + Fmt.fa(selected.size) + " انتخاب‌شده"
        }

        fun paintRow(r: Row) {
            val on = !r.app.self && selected.contains(r.app.packageName)
            r.root.background = if (on) u.fill(Palette.tealSoft, 12f) else null
        }

        fun checkedFor(app: AppSplit.AppEntry) = when {
            app.self && mode == AppSplit.Mode.EXCEPT -> false
            app.self -> true
            else -> selected.contains(app.packageName)
        }

        fun listen(r: Row) {
            r.box.setOnCheckedChangeListener { _, on ->
                if (mute || r.app.self) return@setOnCheckedChangeListener
                if (on) selected.add(r.app.packageName) else selected.remove(r.app.packageName)
                paintRow(r)
                AppSplit.save(prefs, current())
                updateBanner()
                applyVisibility()
            }
        }

        fun repaintChecks() {
            mute = true
            for (r in rows) r.box.isChecked = checkedFor(r.app)
            mute = false
            for (r in rows) paintRow(r)
        }

        fun makeRow(app: AppSplit.AppEntry): Row {
            val row = LinearLayout(activity).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                minimumHeight = u.dp(60)
                setPaddingRelative(u.dp(8), u.dp(8), u.dp(8), u.dp(8))
                contentDescription = if (app.self) AppSplit.SELF_REASON else app.label
                isClickable = true
                isFocusable = true
            }
            val icon = ImageView(activity).apply {
                layoutParams = LinearLayout.LayoutParams(u.dp(40), u.dp(40))
                scaleType = ImageView.ScaleType.FIT_CENTER
                val drawable = try { pm.getApplicationIcon(app.packageName) } catch (_: Exception) { null }
                if (drawable != null) setImageDrawable(drawable) else {
                    setImageResource(R.drawable.vn_ic_apps)
                    imageTintList = ColorStateList.valueOf(Palette.muted)
                }
            }
            val names = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
            val title = if (app.self) app.label + " (ویرا‌نت)" else app.label
            names.addView(u.text(title, 15f, true, Palette.ink).apply {
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
            })
            val sub = if (app.self) "همیشه از تونل" else app.packageName
            names.addView(u.text(sub, 12f, false, Palette.faint).apply {
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
                textDirection = if (app.self) View.TEXT_DIRECTION_ANY_RTL else View.TEXT_DIRECTION_LTR
            })
            val box = CheckBox(activity).apply {
                isChecked = checkedFor(app)
                isEnabled = !app.self
                buttonTintList = ColorStateList(
                    arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf()),
                    intArrayOf(Palette.teal, Palette.faint))
                contentDescription = if (app.self) AppSplit.SELF_REASON else "انتخاب ${app.label}"
            }
            row.addView(icon)
            row.addView(names, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginStart = u.dp(10)
                marginEnd = u.dp(8)
            })
            row.addView(box)
            val held = Row(app, row, box)
            listen(held)
            paintRow(held)
            row.setOnClickListener {
                if (app.self) {
                    Toast.makeText(activity, AppSplit.SELF_REASON, Toast.LENGTH_SHORT).show()
                    return@setOnClickListener
                }
                box.isChecked = !box.isChecked
            }
            return held
        }

        fun rebuild(includeSystem: Boolean) {
            rowsBox.removeAllViews()
            rows.clear()
            for (app in apps) {
                if (!includeSystem && app.system && !app.self) continue
                val r = makeRow(app)
                rows.add(r)
                rowsBox.addView(r.root, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                    topMargin = u.dp(4)
                })
            }
            builtSystem = includeSystem
            applyVisibility()
        }

        val chromes = ArrayList<Pair<AppSplit.Mode, LinearLayout>>()
        fun paintModes() {
            for ((m, row) in chromes) {
                val on = m == mode
                row.background = if (on) u.ripple(u.outline(Palette.teal, 2, Palette.tealSoft, 14f), 0x2214918C)
                else u.ripple(u.outline(Palette.line, 1, Color.WHITE, 14f), 0x2216324F)
                val dot = row.getChildAt(0)
                dot.background = if (on) u.oval(Palette.teal) else GradientDrawable().apply {
                    shape = GradientDrawable.OVAL
                    setColor(Color.TRANSPARENT)
                    setStroke(u.dp(2), Palette.faint)
                }
            }
            listHint.text = AppSplit.listHint(mode)
        }

        for (m in AppSplit.Mode.entries) {
            val title = when (m) {
                AppSplit.Mode.ALL -> AppSplit.MODE_ALL
                AppSplit.Mode.ONLY -> AppSplit.MODE_ONLY
                AppSplit.Mode.EXCEPT -> AppSplit.MODE_EXCEPT
            }
            val row = LinearLayout(activity).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPaddingRelative(u.dp(12), u.dp(12), u.dp(12), u.dp(12))
                contentDescription = title
                isClickable = true
                isFocusable = true
                setOnClickListener {
                    if (mode == m) return@setOnClickListener
                    mode = m
                    AppSplit.save(prefs, current())
                    paintModes()
                    repaintChecks()
                    updateBanner()
                }
            }
            row.addView(View(activity), LinearLayout.LayoutParams(u.dp(18), u.dp(18)))
            val textCol = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
            textCol.addView(u.text(title, 15f, true, Palette.ink))
            textCol.addView(u.text(AppSplit.modeDetail(m), 13f, false, Palette.muted).apply {
                setPaddingRelative(0, u.dp(2), 0, 0)
            })
            row.addView(textCol, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = u.dp(10) })
            chromes.add(m to row)
            col.addView(row, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            u.gap(col, 8)
        }
        paintModes()

        col.addView(banner, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        u.gap(col, 8)
        col.addView(u.text(AppSplit.SELF_REASON, 13f, false, Palette.muted))
        col.addView(u.text("اتصال تازه همین انتخاب را به کار می‌برد.", 13f, false, Palette.muted).apply {
            setPaddingRelative(0, u.dp(2), 0, 0)
        })
        u.gap(col, 12)

        val search = EditText(activity).apply {
            typeface = u.font
            textSize = 15f
            setTextColor(Palette.ink)
            setHintTextColor(Palette.faint)
            hint = "جستجوی نام برنامه"
            contentDescription = AppSplit.SEARCH_DESC
            background = u.outline(Palette.fieldLine, 1, Color.WHITE, 14f)
            setPaddingRelative(u.dp(14), u.dp(12), u.dp(14), u.dp(12))
            isSingleLine = true
            textDirection = View.TEXT_DIRECTION_ANY_RTL
            imeOptions = EditorInfo.IME_ACTION_DONE
            inputType = android.text.InputType.TYPE_CLASS_TEXT
            setOnFocusChangeListener { v, f ->
                v.background = if (f) u.outline(Palette.teal, 2, Color.WHITE, 14f) else u.outline(Palette.fieldLine, 1, Color.WHITE, 14f)
            }
            setOnEditorActionListener { v, action, _ ->
                if (action == EditorInfo.IME_ACTION_DONE) {
                    val imm = activity.getSystemService(Activity.INPUT_METHOD_SERVICE) as? InputMethodManager
                    imm?.hideSoftInputFromWindow(v.windowToken, 0)
                    true
                } else false
            }
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                override fun afterTextChanged(s: Editable?) {
                    query = s?.toString().orEmpty()
                    applyVisibility()
                }
            })
        }
        col.addView(search, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        u.gap(col, 8)

        val system = CheckBox(activity).apply {
            text = AppSplit.SHOW_SYSTEM
            typeface = u.font
            textSize = 14f
            setTextColor(Palette.ink)
            isChecked = showSystem
            contentDescription = AppSplit.SHOW_SYSTEM
            buttonTintList = ColorStateList(
                arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf()),
                intArrayOf(Palette.teal, Palette.faint))
            setOnCheckedChangeListener { _, on ->
                showSystem = on
                AppSplit.saveShowSystem(prefs, on)
                if (on && !builtSystem) rebuild(includeSystem = true) else applyVisibility()
            }
        }
        col.addView(system)
        col.addView(u.text("فقط برنامه‌هایی که اجازهٔ اینترنت دارند فهرست شده‌اند.", 12.5f, false, Palette.faint))
        u.gap(col, 10)
        col.addView(listHint)
        col.addView(count.apply { setPaddingRelative(0, u.dp(2), 0, u.dp(4)) })
        col.addView(empty)
        col.addView(rowsBox)
        col.addView(u.copyright())

        val scroll = ScrollView(activity).apply {
            isFillViewport = true
            isVerticalScrollBarEnabled = false
            addView(col)
        }
        page.addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        rebuild(includeSystem = showSystem)
        updateBanner()
        return page
    }
}
