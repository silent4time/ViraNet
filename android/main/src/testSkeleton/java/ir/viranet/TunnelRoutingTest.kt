package ir.viranet

import de.blinkt.openvpn.core.NetworkSpace
import de.blinkt.openvpn.core.OpenVPNService
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config as RConfig

/**
 * Feeds the unmodified ics-openvpn OpenVPNService the management calls OpenVPN 2 makes on Android
 * ("ROUTE <net> <mask> <gateway> dev android-gw") for a MikroTik-style push:
 *   topology subnet, ifconfig 10.20.0.5 255.255.255.0, route-gateway 10.10.0.1 (PPP local-address outside the pool).
 * Shows why 0.4.6 was "connected" without carrying traffic, and that the 0.4.7 route is always inside the VPN.
 */
@RunWith(RobolectricTestRunner::class)
@RConfig(sdk = [34])
class TunnelRoutingTest {
    private fun routesOf(s: OpenVPNService): NetworkSpace {
        val tc = OpenVPNService::class.java.getDeclaredField("tunConfig").apply { isAccessible = true }.get(s)
        return tc.javaClass.getDeclaredField("mRoutes").apply { isAccessible = true }.get(tc) as NetworkSpace
    }
    private fun service() = Robolectric.buildService(OpenVPNService::class.java).get()
    /** IpAddress is package-private in ics-openvpn, so read the list reflectively as plain objects. */
    private fun NetworkSpace.has(included: Boolean, cidr: String): Boolean =
        (NetworkSpace::class.java.getMethod("getNetworks", Boolean::class.javaPrimitiveType).invoke(this, included) as Collection<*>)
            .any { it.toString() == cidr }

    @Test fun oldRouteViaMikrotikGatewayOutsideSubnetIsExcluded() {
        val s = service()
        s.setLocalIP("10.20.0.5", "255.255.255.0", 1500, "subnet")
        s.addRoute("0.0.0.0", "0.0.0.0", "10.10.0.1", "android-gw") // route 0.0.0.0 0.0.0.0 vpn_gateway, 0.4.6
        val r = routesOf(s)
        assertTrue("0.4.6: default route ends up EXCLUDED from the VPN", r.has(false, "0.0.0.0/0"))
        assertFalse(r.has(true, "0.0.0.0/0"))
    }

    @Test fun oldRouteWorksOnlyWhenGatewayIsInsideSubnet() {
        val s = service()
        s.setLocalIP("10.20.0.5", "255.255.255.0", 1500, "subnet")
        s.addRoute("0.0.0.0", "0.0.0.0", "10.20.0.1", "android-gw")
        assertTrue(routesOf(s).has(true, "0.0.0.0/0"))
    }

    @Test fun newRouteIsAlwaysInsideVpn() {
        for ((ip, mask, mode) in listOf(Triple("10.20.0.5", "255.255.255.0", "subnet"), Triple("10.20.0.5", "255.255.255.255", "subnet"),
                                        Triple("10.8.0.6", "10.8.0.5", "net30"), Triple("172.16.9.9", "255.255.0.0", "subnet"))) {
            val s = service()
            s.setLocalIP(ip, mask, 1500, mode)
            s.addRoute("0.0.0.0", "0.0.0.0", Vpn.TUNNEL_GW, "android-gw") // route 0.0.0.0 0.0.0.0 255.255.255.255, 0.4.7
            val r = routesOf(s)
            assertTrue("$ip/$mask: default route inside the VPN", r.has(true, "0.0.0.0/0"))
            assertFalse(r.has(false, "0.0.0.0/0"))
        }
    }
}
