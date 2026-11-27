using System.Buffers.Binary;

namespace ViraNet;

public enum SplitMode { All, Only, Except }

/// <summary>
/// Which programs use the tunnel. Same three modes as Android 0.7.0.
/// On Windows the "package" is a full exe path. ViraNet itself always stays in the tunnel.
/// </summary>
public static class SplitRules
{
    public const string Title = "برنامه‌های تونل";
    public const string ReconnectHint = "برای اعمال روی همین اتصال، یک بار دوباره وصل شوید.";
    public const string ReconnectAction = "اتصال دوباره";
    public const string SelfReason = "ویرا‌نت همیشه از تونل می‌رود تا حساب، به‌روزرسانی و شهر خروجی قطع نشود.";
    public const string EmptySearch = "برنامه‌ای با این عبارت پیدا نشد.";
    public const string EmptyList = "برنامه‌ای برای انتخاب پیدا نشد.";
    public const string ModeAll = "همه از تونل";
    public const string ModeOnly = "فقط انتخاب‌شده‌ها";
    public const string ModeExcept = "همه به‌جز انتخاب‌شده‌ها";
    public const string ShowSystem = "نمایش برنامه‌های سیستمی";
    public const string Limitation =
        "تقسیم برنامه‌ها روی ویندوز با درایور WinDivert و اجازهٔ مدیر انجام می‌شود. " +
        "برنامه‌ای که مسیرش در لحظهٔ اتصال پیدا نشود، در حالت «فقط انتخاب‌شده‌ها» بیرون تونل می‌ماند و در حالت «به‌جز» داخل تونل. " +
        "ترافیک خیلی کوتاه، بخشی از سرویس‌های ویندوز (مثل svchost) و IPv6 ممکن است دقیق مطابق فهرست نباشد. " +
        "در حالت «همه» و «به‌جز»، IPv6 بسته می‌شود تا از کنار تونل نرود. تغییر فهرست تا اتصال دوباره اعمال نمی‌شود.";

    public sealed record Selection(SplitMode Mode, IReadOnlySet<string> Exes)
    {
        public static Selection All { get; } = new(SplitMode.All, new HashSet<string>(StringComparer.OrdinalIgnoreCase));

        public Selection Normalized()
        {
            var set = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var raw in Exes)
            {
                var n = NormalizeExe(raw);
                if (n.Length > 0) set.Add(n);
            }
            return new Selection(Mode, set);
        }
    }

    public readonly record struct Applied(bool Disallow, IReadOnlySet<string> Exes);

    public sealed record AppEntry(string Name, string Path, bool System, bool Self);

    public static string NormalizeExe(string? path)
    {
        var t = (path ?? "").Trim().Trim('"');
        if (t.StartsWith(@"\\?\", StringComparison.Ordinal)) t = t[4..];
        return t;
    }

    public static bool PathEquals(string? a, string? b) =>
        string.Equals(NormalizeExe(a), NormalizeExe(b), StringComparison.OrdinalIgnoreCase);

    public static SplitMode ModeOf(string? raw) => (raw ?? "").Trim().ToLowerInvariant() switch
    {
        "only" => SplitMode.Only,
        "except" => SplitMode.Except,
        _ => SplitMode.All
    };

    public static string ModeName(SplitMode mode) => mode switch
    {
        SplitMode.Only => "only",
        SplitMode.Except => "except",
        _ => "all"
    };

    public static Applied ApplyTo(Selection selection, string selfExe)
    {
        var n = selection.Normalized();
        var self = NormalizeExe(selfExe);
        var pkgs = new HashSet<string>(n.Exes, StringComparer.OrdinalIgnoreCase);
        return n.Mode switch
        {
            SplitMode.All => new Applied(true, new HashSet<string>(StringComparer.OrdinalIgnoreCase)),
            SplitMode.Only => new Applied(false, Add(pkgs, self)),
            _ => new Applied(true, Remove(pkgs, self))
        };
    }

    static HashSet<string> Add(HashSet<string> pkgs, string self)
    {
        var set = new HashSet<string>(pkgs, StringComparer.OrdinalIgnoreCase);
        if (self.Length > 0) set.Add(self);
        return set;
    }

    static HashSet<string> Remove(HashSet<string> pkgs, string self)
    {
        var set = new HashSet<string>(pkgs, StringComparer.OrdinalIgnoreCase);
        if (self.Length > 0) set.Remove(self);
        return set;
    }

    public static Selection RetainInstalled(Selection selection, IReadOnlySet<string>? installed)
    {
        var n = selection.Normalized();
        if (installed == null) return n;
        var known = new HashSet<string>(installed.Select(NormalizeExe), StringComparer.OrdinalIgnoreCase);
        return new Selection(n.Mode, n.Exes.Where(known.Contains).ToHashSet(StringComparer.OrdinalIgnoreCase));
    }

    public static string Fingerprint(Selection selection, string selfExe)
    {
        var a = ApplyTo(selection, selfExe);
        var kind = a.Disallow ? "d" : "a";
        var names = a.Exes.Select(e => e.ToLowerInvariant()).OrderBy(e => e, StringComparer.Ordinal);
        return kind + ":" + string.Join(",", names);
    }

    public static bool NeedsReconnect(string? applied, Selection selection, string selfExe)
    {
        if (string.IsNullOrEmpty(applied)) return false;
        return applied != Fingerprint(selection, selfExe);
    }

    public static bool ShouldTunnel(Selection selection, string exe, string selfExe)
    {
        var a = ApplyTo(selection, selfExe);
        var hit = a.Exes.Contains(NormalizeExe(exe));
        return a.Disallow ? !hit : hit;
    }

    /// <summary>
    /// Unknown owner: in Only mode leave it on the physical network; otherwise keep it in the tunnel.
    /// OpenVPN's own process is never steered, so its socket to the server cannot loop into the tunnel.
    /// </summary>
    public static bool WantTunnel(Selection selection, string? ownerPath, string selfExe, string? openVpnPath)
    {
        if (!string.IsNullOrEmpty(openVpnPath) && PathEquals(ownerPath, openVpnPath)) return false;
        if (string.IsNullOrEmpty(ownerPath)) return selection.Normalized().Mode != SplitMode.Only;
        return ShouldTunnel(selection, ownerPath, selfExe);
    }

    public static string Summary(Selection selection, string selfExe)
    {
        var self = NormalizeExe(selfExe);
        var others = ApplyTo(selection, selfExe).Exes.Count(e => !PathEquals(e, self));
        return selection.Normalized().Mode switch
        {
            SplitMode.All => "همهٔ برنامه‌ها از تونل می‌روند.",
            SplitMode.Only => others == 0
                ? "فقط خود ویرا‌نت از تونل می‌رود."
                : "فقط " + Fmt.Fa(others) + " برنامه، به‌علاوهٔ خود ویرا‌نت، از تونل می‌روند.",
            _ => others == 0
                ? "همهٔ برنامه‌ها از تونل می‌روند."
                : Fmt.Fa(others) + " برنامه مستقیم می‌روند و بقیه از تونل."
        };
    }

    public static string ModeDetail(SplitMode mode) => mode switch
    {
        SplitMode.All => "پیش‌فرض. مثل قبل، ترافیک همهٔ برنامه‌ها از تونل می‌رود.",
        SplitMode.Only => "فقط برنامه‌های تیک‌خورده از تونل می‌روند و بقیه مستقیم وصل می‌شوند.",
        _ => "برنامه‌های تیک‌خورده مستقیم می‌روند و بقیه از تونل."
    };

    public static string ListHint(SplitMode mode) => mode switch
    {
        SplitMode.All => "تیک‌ها ذخیره می‌شوند. در این حالت روی اتصال اثری ندارند.",
        SplitMode.Only => "تیک یعنی این برنامه از تونل برود.",
        _ => "تیک یعنی این برنامه مستقیم و بدون تونل برود."
    };

    public static bool Shown(AppEntry app, string query, bool showSystem)
    {
        if (app.System && !showSystem && !app.Self) return false;
        var q = query.Trim();
        if (q.Length == 0) return true;
        return app.Name.Contains(q, StringComparison.OrdinalIgnoreCase) ||
               app.Path.Contains(q, StringComparison.OrdinalIgnoreCase);
    }

    public static bool IsSystemPath(string path)
    {
        var n = NormalizeExe(path).Replace('/', '\\');
        return n.Contains(@"\windows\", StringComparison.OrdinalIgnoreCase);
    }
}

/// <summary>WinDivert 2.2 WINDIVERT_ADDRESS layout (80 bytes, MSVC bitfields). Offsets are unit tested.</summary>
/// <summary>
/// Layout of the IP Helper owner-PID tables. The buffer starts with a 4-byte row count,
/// then packed MIB_TCPROW_OWNER_PID (24) or MIB_UDPROW_OWNER_PID (12) rows.
/// </summary>
public static class IpHelperLayout
{
    public const int CountBytes = 4;
    public const int TcpRowBytes = 24;
    public const int UdpRowBytes = 12;

    public static int RowStart(int index, int rowBytes) => CountBytes + index * rowBytes;
}

public static class DivertAddress
{
    public const int Size = 80;
    public const int FlagsOffset = 8;
    public const int IfIdxOffset = 16;
    /// <summary>Layer:8, Event:8, Sniffed:1, then Outbound is bit 17.</summary>
    public const int OutboundBit = 17;

    public static uint IfIdx(ReadOnlySpan<byte> addr) => BinaryPrimitives.ReadUInt32LittleEndian(addr[IfIdxOffset..]);

    public static void SetIfIdx(Span<byte> addr, uint ifIdx) =>
        BinaryPrimitives.WriteUInt32LittleEndian(addr[IfIdxOffset..], ifIdx);

    public static bool Outbound(ReadOnlySpan<byte> addr)
    {
        var flags = BinaryPrimitives.ReadUInt32LittleEndian(addr[FlagsOffset..]);
        return (flags & (1u << OutboundBit)) != 0;
    }

    public static void SetOutbound(Span<byte> addr, bool outbound)
    {
        var flags = BinaryPrimitives.ReadUInt32LittleEndian(addr[FlagsOffset..]);
        var bit = 1u << OutboundBit;
        flags = outbound ? flags | bit : flags & ~bit;
        BinaryPrimitives.WriteUInt32LittleEndian(addr[FlagsOffset..], flags);
    }
}

public static class Ipv4Packet
{
    public readonly record struct View(int HeaderLength, byte Protocol, uint Src, uint Dst, ushort SrcPort, ushort DstPort, bool Fragment);

    public static bool TryParse(ReadOnlySpan<byte> packet, out View view)
    {
        view = default;
        if (packet.Length < 20 || (packet[0] >> 4) != 4) return false;
        var ihl = (packet[0] & 0x0F) * 4;
        if (ihl < 20 || packet.Length < ihl) return false;
        var total = BinaryPrimitives.ReadUInt16BigEndian(packet[2..]);
        if (total < ihl || packet.Length < total) return false;
        var frag = BinaryPrimitives.ReadUInt16BigEndian(packet[6..]);
        var fragment = (frag & 0x1FFF) != 0 || (frag & 0x2000) != 0;
        var proto = packet[9];
        uint src = BinaryPrimitives.ReadUInt32BigEndian(packet[12..]);
        uint dst = BinaryPrimitives.ReadUInt32BigEndian(packet[16..]);
        ushort sp = 0, dp = 0;
        if (!fragment && proto is 6 or 17 && packet.Length >= ihl + 4)
        {
            sp = BinaryPrimitives.ReadUInt16BigEndian(packet[ihl..]);
            dp = BinaryPrimitives.ReadUInt16BigEndian(packet[(ihl + 2)..]);
        }
        view = new View(ihl, proto, src, dst, sp, dp, fragment);
        return true;
    }

    public static byte[]? Rewrite(ReadOnlySpan<byte> packet, uint? newSrc, uint? newDst)
    {
        if (!TryParse(packet, out var view) || view.Fragment) return null;
        var total = BinaryPrimitives.ReadUInt16BigEndian(packet[2..]);
        var copy = packet[..total].ToArray();
        if (newSrc is { } s) BinaryPrimitives.WriteUInt32BigEndian(copy.AsSpan(12), s);
        if (newDst is { } d) BinaryPrimitives.WriteUInt32BigEndian(copy.AsSpan(16), d);
        copy[10] = 0;
        copy[11] = 0;
        var ipSum = OnesComplement(copy.AsSpan(0, view.HeaderLength));
        BinaryPrimitives.WriteUInt16BigEndian(copy.AsSpan(10), ipSum);
        if (view.Protocol is 6 or 17)
        {
            var src = BinaryPrimitives.ReadUInt32BigEndian(copy.AsSpan(12));
            var dst = BinaryPrimitives.ReadUInt32BigEndian(copy.AsSpan(16));
            var l4 = copy.Length - view.HeaderLength;
            var sumOff = view.HeaderLength + (view.Protocol == 6 ? 16 : 6);
            if (sumOff + 2 <= copy.Length)
            {
                copy[sumOff] = 0;
                copy[sumOff + 1] = 0;
                var sum = Pseudo(src, dst, view.Protocol, copy.AsSpan(view.HeaderLength, l4));
                if (view.Protocol == 17 && sum == 0) sum = 0xFFFF;
                BinaryPrimitives.WriteUInt16BigEndian(copy.AsSpan(sumOff), sum);
            }
        }
        return copy;
    }

    public static bool ChecksumOk(ReadOnlySpan<byte> header)
    {
        uint sum = 0;
        for (var i = 0; i + 1 < header.Length; i += 2)
            sum += (uint)((header[i] << 8) | header[i + 1]);
        while ((sum >> 16) != 0) sum = (sum & 0xFFFF) + (sum >> 16);
        return sum == 0xFFFF;
    }

    static ushort OnesComplement(ReadOnlySpan<byte> data)
    {
        uint sum = 0;
        var i = 0;
        for (; i + 1 < data.Length; i += 2)
            sum += (uint)((data[i] << 8) | data[i + 1]);
        if (i < data.Length) sum += (uint)(data[i] << 8);
        while ((sum >> 16) != 0) sum = (sum & 0xFFFF) + (sum >> 16);
        return (ushort)~sum;
    }

    static ushort Pseudo(uint src, uint dst, byte proto, ReadOnlySpan<byte> segment)
    {
        Span<byte> pseudo = stackalloc byte[12];
        BinaryPrimitives.WriteUInt32BigEndian(pseudo, src);
        BinaryPrimitives.WriteUInt32BigEndian(pseudo[4..], dst);
        pseudo[8] = 0;
        pseudo[9] = proto;
        BinaryPrimitives.WriteUInt16BigEndian(pseudo[10..], (ushort)segment.Length);
        uint sum = 0;
        void Add(ReadOnlySpan<byte> data)
        {
            var i = 0;
            for (; i + 1 < data.Length; i += 2)
                sum += (uint)((data[i] << 8) | data[i + 1]);
            if (i < data.Length) sum += (uint)(data[i] << 8);
        }
        Add(pseudo);
        Add(segment);
        while ((sum >> 16) != 0) sum = (sum & 0xFFFF) + (sum >> 16);
        return (ushort)~sum;
    }
}

public sealed class FlowTable
{
    public readonly record struct FlowKey(byte Proto, uint Src, ushort SrcPort, uint Dst, ushort DstPort);
    readonly record struct Entry(uint OriginalSrc, long ExpiresAt);
    readonly Dictionary<FlowKey, Entry> _map = new();

    public FlowKey Remember(byte proto, uint originalSrc, ushort srcPort, uint dst, ushort dstPort, uint natSrc, long nowMs, long ttlMs)
    {
        var key = new FlowKey(proto, dst, dstPort, natSrc, srcPort);
        _map[key] = new Entry(originalSrc, nowMs + ttlMs);
        return key;
    }

    public bool TryOriginalSrc(byte proto, uint src, ushort srcPort, uint dst, ushort dstPort, long nowMs, out uint originalSrc)
    {
        var key = new FlowKey(proto, src, srcPort, dst, dstPort);
        if (_map.TryGetValue(key, out var e) && e.ExpiresAt >= nowMs)
        {
            originalSrc = e.OriginalSrc;
            return true;
        }
        originalSrc = 0;
        if (_map.ContainsKey(key)) _map.Remove(key);
        return false;
    }

    public int Count => _map.Count;
}
