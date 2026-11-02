package ir.viravpn

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.IBinder
import de.blinkt.openvpn.VpnProfile
import de.blinkt.openvpn.core.ConfigParser
import de.blinkt.openvpn.core.IOpenVPNServiceInternal
import de.blinkt.openvpn.core.OpenVPNService
import de.blinkt.openvpn.core.ProfileManager
import de.blinkt.openvpn.core.VPNLaunchHelper
import java.io.StringReader

/** Embeds ics-openvpn: parse the .ovpn text, inject credentials, start the built-in OpenVPNService. */
object Vpn {
    fun start(ctx: Context, name: String, ovpn: String, user: String, pass: String) {
        val cp = ConfigParser()
        cp.parseConfig(StringReader(ovpn))
        val p: VpnProfile = cp.convertProfile()
        p.mName = name
        p.mUsername = user
        p.mPassword = pass
        ProfileManager.setTemporaryProfile(ctx, p)
        VPNLaunchHelper.startOpenVpn(p, ctx.applicationContext, "ViraVPN", true)
    }

    fun stop(ctx: Context) {
        val i = Intent(ctx, OpenVPNService::class.java).setAction(OpenVPNService.START_SERVICE)
        ctx.applicationContext.bindService(i, object : ServiceConnection {
            override fun onServiceConnected(n: ComponentName?, b: IBinder?) {
                try { IOpenVPNServiceInternal.Stub.asInterface(b).stopVPN(false) } catch (_: Exception) {}
                ctx.applicationContext.unbindService(this)
            }
            override fun onServiceDisconnected(n: ComponentName?) {}
        }, Context.BIND_AUTO_CREATE)
    }
}
