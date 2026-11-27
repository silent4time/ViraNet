using System.Net;
using System.Runtime.InteropServices;

namespace ViraNet.Desktop;

/// <summary>
/// Per-app steering with WinDivert 2.2. OpenVPN has no per-app routes on Windows, so this process
/// NATs selected flows between the physical NIC and the ViraNet wintun adapter.
/// Packets that are not rewritten are sent back unchanged; dropping one would black-hole that flow.
/// </summary>
public sealed class WinDivertSplit : IDisposable
{
    const string Dll = "WinDivert.dll";
    readonly object _gate = new();
    IntPtr _handle = new(-1);
    Thread? _thread;
    volatile bool _stop;
    readonly FlowTable _flows = new();

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr LoadLibrary(string path);

    static void EnsureLoaded()
    {
        var path = Path.Combine(AppPaths.VpnDir, "WinDivert.dll");
        var sys = Path.Combine(AppPaths.VpnDir, "WinDivert64.sys");
        if (!File.Exists(path) || !File.Exists(sys))
            throw new InvalidOperationException("فایل‌های WinDivert در پوشهٔ vpn کنار برنامه نیستند.");
        if (LoadLibrary(path) == IntPtr.Zero)
            throw new InvalidOperationException("WinDivert.dll بار نشد (کد " + Marshal.GetLastWin32Error() + ").");
    }

    [DllImport(Dll, CallingConvention = CallingConvention.Cdecl, CharSet = CharSet.Ansi, SetLastError = true)]
    static extern IntPtr WinDivertOpen(string filter, uint layer, short priority, ulong flags);

    [DllImport(Dll, CallingConvention = CallingConvention.Cdecl, SetLastError = true)]
    static extern bool WinDivertRecv(IntPtr handle, byte[] packet, uint packetLen, out uint recvLen, byte[] addr);

    [DllImport(Dll, CallingConvention = CallingConvention.Cdecl, SetLastError = true)]
    static extern bool WinDivertSend(IntPtr handle, byte[] packet, uint packetLen, out uint sendLen, byte[] addr);

    [DllImport(Dll, CallingConvention = CallingConvention.Cdecl, SetLastError = true)]
    static extern bool WinDivertHelperCalcChecksums(byte[] packet, uint packetLen, byte[] addr, ulong flags);

    [DllImport(Dll, CallingConvention = CallingConvention.Cdecl, SetLastError = true)]
    static extern bool WinDivertClose(IntPtr handle);

    public void Start(SplitMode mode, SplitRules.Selection selection, string selfExe, string openVpnExe,
        NicAddress physical, NicAddress tunnel, IPAddress? server, int serverPort)
    {
        var filter = mode == SplitMode.Only
            ? "ip and ((outbound and ifIdx == " + physical.IfIndex + ") or (inbound and ifIdx == " + tunnel.IfIndex + "))"
            : "ip and ((outbound and ifIdx == " + tunnel.IfIndex + ") or (inbound and ifIdx == " + physical.IfIndex + "))";
        EnsureLoaded();
        var handle = WinDivertOpen(filter, 0, 0, 0);
        if (handle == IntPtr.Zero || handle == new IntPtr(-1))
            throw new InvalidOperationException("WinDivert باز نشد (کد " + Marshal.GetLastWin32Error() + "). فایل‌های vpn\\WinDivert.dll و WinDivert64.sys باید کنار برنامه باشند و اجازهٔ مدیر داده شده باشد.");
        _handle = handle;
        _stop = false;
        _thread = new Thread(() => Loop(mode, selection, selfExe, openVpnExe, physical, tunnel, server, serverPort))
        {
            IsBackground = true,
            Name = "viranet-split"
        };
        _thread.Start();
    }

    void Loop(SplitMode mode, SplitRules.Selection selection, string selfExe, string openVpnExe,
        NicAddress physical, NicAddress tunnel, IPAddress? server, int serverPort)
    {
        var packet = new byte[65535];
        var addr = new byte[DivertAddress.Size];
        var physBe = NetInfo.Be(physical.Address);
        var tunBe = NetInfo.Be(tunnel.Address);
        var serverBe = server == null ? 0u : NetInfo.Be(server);
        var sel = selection;
        while (!_stop)
        {
            if (!WinDivertRecv(_handle, packet, (uint)packet.Length, out var len, addr)) break;
            try
            {
                Handle(packet, (int)len, addr, mode, sel, selfExe, openVpnExe, physical.IfIndex, tunnel.IfIndex, physBe, tunBe, serverBe, serverPort);
            }
            catch
            {
                Send(packet, len, addr);
            }
        }
    }

    void Handle(byte[] packet, int len, byte[] addr, SplitMode mode, SplitRules.Selection selection,
        string selfExe, string openVpnExe, uint physIf, uint tunIf, uint physBe, uint tunBe, uint serverBe, int serverPort)
    {
        var span = packet.AsSpan(0, len);
        if (!Ipv4Packet.TryParse(span, out var view) || view.Fragment)
        {
            Send(packet, (uint)len, addr);
            return;
        }
        var outbound = DivertAddress.Outbound(addr);
        var ifIdx = DivertAddress.IfIdx(addr);
        var now = Environment.TickCount64;
        if (mode == SplitMode.Only)
        {
            if (outbound && ifIdx == physIf)
            {
                if (serverBe != 0 && view.Dst == serverBe && (serverPort == 0 || view.DstPort == serverPort))
                {
                    Send(packet, (uint)len, addr);
                    return;
                }
                var owner = view.SrcPort == 0 ? null : ProcessOwner.PathFor(view.Protocol, view.Src, view.SrcPort);
                if (!SplitRules.WantTunnel(selection, owner, selfExe, openVpnExe))
                {
                    Send(packet, (uint)len, addr);
                    return;
                }
                var rewritten = Ipv4Packet.Rewrite(span, tunBe, null);
                if (rewritten == null) { Send(packet, (uint)len, addr); return; }
                _flows.Remember(view.Protocol, view.Src, view.SrcPort, view.Dst, view.DstPort, tunBe, now, 120_000);
                DivertAddress.SetIfIdx(addr, tunIf);
                DivertAddress.SetOutbound(addr, true);
                Send(rewritten, (uint)rewritten.Length, addr);
                return;
            }
            if (!outbound && ifIdx == tunIf &&
                _flows.TryOriginalSrc(view.Protocol, view.Src, view.SrcPort, view.Dst, view.DstPort, now, out var original))
            {
                var rewritten = Ipv4Packet.Rewrite(span, null, original);
                if (rewritten == null) { Send(packet, (uint)len, addr); return; }
                DivertAddress.SetIfIdx(addr, physIf);
                DivertAddress.SetOutbound(addr, false);
                Send(rewritten, (uint)rewritten.Length, addr);
                return;
            }
        }
        else
        {
            if (outbound && ifIdx == tunIf)
            {
                var owner = view.SrcPort == 0 ? null : ProcessOwner.PathFor(view.Protocol, view.Src, view.SrcPort);
                if (SplitRules.WantTunnel(selection, owner, selfExe, openVpnExe))
                {
                    Send(packet, (uint)len, addr);
                    return;
                }
                var rewritten = Ipv4Packet.Rewrite(span, physBe, null);
                if (rewritten == null) { Send(packet, (uint)len, addr); return; }
                _flows.Remember(view.Protocol, view.Src, view.SrcPort, view.Dst, view.DstPort, physBe, now, 120_000);
                DivertAddress.SetIfIdx(addr, physIf);
                DivertAddress.SetOutbound(addr, true);
                Send(rewritten, (uint)rewritten.Length, addr);
                return;
            }
            if (!outbound && ifIdx == physIf && view.Dst == physBe &&
                _flows.TryOriginalSrc(view.Protocol, view.Src, view.SrcPort, view.Dst, view.DstPort, now, out var original))
            {
                var rewritten = Ipv4Packet.Rewrite(span, null, original);
                if (rewritten == null) { Send(packet, (uint)len, addr); return; }
                DivertAddress.SetIfIdx(addr, tunIf);
                DivertAddress.SetOutbound(addr, false);
                Send(rewritten, (uint)rewritten.Length, addr);
                return;
            }
        }
        Send(packet, (uint)len, addr);
    }

    void Send(byte[] packet, uint len, byte[] addr)
    {
        WinDivertHelperCalcChecksums(packet, len, addr, 0);
        lock (_gate)
        {
            if (_handle == IntPtr.Zero || _handle == new IntPtr(-1)) return;
            WinDivertSend(_handle, packet, len, out _, addr);
        }
    }

    public void Dispose()
    {
        _stop = true;
        var handle = _handle;
        _handle = new IntPtr(-1);
        if (handle != IntPtr.Zero && handle != new IntPtr(-1)) WinDivertClose(handle);
        _thread?.Join(1500);
    }
}
