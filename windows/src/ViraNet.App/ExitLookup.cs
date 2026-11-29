using System.Net;
using System.Net.Http;
using System.Net.Sockets;

namespace ViraNet.Desktop;

/// <summary>
/// Where the tunnel comes out: public address, country and city. Same two services as the Android app
/// (ipwho.is, ipapi.co) plus fallbacks, and made for a tunnel that is only just coming up:
///  - IPv4 only: a connection over IPv6 would leave through the physical adapter, outside the tunnel.
///  - No system proxy: a configured proxy would answer with its own address, not the tunnel's.
///  - Retries with growing pauses, because the routes of the tunnel are installed a moment after CONNECTED.
/// </summary>
public static class ExitLookup
{
    public static readonly (string Name, string Url)[] Endpoints =
    {
        ("ipwho.is", "https://ipwho.is/"),
        ("ipapi.co", "https://ipapi.co/json/"),
        ("ipinfo.io", "https://ipinfo.io/json"),
        ("geojs.io", "https://get.geojs.io/v1/ip/geo.json"),
        ("ip.sb", "https://api.ip.sb/geoip"),
        ("ifconfig.co", "https://ifconfig.co/json"),
        ("country.is", "https://api.country.is/")
    };

    static IPAddress? TunnelAddress()
    {
        try { return NetInfo.Named("ViraNet")?.Address; }
        catch (Exception) { return null; }
    }

    /// <summary>Set by CI: connections go out unbound (the old behaviour) to compare.</summary>
    public static bool BindToTunnel { get; set; } = true;

    static readonly int[] Pauses = { 0, 1000, 2000, 3000, 5000, 8000, 12000 };
    static readonly Lazy<HttpClient> Http = new(() =>
    {
        var handler = new SocketsHttpHandler
        {
            UseProxy = false,
            ConnectTimeout = TimeSpan.FromSeconds(5),
            AutomaticDecompression = DecompressionMethods.All,
            ConnectCallback = async (ctx, ct) =>
            {
                var addrs = await Dns.GetHostAddressesAsync(ctx.DnsEndPoint.Host, AddressFamily.InterNetwork, ct);
                var socket = new Socket(AddressFamily.InterNetwork, SocketType.Stream, ProtocolType.Tcp) { NoDelay = true };
                try
                {
                    // Leave through the ViraNet adapter: a socket bound to its address is routed out of that adapter,
                    // never out of the physical one (which would give the PC's own address, not the tunnel's).
                    // With no route yet the connect fails at once and the next round tries again.
                    if (BindToTunnel && TunnelAddress() is { } local) socket.Bind(new IPEndPoint(local, 0));
                    await socket.ConnectAsync(addrs, ctx.DnsEndPoint.Port, ct);
                    return new NetworkStream(socket, true);
                }
                catch { socket.Dispose(); throw; }
            }
        };
        var c = new HttpClient(handler) { Timeout = TimeSpan.FromSeconds(7) };
        c.DefaultRequestHeaders.TryAddWithoutValidation("User-Agent", "viranet");
        c.DefaultRequestHeaders.TryAddWithoutValidation("Accept", "application/json");
        return c;
    });

    /// <summary>One request to one service. Throws on any problem.</summary>
    public static async Task<ExitPlace.Place> OnceAsync((string Name, string Url) ep, CancellationToken ct)
    {
        using var resp = await Http.Value.GetAsync(ep.Url, ct);
        if (!resp.IsSuccessStatusCode) throw new HttpRequestException("HTTP " + (int)resp.StatusCode);
        var text = await resp.Content.ReadAsStringAsync(ct);
        if (text.Length > 20000) throw new InvalidDataException("reply too large");
        return ExitPlace.Parse(text);
    }

    /// <summary>Gap between starting one service and the next within a round (the first answer wins).</summary>
    const int Stagger = 1500;

    /// <summary>
    /// Asks the services one after another, each started <see cref="Stagger"/> ms after the previous without
    /// waiting for it, and takes the first good answer. A service that hangs (ipwho.is did not connect from some
    /// tunnel exits within 5 s) then costs 1.5 s, not its whole timeout. Rounds repeat with growing pauses until an
    /// answer comes or <paramref name="wanted"/> turns false. Every failure goes to <paramref name="log"/> (service,
    /// error type, message), so the connection log shows why a PC cannot see its exit.
    /// </summary>
    public static async Task<ExitPlace.Place?> FindAsync(Func<bool> wanted, Action<string> log, CancellationToken ct, int maxRounds = int.MaxValue)
    {
        for (var round = 0; round < maxRounds; round++)
        {
            var pause = round >= Pauses.Length ? 20000 : Pauses[round];
            if (pause > 0) await Task.Delay(pause, ct);
            if (!wanted() || ct.IsCancellationRequested) return null;
            using var roundCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            var pending = Endpoints.Select((ep, i) => Attempt(ep, i * Stagger, round + 1, wanted, roundCts.Token)).ToList();
            while (pending.Count > 0)
            {
                var done = await Task.WhenAny(pending);
                pending.Remove(done);
                var (name, place, error) = await done;
                if (place is { } p)
                {
                    log("exit lookup: " + name + " ok (try " + (round + 1) + ")");
                    roundCts.Cancel();
                    return p;
                }
                if (error != null) log("exit lookup: " + name + " failed (try " + (round + 1) + ") " + error);
            }
        }
        return null;
    }

    static async Task<(string Name, ExitPlace.Place? Place, string? Error)> Attempt(
        (string Name, string Url) ep, int delayMs, int round, Func<bool> wanted, CancellationToken ct)
    {
        try
        {
            if (delayMs > 0) await Task.Delay(delayMs, ct);
            if (!wanted()) return (ep.Name, null, null);
            return (ep.Name, await OnceAsync(ep, ct), null);
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested) { return (ep.Name, null, null); }
        catch (Exception ex)
        {
            var inner = ex.InnerException == null ? "" : " / " + ex.InnerException.GetType().Name + ": " + ex.InnerException.Message;
            return (ep.Name, null, ex.GetType().Name + ": " + ex.Message + inner);
        }
    }
}
