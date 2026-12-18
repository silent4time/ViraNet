namespace ViraNet;

/// <summary>Right-to-left helpers for mixed Persian/Latin text (connection log, failure detail).</summary>
public static class Bidi
{
    public const char Rle = '\u202B', Pdf = '\u202C';

    /// <summary>True when the text has a Hebrew/Arabic-script letter (Persian included).</summary>
    public static bool HasRtl(string? text)
    {
        if (string.IsNullOrEmpty(text)) return false;
        foreach (var c in text)
            if ((c >= '\u0590' && c <= '\u08FF') || (c >= '\uFB1D' && c <= '\uFDFF') || (c >= '\uFE70' && c <= '\uFEFF'))
                return true;
        return false;
    }

    /// <summary>
    /// For a left-to-right log view: wraps a line that contains Persian in a right-to-left embedding, so a Latin
    /// word such as "ViraNet" keeps its place in the Persian sentence. Latin-only lines are returned unchanged.
    /// </summary>
    public static string EmbedRtl(string line) =>
        HasRtl(line) && !line.StartsWith(Rle) ? Rle + line + Pdf : line;
}
