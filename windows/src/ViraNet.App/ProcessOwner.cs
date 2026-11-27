using System.Buffers.Binary;
using System.Diagnostics;
using System.Runtime.InteropServices;

namespace ViraNet.Desktop;

/// <summary>Maps an IPv4 local port to the owning exe. Short flows can disappear before the table is read.</summary>
public static class ProcessOwner
{
    const int AfInet = 2;
    const int TcpOwnerPidAll = 5;
    const int UdpOwnerPid = 1;

    [DllImport("iphlpapi.dll", SetLastError = true)]
    static extern uint GetExtendedTcpTable(IntPtr table, ref int size, bool order, int af, int tableClass, uint reserved);

    [DllImport("iphlpapi.dll", SetLastError = true)]
    static extern uint GetExtendedUdpTable(IntPtr table, ref int size, bool order, int af, int tableClass, uint reserved);

    public static string? PathFor(byte proto, uint localBe, ushort localPort)
    {
        try
        {
            var pid = proto == 17 ? UdpPid(localBe, localPort) : TcpPid(localBe, localPort);
            if (pid <= 0) return null;
            using var process = Process.GetProcessById(pid);
            return process.MainModule?.FileName;
        }
        catch
        {
            return null;
        }
    }

    static int TcpPid(uint localBe, ushort port)
    {
        var mem = Table(GetExtendedTcpTable, TcpOwnerPidAll);
        if (mem == IntPtr.Zero) return 0;
        try
        {
            var count = Marshal.ReadInt32(mem);
            var row = 24;
            var stride = 24;
            for (var i = 0; i < count; i++)
            {
                var at = mem + row + i * stride;
                var addr = unchecked((uint)Marshal.ReadInt32(at, 4));
                var rawPort = unchecked((uint)Marshal.ReadInt32(at, 8));
                var pid = Marshal.ReadInt32(at, 20);
                if (Port(rawPort) == port && MibToBe(addr) == localBe) return pid;
            }
        }
        finally { Marshal.FreeHGlobal(mem); }
        return 0;
    }

    static int UdpPid(uint localBe, ushort port)
    {
        var mem = Table(GetExtendedUdpTable, UdpOwnerPid);
        if (mem == IntPtr.Zero) return 0;
        try
        {
            var count = Marshal.ReadInt32(mem);
            var row = 8;
            var stride = 12;
            for (var i = 0; i < count; i++)
            {
                var at = mem + row + i * stride;
                var addr = unchecked((uint)Marshal.ReadInt32(at, 0));
                var rawPort = unchecked((uint)Marshal.ReadInt32(at, 4));
                var pid = Marshal.ReadInt32(at, 8);
                if (Port(rawPort) == port && (addr == 0 || MibToBe(addr) == localBe)) return pid;
            }
        }
        finally { Marshal.FreeHGlobal(mem); }
        return 0;
    }

    static IntPtr Table(GetTable get, int cls)
    {
        var size = 0;
        get(IntPtr.Zero, ref size, false, AfInet, cls, 0);
        if (size <= 0) return IntPtr.Zero;
        var mem = Marshal.AllocHGlobal(size);
        var rc = get(mem, ref size, true, AfInet, cls, 0);
        if (rc != 0)
        {
            Marshal.FreeHGlobal(mem);
            return IntPtr.Zero;
        }
        return mem;
    }

    delegate uint GetTable(IntPtr table, ref int size, bool order, int af, int tableClass, uint reserved);

    static ushort Port(uint value)
    {
        var lo = (ushort)(value & 0xFFFF);
        return (ushort)((lo >> 8) | (lo << 8));
    }

    static uint MibToBe(uint mib) => BinaryPrimitives.ReverseEndianness(mib);
}
