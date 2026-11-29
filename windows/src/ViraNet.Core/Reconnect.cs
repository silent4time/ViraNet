namespace ViraNet;

/// <summary>
/// After a server switch (or a quick reconnect) the server may still count the old session for a short while and
/// answers "already active". The window waits and tries again by itself instead of showing a dead end.
/// </summary>
public static class Reconnect
{
    /// <summary>Only a session that ended this recently can still be counted by the server.</summary>
    public static readonly TimeSpan AfterStop = TimeSpan.FromMinutes(3);
    /// <summary>Longest time spent retrying one connect request.</summary>
    public static readonly TimeSpan Window = TimeSpan.FromSeconds(150);
    public static readonly TimeSpan Pause = TimeSpan.FromSeconds(5);

    public static bool IsInUse(FailKind kind) => kind is FailKind.Concurrent or FailKind.Rejected;

    public static bool ShouldRetry(FailKind kind, DateTime lastSessionEnd, DateTime firstTry, DateTime now) =>
        IsInUse(kind) && lastSessionEnd != default && now - lastSessionEnd < AfterStop && now - firstTry < Window;

    public static string Note(int tries, TimeSpan waited) =>
        "سرور هنوز اتصال قبلی این اکانت را آزاد نکرده است؛ خودکار دوباره تلاش می‌شود… (تلاش " + Fmt.Fa(tries) + "، " +
        Fmt.Fa((int)waited.TotalSeconds) + " ثانیه)";
}
