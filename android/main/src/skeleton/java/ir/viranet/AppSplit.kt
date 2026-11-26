package ir.viranet

import android.content.Context
import android.content.SharedPreferences
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import de.blinkt.openvpn.VpnProfile
import java.util.Locale

/**
 * Which installed apps use the ViraNet tunnel.
 *
 * The ics-openvpn engine already installs this on [android.net.VpnService.Builder]:
 * an empty disallow-list is "every app" (what 0.6.x did), a non-empty disallow-list is
 * "everyone except these", and an allow-list is "only these". The two calls cannot be mixed.
 *
 * ViraNet's own package is forced onto the tunnel. The UI process and the `:openvpn` process
 * share that UID, and the exit-city lookup plus account/update calls run in the UI process.
 * Leaving the app outside the tunnel would make those calls use the physical network, so the
 * city line would no longer be the VPN exit. The OpenVPN socket to the server is still
 * [android.net.VpnService.protect]'d inside the engine, in every mode, so the tunnel does not
 * route back into itself.
 */
object AppSplit {
    const val PREFS = "vira"
    const val TITLE = "برنامه‌های تونل"
    const val RECONNECT_HINT = "برای اعمال روی همین اتصال، یک بار دوباره وصل شوید."
    const val RECONNECT_ACTION = "اتصال دوباره"
    const val RECONNECT_BUTTON_DESC = "اعمال برنامه‌ها با اتصال دوباره"
    const val SELF_REASON = "ویرا‌نت همیشه از تونل می‌رود تا حساب، به‌روزرسانی و شهر خروجی قطع نشود."
    const val EMPTY_SEARCH = "برنامه‌ای با این عبارت پیدا نشد."
    const val EMPTY_LIST = "برنامه‌ای با اجازهٔ اینترنت پیدا نشد."
    const val MODE_ALL = "همه از تونل"
    const val MODE_ONLY = "فقط انتخاب‌شده‌ها"
    const val MODE_EXCEPT = "همه به‌جز انتخاب‌شده‌ها"
    const val SHOW_SYSTEM = "نمایش برنامه‌های سیستمی"
    const val SEARCH_DESC = "جستجوی برنامه"

    private const val KEY_MODE = "split_mode"
    private const val KEY_PKGS = "split_pkgs"
    private const val KEY_APPLIED = "split_applied"
    private const val KEY_SYSTEM = "split_show_system"

    enum class Mode { ALL, ONLY, EXCEPT }

    data class Selection(val mode: Mode, val packages: Set<String>) {
        fun normalized() = Selection(mode, packages.map { it.trim() }.filter { it.isNotEmpty() }.toSet())
        companion object {
            val ALL = Selection(Mode.ALL, emptySet())
        }
    }

    /** What [de.blinkt.openvpn.core.OpenVPNService] will pass to the builder. */
    data class Applied(val disallow: Boolean, val packages: Set<String>)

    data class AppEntry(val packageName: String, val label: String, val system: Boolean, val self: Boolean = false)

    fun modeOf(raw: String?): Mode = when (raw) {
        "only" -> Mode.ONLY
        "except" -> Mode.EXCEPT
        else -> Mode.ALL
    }

    fun applyTo(selection: Selection, selfPackage: String): Applied {
        val n = selection.normalized()
        val self = selfPackage.trim()
        val pkgs = n.packages
        return when (n.mode) {
            // Packages stored under ALL are kept for the other modes but not installed.
            Mode.ALL -> Applied(disallow = true, packages = emptySet())
            // Allow-list. Self is always included so an empty pick does not fall through the
            // engine's "add ourselves, otherwise every app is allowed" branch, and so the app's
            // own HTTP stays on the tunnel.
            Mode.ONLY -> Applied(disallow = false, packages = if (self.isEmpty()) pkgs else pkgs + self)
            // Disallow-list. Self is stripped even if it was stored: the app cannot bypass.
            Mode.EXCEPT -> Applied(disallow = true, packages = if (self.isEmpty()) pkgs else pkgs - self)
        }
    }

    fun apply(profile: VpnProfile, selection: Selection, selfPackage: String) {
        val a = applyTo(selection, selfPackage)
        profile.mAllowAppVpnBypass = false
        profile.mAllowedAppsVpnAreDisallowed = a.disallow
        profile.mAllowedAppsVpn = HashSet(a.packages)
    }

    /**
     * Package names that are no longer installed must not be written into the profile.
     * The UI cannot untick them (they are absent from the list) and the engine would otherwise
     * try to add them and remove them from the set it is iterating.
     * A null [installed] means the package list could not be read; the selection is kept.
     */
    fun retainInstalled(selection: Selection, installed: Set<String>?): Selection {
        val n = selection.normalized()
        if (installed == null) return n
        return Selection(n.mode, n.packages.filter { it in installed }.toSet())
    }

    /** Currently installed package names, or null when the package manager cannot be queried. */
    fun installedPackageNames(pm: PackageManager): Set<String>? = try {
        @Suppress("DEPRECATION")
        pm.getInstalledApplications(0).map { it.packageName }.toSet()
    } catch (_: Exception) {
        null
    }

    /** Saved choice with uninstalled packages removed. This is what connect applies and what the UI shows. */
    fun effective(ctx: Context): Selection = retainInstalled(load(ctx), installedPackageNames(ctx.packageManager))

    /** Stable across set iteration order. Package names do not contain commas. */
    fun fingerprint(selection: Selection, selfPackage: String): String {
        val a = applyTo(selection, selfPackage)
        val kind = if (a.disallow) "d" else "a"
        return kind + ":" + a.packages.toSortedSet().joinToString(",")
    }

    fun summary(selection: Selection, selfPackage: String): String {
        val others = applyTo(selection, selfPackage).packages.count { it != selfPackage.trim() }
        return when (selection.mode) {
            Mode.ALL -> "همهٔ برنامه‌ها از تونل می‌روند."
            Mode.ONLY -> if (others == 0) "فقط خود ویرا‌نت از تونل می‌رود."
                else "فقط ${Fmt.fa(others)} برنامه، به‌علاوهٔ خود ویرا‌نت، از تونل می‌روند."
            Mode.EXCEPT -> if (others == 0) "همهٔ برنامه‌ها از تونل می‌روند."
                else "${Fmt.fa(others)} برنامه مستقیم می‌روند و بقیه از تونل."
        }
    }

    fun modeDetail(mode: Mode): String = when (mode) {
        Mode.ALL -> "پیش‌فرض. مثل قبل، ترافیک همهٔ برنامه‌ها از تونل می‌رود."
        Mode.ONLY -> "فقط برنامه‌های تیک‌خورده از تونل می‌روند و بقیه مستقیم وصل می‌شوند."
        Mode.EXCEPT -> "برنامه‌های تیک‌خورده مستقیم می‌روند و بقیه از تونل."
    }

    fun listHint(mode: Mode): String = when (mode) {
        Mode.ALL -> "تیک‌ها ذخیره می‌شوند. در این حالت روی اتصال اثری ندارند."
        Mode.ONLY -> "تیک یعنی این برنامه از تونل برود."
        Mode.EXCEPT -> "تیک یعنی این برنامه مستقیم و بدون تونل برود."
    }

    fun shown(app: AppEntry, query: String, showSystem: Boolean): Boolean {
        if (app.system && !showSystem && !app.self) return false
        val q = query.trim()
        if (q.isEmpty()) return true
        return app.label.contains(q, ignoreCase = true) || app.packageName.contains(q, ignoreCase = true)
    }

    /**
     * Apps that hold [android.Manifest.permission.INTERNET]. Others cannot send traffic through
     * the tunnel. [selfPackage] is always kept so the row that explains the exception is visible.
     */
    fun loadApps(pm: PackageManager, selfPackage: String): List<AppEntry> {
        val infos = try {
            @Suppress("DEPRECATION")
            pm.getInstalledApplications(PackageManager.GET_META_DATA)
        } catch (_: Exception) {
            emptyList()
        }
        val collator = java.text.Collator.getInstance(Locale.forLanguageTag("fa"))
        val out = ArrayList<AppEntry>()
        for (info in infos) {
            val self = info.packageName == selfPackage
            val internet = pm.checkPermission(android.Manifest.permission.INTERNET, info.packageName) ==
                PackageManager.PERMISSION_GRANTED
            if (!internet && !self) continue
            val label = try {
                info.loadLabel(pm).toString().trim()
            } catch (_: Exception) {
                ""
            }
            val system = info.flags and ApplicationInfo.FLAG_SYSTEM != 0
            out.add(AppEntry(info.packageName, label.ifEmpty { info.packageName }, system, self))
        }
        return out.sortedWith(Comparator { a, b ->
            if (a.self != b.self) return@Comparator if (a.self) -1 else 1
            collator.compare(a.label, b.label)
        })
    }

    private fun prefs(ctx: Context) = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun load(ctx: Context): Selection = load(prefs(ctx))

    fun load(prefs: SharedPreferences): Selection {
        val mode = modeOf(prefs.getString(KEY_MODE, null))
        val pkgs = prefs.getStringSet(KEY_PKGS, emptySet()).orEmpty()
            .map { it.trim() }.filter { it.isNotEmpty() }.toSet()
        return Selection(mode, pkgs)
    }

    fun save(ctx: Context, selection: Selection) = save(prefs(ctx), selection)

    fun save(prefs: SharedPreferences, selection: Selection) {
        val n = selection.normalized()
        val mode = when (n.mode) {
            Mode.ALL -> "all"
            Mode.ONLY -> "only"
            Mode.EXCEPT -> "except"
        }
        // A fresh set: the instance returned by getStringSet must not be written back.
        prefs.edit().putString(KEY_MODE, mode).putStringSet(KEY_PKGS, HashSet(n.packages)).commit()
    }

    fun showSystem(prefs: SharedPreferences) = prefs.getBoolean(KEY_SYSTEM, false)

    fun saveShowSystem(prefs: SharedPreferences, show: Boolean) {
        prefs.edit().putBoolean(KEY_SYSTEM, show).commit()
    }

    /** Written from [Vpn.start] after the profile that carries this choice has been handed to the service. */
    fun markApplied(ctx: Context, selection: Selection) {
        prefs(ctx).edit().putString(KEY_APPLIED, fingerprint(selection, ctx.packageName)).commit()
    }

    /**
     * True when a tunnel is already up (or was) with a different choice. No stored fingerprint
     * means the next connect is the first one that will apply the saved choice, so no reconnect
     * is owed yet. ALL and an empty EXCEPT list share a fingerprint: both tunnel every app.
     */
    fun needsReconnect(prefs: SharedPreferences, selection: Selection, selfPackage: String): Boolean {
        val applied = prefs.getString(KEY_APPLIED, null) ?: return false
        return applied != fingerprint(selection, selfPackage)
    }
}
