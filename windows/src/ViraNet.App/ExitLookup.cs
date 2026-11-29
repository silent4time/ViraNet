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

    /// <summary>
    /// Tries the services in order, round after round, until one answers or <paramref name="wanted"/> turns false.
    /// Every failure is reported through <paramref name="log"/> (service, error type, message) so the connection log
    /// shows why a PC cannot see its exit.
    /// </summary>
    public static async Task<ExitPlace.Place?> FindAsync(Func<bool> wanted, Action<string> log, CancellationToken ct, int maxRounds = int.MaxValue)
    {
        for (var round = 0; round < maxRounds; round++)
        {
            var pause = Pauses[Math.Min(round, Pauses.Length - 1)];
            if (round >= Pauses.Length) pause = 20000;
            if (pause > 0) await Task.Delay(pause, ct);
            foreach (var ep in Endpoints)
            {
                if (!wanted() || ct.IsCancellationRequested) return null;
                try
                {
                    var place = await OnceAsync(ep, ct);
                    log("exit lookup: " + ep.Name + " ok (try " + (round + 1) + ")");
                    return place;
                }
                catch (OperationCanceledException) when (ct.IsCancellationRequested) { return null; }
                catch (Exception ex)
                {
                    var inner = ex.InnerException == null ? "" : " / " + ex.InnerException.GetType().Name + ": " + ex.InnerException.Message;
                    log("exit lookup: " + ep.Name + " failed (try " + (round + 1) + ") " + ex.GetType().Name + ": " + ex.Message + inner);
                }
            }
        }
        return null;
    }
}
