using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Runtime.InteropServices;

namespace ViraNet.Desktop;

public readonly record struct NicAddress(uint IfIndex, IPAddress Address);

public static class NetInfo
{
    [StructLayout(LayoutKind.Sequential)]
    struct RouteRow
    {
        public uint Dest, Mask, Policy, NextHop, IfIndex, Type, Proto, Age, NextHopAs;
        public uint Metric1, Metric2, Metric3, Metric4, Metric5;
    }

    [DllImport("iphlpapi.dll")]
    static extern int GetBestRoute(uint dest, uint source, out RouteRow row);

    public static NicAddress? DefaultIpv4()
    {
        if (GetBestRoute(0, 0, out var row) != 0) return null;
        var nic = Find(row.IfIndex);
        var ip = nic == null ? null : Unicast(nic);
        return ip == null ? null : new NicAddress(row.IfIndex, ip);
    }

    public static NicAddress? Named(string name)
    {
        foreach (var nic in NetworkInterface.GetAllNetworkInterfaces())
        {
            if (!nic.Name.Equals(name, StringComparison.OrdinalIgnoreCase) &&
                nic.Description.IndexOf(name, StringComparison.OrdinalIgnoreCase) < 0)
                continue;
            try
            {
                var index = nic.GetIPProperties().GetIPv4Properties().Index;
                var ip = Unicast(nic);
                if (ip != null) return new NicAddress((uint)index, ip);
            }
            catch (NetworkInformationException) { }
            catch (PlatformNotSupportedException) { }
        }
        return null;
    }

    static NetworkInterface? Find(uint index)
    {
        foreach (var nic in NetworkInterface.GetAllNetworkInterfaces())
        {
            try
            {
                if (nic.GetIPProperties().GetIPv4Properties().Index == index) return nic;
            }
            catch (NetworkInformationException) { }
        }
        return null;
    }

    static IPAddress? Unicast(NetworkInterface nic)
    {
        foreach (var addr in nic.GetIPProperties().UnicastAddresses)
            if (addr.Address.AddressFamily == AddressFamily.InterNetwork && !IPAddress.IsLoopback(addr.Address))
                return addr.Address;
        return null;
    }

    public static uint Be(IPAddress ip)
    {
        var b = ip.GetAddressBytes();
        return b.Length == 4 ? ((uint)b[0] << 24) | ((uint)b[1] << 16) | ((uint)b[2] << 8) | b[3] : 0;
    }
}
