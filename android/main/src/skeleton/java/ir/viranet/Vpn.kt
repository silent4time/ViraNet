package ir.viranet

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.IBinder
import de.blinkt.openvpn.R
import de.blinkt.openvpn.VpnProfile
import de.blinkt.openvpn.core.ConfigParser
import de.blinkt.openvpn.core.IOpenVPNServiceInternal
import de.blinkt.openvpn.core.OpenVPNService
import de.blinkt.openvpn.core.ProfileManager
import de.blinkt.openvpn.core.VPNLaunchHelper
import ir.viranet.ConnectText.Fail
import java.io.StringReader

/** Embeds ics-openvpn: parse the .ovpn text, inject credentials, start the built-in OpenVPNService. */
object Vpn {
    /**
     * Disconnect binds to OpenVPNService and only then calls stopVPN. That callback can land after the user has
     * already started again. stopVPN sends SIGINT to every live management thread and then ignores further STATE
     * lines, so the new session stays up (or comes up) while the UI never hears CONNECTED. A start bumps [opEpoch]
     * and a stop captured earlier must not run.
     */
    private val opLock = Any()
    private var opEpoch = 0

    internal fun stopEpoch(): Int = synchronized(opLock) { opEpoch }
    internal fun beginStartEpoch(): Int = synchronized(opLock) { ++opEpoch }
    internal fun stopApplies(ticket: Int): Boolean = synchronized(opLock) { ticket == opEpoch }

    /** A connect attempt that failed before OpenVPN was started; [kind] picks the Persian message. */
    class StartError(val kind: Fail, detail: String? = null) : Exception(detail ?: kind.name)

    private val modernCiphers = listOf("AES-256-GCM", "AES-128-GCM", "CHACHA20-POLY1305")

    /** Parses one .ovpn text into an ics-openvpn profile carrying the service username and password. */
    fun buildProfile(name: String, ovpn: String, user: String, pass: String,
                     keyPassphrase: String = Config.keyPassphrase,
                     split: AppSplit.Selection = AppSplit.Selection.ALL,
                     selfPackage: String = ""): VpnProfile {
        if (ovpn.isBlank()) throw StartError(Fail.NO_PROFILE)
        val p = try {
            val cp = ConfigParser()
            cp.parseConfig(StringReader(ovpn))
            cp.convertProfile()
        } catch (e: Exception) {
            throw StartError(Fail.PARSE, e.message)
        }
        p.mName = name
        p.mUsername = user
        p.mPassword = pass
        // Every baked client key is a passphrase-protected PKCS#8 key ("ENCRYPTED PRIVATE KEY"). Its passphrase is
        // the operator's build-time key_passphrase (config.json), not the account password. Without it OpenVPN would
        // wait for "Need 'Private Key' password" forever, so fail early with the key message instead.
        if (p.requireTLSKeyPassword() && p.mKeyPassword.isNullOrEmpty()) {
            if (keyPassphrase.isEmpty()) throw StartError(Fail.KEY, "no key_passphrase configured")
            p.mKeyPassword = keyPassphrase
        }
        keepProfileCipher(p)
        routeAllTraffic(p)
        // routeAllTraffic installs the full-tunnel default. The saved per-app choice replaces that list.
        AppSplit.apply(p, split, selfPackage)
        // Fail fast on a dead server: OpenVPN's connect-timeout (= server-poll-timeout) covers the TCP connect and,
        // for UDP, the wait for the first server packet. Its default is 120 s; each transport gets 15 s here.
        for (c in p.mConnections) if (c.mConnectTimeout <= 0) c.mConnectTimeout = OvpnMerge.PER_REMOTE_TIMEOUT
        return p
    }

    /**
     * ics-openvpn drops a plain `cipher X` line unless compat-mode is set, so the generated config only offered
     * the GCM defaults. Desktop OpenVPN 2.5+/2.6 keeps X usable: it is added to data-ciphers and used as fallback
     * when the server does not negotiate. Do the same so the app behaves like the .ovpn file on a PC.
     */
    fun keepProfileCipher(p: VpnProfile) {
        val c = p.mCipher?.trim()?.uppercase().orEmpty()
        if (c.isEmpty() || !p.mDataCiphers.isNullOrBlank() || p.mCompatMode > 0) return
        p.mDataCiphers = (modernCiphers + c).distinct().joinToString(":")
        // Fallback for every profile cipher, GCM included: the MikroTik servers do not negotiate (NCP). Measured with
        // OpenVPN 2.6 against s2 (cipher AES-128-GCM): without data-ciphers-fallback the server resets the session
        // right after the TLS handshake; with it the handshake reaches the username/password check.
        if (c != "NONE") {
            val extra = "data-ciphers-fallback $c"
            val custom = p.mCustomConfigOptions.orEmpty()
            if (!custom.contains("data-ciphers-fallback")) {
                p.mCustomConfigOptions = (if (custom.isBlank()) "" else custom.trimEnd() + "\n") + extra + "\n"
                p.mUseCustomConfig = true
            }
        }
    }

    /** Gateway that ics-openvpn always puts inside the tunnel (OpenVPNService.addRoute treats it as a VPN route). */
    const val TUNNEL_GW = "255.255.255.255"
    /** Public resolvers reached through the tunnel; the MikroTik servers push no DNS. */
    val TUNNEL_DNS = listOf("1.1.1.1", "8.8.8.8")
    /** Options appended to every profile so all IPv4 traffic and DNS use the tunnel and IPv6 cannot leak. */
    val ROUTE_ALL_OPTIONS = listOf(
        // A pushed redirect-gateway/route-gateway would put routes back on the server's route-gateway (see below).
        "pull-filter ignore \"redirect-gateway\"",
        // No IPv6 is set up: the unused address family is then blocked by VpnService instead of bypassing the VPN.
        "pull-filter ignore \"ifconfig-ipv6\"",
        "pull-filter ignore \"route-ipv6\"",
        "route 0.0.0.0 0.0.0.0 $TUNNEL_GW",
        // Bigger socket buffers. The servers stay on the profile cipher; this only stops the socket from choking.
        "sndbuf 524288",
        "rcvbuf 524288",
    )

    /**
     * Root cause of "connected, but traffic and the public IP stay on the normal network" (0.4.6 and older):
     * `redirect-gateway def1` is imported by ics-openvpn as `route 0.0.0.0 0.0.0.0 vpn_gateway`. With OpenVPN 2 on
     * Android every ROUTE reaches the app as "... <gateway> dev android-gw", and OpenVPNService.addRoute only keeps a
     * route inside the VPN when that gateway lies in the tunnel subnet. MikroTik (RouterOS) servers push
     * `topology subnet`, `ifconfig <ip> <netmask setting>` and `route-gateway <PPP profile local-address>`; that
     * local-address is not required to be in the client's subnet. When it is not, the default route is recorded as
     * EXCLUDED (Android 13+: excludeRoute 0.0.0.0/0), and when no route-gateway is pushed OpenVPN drops the route
     * ("vpn_gateway undefined"). Either way the tunnel comes up but no app traffic enters it.
     * Fix (upstream engine untouched): route everything with the gateway ics-openvpn always treats as VPN-internal,
     * ignore pushed redirect-gateway/IPv6, force DNS through the tunnel and keep the unused IPv6 family blocked.
     */
    fun routeAllTraffic(p: VpnProfile) {
        p.mUseDefaultRoute = false
        p.mUseDefaultRoutev6 = false
        p.mRoutenopull = false
        p.mBlockUnusedAddressFamilies = true
        p.mAllowAppVpnBypass = false
        // Full tunnel until AppSplit.apply overlays the saved per-app choice. buildProfile does that next;
        // calling routeAllTraffic on its own (and the 0.6.x default) still tunnels every app.
        p.mAllowedAppsVpnAreDisallowed = true
        p.mAllowedAppsVpn = HashSet()
        p.mOverrideDNS = true
        p.mDNS1 = TUNNEL_DNS[0]
        p.mDNS2 = TUNNEL_DNS[1]
        p.mSearchDomain = "" // ics-openvpn's default search domain (blinkt.de) is not ours
        val custom = p.mCustomConfigOptions.orEmpty().lines().filter { it.isNotBlank() }.toMutableList()
        for (o in ROUTE_ALL_OPTIONS) if (custom.none { it.trim() == o }) custom.add(o)
        p.mCustomConfigOptions = custom.joinToString("\n") + "\n"
        p.mUseCustomConfig = true
    }

    /** Throws [StartError] when ics-openvpn would refuse the profile or would wait for a password prompt. */
    fun validate(ctx: Context, p: VpnProfile) {
        val check = p.checkProfile(ctx)
        if (check != R.string.no_error_found) throw StartError(Fail.PARSE, ctx.getString(check))
        if (p.needUserPWInput(null, null) != 0) throw StartError(Fail.NO_CREDENTIALS)
    }

    /**
     * Starts (or replaces) the VPN. The running session is replaced by OpenVPNService itself, so no separate stop
     * is sent first: an asynchronous stop could reach the service after the new session started and kill it.
     */
    fun start(ctx: Context, name: String, ovpn: String, user: String, pass: String) {
        if (user.isBlank() || pass.isEmpty()) throw StartError(Fail.NO_CREDENTIALS)
        val split = AppSplit.effective(ctx)
        val p = buildProfile(name, ovpn, user, pass, split = split, selfPackage = ctx.packageName)
        validate(ctx, p)
        beginStartEpoch()
        try {
            ProfileManager.setTemporaryProfile(ctx, p)
            VPNLaunchHelper.startOpenVpn(p, ctx.applicationContext, "viranet", true)
            // The service reads the profile written above, including mAllowedAppsVpn. Remember that
            // fingerprint so the UI can tell a later edit from what this session actually installed.
            AppSplit.markApplied(ctx, split)
        } catch (e: StartError) {
            throw e
        } catch (e: Exception) {
            throw StartError(Fail.SERVICE, e.javaClass.simpleName + (e.message?.let { ": $it" } ?: ""))
        }
    }

    fun stop(ctx: Context) {
        val app = ctx.applicationContext
        val ticket = stopEpoch()
        val i = Intent(app, OpenVPNService::class.java).setAction(OpenVPNService.START_SERVICE)
        try {
            app.bindService(i, object : ServiceConnection {
                override fun onServiceConnected(n: ComponentName?, b: IBinder?) {
                    try {
                        if (stopApplies(ticket)) IOpenVPNServiceInternal.Stub.asInterface(b).stopVPN(false)
                    } catch (_: Exception) {}
                    try { app.unbindService(this) } catch (_: Exception) {}
                }
                override fun onServiceDisconnected(n: ComponentName?) {}
            }, Context.BIND_AUTO_CREATE)
        } catch (_: Exception) {}
    }
}
