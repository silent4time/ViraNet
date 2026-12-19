using System.Net;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace ViraNet;

public sealed record UpdateInfo(long Code, string Name, string Notes, string Url, string Sha256);

public readonly record struct UpdateProgress(long Done, long Total);

public static class UpdateLogic
{
    public const long SnoozeMs = 24L * 3600 * 1000;
    public const long MaxMetaBytes = 64 * 1024;
    public const long MaxFileBytes = 250L * 1024 * 1024;
    /// <summary>Shown when /app/version?platform=windows is missing, 404, or still returns the Android APK payload.</summary>
    public const string MsgNotPublished = "نسخهٔ ویندوز هنوز روی سرور منتشر نشده است. فایل نصب را از پشتیبانی viranet بگیرید.";
    static readonly Regex ShaRe = new("^[0-9a-fA-F]{64}$", RegexOptions.Compiled);

    public static bool IsWindowsOffer(string url, string platform)
    {
        if (platform.Equals("windows", StringComparison.OrdinalIgnoreCase)) return true;
        var u = url.Trim().ToLowerInvariant();
        if (u.Contains(".apk", StringComparison.Ordinal)) return false;
        return u.Contains("windows", StringComparison.Ordinal) || u.EndsWith(".exe", StringComparison.Ordinal) || u.EndsWith(".zip", StringComparison.Ordinal);
    }

    public static bool Snoozed(long now, long version, long snoozeCode, long snoozeUntil) =>
        version > 0 && snoozeCode == version && now < snoozeUntil;

    public static UpdateInfo? ParseNewer(string json, long currentCode)
    {
        using var doc = JsonDocument.Parse(json);
        var o = doc.RootElement;
        long code = 0;
        if (o.TryGetProperty("version_code", out var c) && c.TryGetInt64(out var n)) code = n;
        var info = new UpdateInfo(code, JsonOpt.Str(o, "version_name"), JsonOpt.Str(o, "notes"),
            JsonOpt.Str(o, "url"), JsonOpt.Str(o, "sha256"));
        if (!IsWindowsOffer(info.Url, JsonOpt.Str(o, "platform")))
            throw new InvalidDataException(MsgNotPublished);
        if (!ShaRe.IsMatch(info.Sha256)) throw new InvalidDataException("اطلاعات به‌روزرسانی ناقص است");
        return info.Code > currentCode ? info : null;
    }

    /// <summary>The admin update note. Blank when the panel saved nothing.</summary>
    public static string ReleaseNotes(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            return JsonOpt.Str(doc.RootElement, "notes").Trim();
        }
        catch (Exception)
        {
            return "";
        }
    }

    public static Uri RequireSameHost(Uri backend, string raw, string pathNeed)
    {
        var baseUrl = new Uri(backend.ToString().TrimEnd('/') + "/");
        Uri abs;
        if (raw.StartsWith("https://", StringComparison.OrdinalIgnoreCase) ||
            raw.StartsWith("http://", StringComparison.OrdinalIgnoreCase))
            abs = new Uri(raw);
        else
            abs = new Uri(baseUrl, raw);
        if (!string.IsNullOrEmpty(abs.UserInfo)) throw new InvalidDataException("آدرس دانلود نامعتبر است");
        var upgrade = baseUrl.Scheme == "http" && abs.Scheme == "https";
        if (!abs.Host.Equals(baseUrl.Host, StringComparison.OrdinalIgnoreCase) ||
            !(abs.Scheme.Equals(baseUrl.Scheme, StringComparison.OrdinalIgnoreCase) || upgrade))
            throw new InvalidDataException("آدرس دانلود نامعتبر است");
        var port = abs.IsDefaultPort ? (abs.Scheme == "https" ? 443 : 80) : abs.Port;
        var bport = baseUrl.IsDefaultPort ? (baseUrl.Scheme == "https" ? 443 : 80) : baseUrl.Port;
        if (port != bport && !(upgrade && port == 443)) throw new InvalidDataException("آدرس دانلود نامعتبر است");
        var path = abs.AbsolutePath ?? "";
        var low = path.ToLowerInvariant();
        var basePath = baseUrl.AbsolutePath.TrimEnd('/');
        if (pathNeed == "/app/version")
        {
            if (path.TrimEnd('/') != basePath + "/app/version") throw new InvalidDataException("آدرس دانلود نامعتبر است");
        }
        else if (!path.StartsWith(basePath + "/download/", StringComparison.Ordinal))
        {
            throw new InvalidDataException("آدرس دانلود نامعتبر است");
        }
        if (low.Contains("..", StringComparison.Ordinal) || low.Contains("%2e", StringComparison.Ordinal) ||
            low.Contains('\\') || low.Contains("%5c", StringComparison.Ordinal))
            throw new InvalidDataException("آدرس دانلود نامعتبر است");
        return abs;
    }

    public static bool ShaEquals(string actualHex, string expectedHex) =>
        actualHex.Equals(expectedHex, StringComparison.OrdinalIgnoreCase);

    public static string Sha256File(string path)
    {
        using var sha = SHA256.Create();
        using var input = File.OpenRead(path);
        return Convert.ToHexString(sha.ComputeHash(input)).ToLowerInvariant();
    }

    /// <summary>A cut download of this exact version is still on disk and can be continued.</summary>
    public static bool HasPartial(string destPath, UpdateInfo info)
    {
        var saved = ReadSaved(destPath, info);
        return saved is { Complete: false, Length: > 0 };
    }

    /// <summary>The whole file is on disk and its SHA-256 matches. Hashes the file, so call it once per check.</summary>
    public static bool IsReady(string destPath, UpdateInfo info)
    {
        var saved = ReadSaved(destPath, info);
        if (saved is not { Complete: true, Length: > 0 }) return false;
        try { return ShaEquals(Sha256File(destPath), info.Sha256); }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }

    readonly record struct SavedFile(bool Complete, long Length);

    static SavedFile? ReadSaved(string destPath, UpdateInfo info)
    {
        var meta = destPath + ".meta";
        if (!File.Exists(meta) || !File.Exists(destPath)) return null;
        string text;
        try { text = File.ReadAllText(meta); }
        catch (IOException) { return null; }
        catch (UnauthorizedAccessException) { return null; }
        var parts = text.Split('\n');
        if (parts.Length < 3 || !long.TryParse(parts[0], out var code) || code != info.Code) return null;
        if (!parts[1].Equals(info.Sha256, StringComparison.OrdinalIgnoreCase)) return null;
        long length;
        try { length = new FileInfo(destPath).Length; }
        catch (IOException) { return null; }
        return new SavedFile(parts[2].Trim() == "1", length);
    }

    public static async Task DownloadAsync(HttpMessageHandler handler, Uri backend, UpdateInfo info, string destPath,
        IProgress<UpdateProgress>? progress, CancellationToken ct)
    {
        if (!ShaRe.IsMatch(info.Sha256)) throw new InvalidDataException("اطلاعات به‌روزرسانی ناقص است");
        Directory.CreateDirectory(Path.GetDirectoryName(destPath)!);
        var metaPath = destPath + ".meta";
        var start = 0L;
        if (File.Exists(metaPath) && File.Exists(destPath))
        {
            var parts = File.ReadAllText(metaPath).Split('\n');
            if (parts.Length >= 3 && long.TryParse(parts[0], out var code) && code == info.Code &&
                parts[1].Equals(info.Sha256, StringComparison.OrdinalIgnoreCase))
            {
                if (parts[2].Trim() == "1")
                {
                    if (ShaEquals(Sha256File(destPath), info.Sha256))
                    {
                        progress?.Report(new UpdateProgress(new FileInfo(destPath).Length, new FileInfo(destPath).Length));
                        return;
                    }
                    File.Delete(destPath);
                }
                else
                {
                    start = new FileInfo(destPath).Length;
                }
            }
            else
            {
                File.Delete(destPath);
                File.Delete(metaPath);
            }
        }
        WriteMeta(metaPath, info, false);
        using var http = new HttpClient(handler, disposeHandler: false) { Timeout = TimeSpan.FromMinutes(5) };
        var current = RequireSameHost(backend, info.Url, "/download/");
        for (var redirects = 0; redirects <= 3; redirects++)
        {
            using var req = new HttpRequestMessage(HttpMethod.Get, current);
            if (start > 0) req.Headers.TryAddWithoutValidation("Range", "bytes=" + start + "-");
            using var resp = await http.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, ct).ConfigureAwait(false);
            if ((int)resp.StatusCode is >= 300 and <= 399)
            {
                var loc = resp.Headers.Location?.ToString() ?? throw new InvalidDataException("دانلود ناموفق بود");
                if (!loc.StartsWith("http", StringComparison.OrdinalIgnoreCase) && !loc.StartsWith('/'))
                    loc = new Uri(current, loc).ToString();
                current = RequireSameHost(backend, loc, "/download/");
                continue;
            }
            if (resp.StatusCode == HttpStatusCode.RequestedRangeNotSatisfiable)
            {
                if (File.Exists(destPath) && ShaEquals(Sha256File(destPath), info.Sha256))
                {
                    WriteMeta(metaPath, info, true);
                    return;
                }
                throw new InvalidDataException("دانلود ناقص ماند؛ دوباره تلاش کنید");
            }
            if (resp.StatusCode != HttpStatusCode.OK && resp.StatusCode != HttpStatusCode.PartialContent)
                throw new InvalidDataException("دانلود ناموفق بود (" + (int)resp.StatusCode + ")");
            var append = resp.StatusCode == HttpStatusCode.PartialContent && start > 0;
            if (!append && File.Exists(destPath)) File.Delete(destPath);
            await using (var input = await resp.Content.ReadAsStreamAsync(ct).ConfigureAwait(false))
            await using (var output = new FileStream(destPath, append ? FileMode.Append : FileMode.Create, FileAccess.Write, FileShare.None))
            {
                var buf = new byte[65536];
                var done = append ? start : 0L;
                long total = -1;
                var range = resp.Content.Headers.ContentRange;
                if (range?.Length is > 0) total = range.Length.Value;
                else if (resp.Content.Headers.ContentLength is { } len) total = append ? start + len : len;
                var reported = done;
                progress?.Report(new UpdateProgress(done, total));
                while (true)
                {
                    var n = await input.ReadAsync(buf, ct).ConfigureAwait(false);
                    if (n == 0) break;
                    done += n;
                    if (done > MaxFileBytes) throw new InvalidDataException("فایل به‌روزرسانی بیش از حد بزرگ است");
                    await output.WriteAsync(buf.AsMemory(0, n), ct).ConfigureAwait(false);
                    if (done - reported >= 64 * 1024)
                    {
                        reported = done;
                        progress?.Report(new UpdateProgress(done, total));
                    }
                }
                progress?.Report(new UpdateProgress(done, total > 0 ? total : done));
            }
            if (!ShaEquals(Sha256File(destPath), info.Sha256))
            {
                File.Delete(destPath);
                File.Delete(metaPath);
                throw new InvalidDataException("فایل دانلودشده سالم نیست");
            }
            WriteMeta(metaPath, info, true);
            return;
        }
        throw new InvalidDataException("دانلود ناموفق بود");
    }

    static void WriteMeta(string path, UpdateInfo info, bool complete) =>
        File.WriteAllText(path, info.Code + "\n" + info.Sha256 + "\n" + (complete ? "1" : "0") + "\n");
}
