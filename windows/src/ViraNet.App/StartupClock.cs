using System.Diagnostics;

namespace ViraNet.Desktop;

/// <summary>
/// Startup timing. Times are milliseconds since the process was created, so they include the runtime loading and
/// any antivirus scan of the files. "ViraNet.exe --startup-time &lt;file&gt;" (CI) writes them and exits.
/// </summary>
public static class StartupClock
{
    static readonly List<string> Marks = new();
    static readonly DateTime Began = Process.GetCurrentProcess().StartTime.ToUniversalTime();
    public static string? ReportFile { get; set; }

    public static void Mark(string what)
    {
        var ms = (long)(DateTime.UtcNow - Began).TotalMilliseconds;
        lock (Marks) Marks.Add(ms + " ms  " + what);
    }

    public static void Finish()
    {
        if (ReportFile == null) return;
        try { lock (Marks) File.WriteAllLines(ReportFile, Marks); } catch (Exception) { }
        Environment.Exit(0);
    }
}
