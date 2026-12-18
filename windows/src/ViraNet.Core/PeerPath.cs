namespace ViraNet;

/// <summary>
/// Path and thumbprint helpers for the Windows tunnel pipe identity check. No cryptography here:
/// the Windows client compares a pinned Authenticode thumbprint without building a certificate chain.
/// </summary>
public static class PeerPath
{
    /// <summary>SHA-1 thumbprint of the self-signed Authenticode cert CN=ViraNet (public; not a secret).</summary>
    public const string SignedThumbprint = "D5F79091772CC74299BF6F2CCFBF9CB07F52AA97";

    public static string Normalize(string? path)
    {
        if (string.IsNullOrWhiteSpace(path)) return "";
        var text = path.Trim().Replace('/', '\\');
        if (text.StartsWith(@"\\?\UNC\", StringComparison.OrdinalIgnoreCase))
            text = @"\\" + text[8..];
        else if (text.StartsWith(@"\\?\", StringComparison.Ordinal))
            text = text[4..];
        // Collapse on a Windows-shaped path without Path.GetFullPath, so the same result holds on Linux tests.
        if (IsWindowsAbsolute(text) || text.StartsWith(@"\\", StringComparison.Ordinal))
            text = Collapse(text);
        else
        {
            try { text = Path.GetFullPath(text).Replace('/', '\\'); }
            catch (Exception) { }
        }
        if (text.Length > 3) text = text.TrimEnd('\\');
        return text;
    }

    static bool IsWindowsAbsolute(string text) =>
        text.Length >= 3 && char.IsLetter(text[0]) && text[1] == ':' && text[2] == '\\';

    static string Collapse(string text)
    {
        var unc = text.StartsWith(@"\\", StringComparison.Ordinal);
        var parts = text.Split('\\');
        var stack = new List<string>();
        foreach (var part in parts)
        {
            if (part.Length == 0 || part == ".") continue;
            if (part == ".." && stack.Count > 0) { stack.RemoveAt(stack.Count - 1); continue; }
            stack.Add(part);
        }
        if (stack.Count == 0) return unc ? @"\\" : text;
        var joined = string.Join("\\", stack);
        return unc ? "\\\\" + joined : joined;
    }

    public static bool SameFile(string? a, string? b)
    {
        var left = Normalize(a);
        var right = Normalize(b);
        return left.Length > 0 && right.Length > 0 &&
               string.Equals(left, right, StringComparison.OrdinalIgnoreCase);
    }

    /// <summary>True when file is that directory or a file/folder inside it (boundary-safe).</summary>
    public static bool Under(string? file, string? dir)
    {
        var path = Normalize(file);
        var root = Normalize(dir);
        if (path.Length == 0 || root.Length == 0) return false;
        if (string.Equals(path, root, StringComparison.OrdinalIgnoreCase)) return true;
        return path.StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase);
    }

    public static bool ThumbprintEquals(string? actual, string? expected)
    {
        var a = (actual ?? "").Replace(" ", "", StringComparison.Ordinal).Replace(":", "", StringComparison.Ordinal);
        var b = (expected ?? "").Replace(" ", "", StringComparison.Ordinal).Replace(":", "", StringComparison.Ordinal);
        return a.Length == 40 && b.Length == 40 && a.Equals(b, StringComparison.OrdinalIgnoreCase);
    }

    /// <summary>First quoted token, or the text up to the first space, from a service ImagePath / binPath.</summary>
    public static string ExeFromBinPath(string? binPath)
    {
        var text = (binPath ?? "").Trim();
        if (text.Length == 0) return "";
        if (text[0] == '"')
        {
            var end = text.IndexOf('"', 1);
            return end > 1 ? text[1..end] : "";
        }
        var space = text.IndexOf(' ');
        return space < 0 ? text : text[..space];
    }
}
