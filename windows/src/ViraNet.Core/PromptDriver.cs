namespace ViraNet;

/// <summary>Splits a byte-stream-turned-text into lines however the chunks fall: several lines in one read,
/// a line split across reads, CRLF or LF. A partial last line stays pending.</summary>
public sealed class LineSplitter
{
    readonly System.Text.StringBuilder _buffer = new();

    public string Pending => _buffer.ToString();

    public List<string> Feed(ReadOnlySpan<char> chunk)
    {
        var lines = new List<string>();
        foreach (var c in chunk)
        {
            if (c == '\n')
            {
                var line = _buffer.ToString();
                if (line.EndsWith('\r')) line = line[..^1];
                lines.Add(line);
                _buffer.Clear();
            }
            else _buffer.Append(c);
        }
        return lines;
    }

    /// <summary>If the unfinished line is exactly this text (OpenVPN's "ENTER PASSWORD:" has no newline), take it as a line.</summary>
    public bool TakePendingIf(string exact)
    {
        if (_buffer.Length != exact.Length || _buffer.ToString() != exact) return false;
        _buffer.Clear();
        return true;
    }
}

/// <summary>
/// Answers OpenVPN's management password prompts one at a time. Every ">PASSWORD:Need 'X' ..." is queued; only one
/// answer is in flight, and the next is sent only when OpenVPN confirms the previous one with
/// "SUCCESS: 'X' ... entered" (or refuses it with "ERROR:", or the caller reports a timeout). So an 'Auth' prompt,
/// a 'Private Key' prompt, or both, in any order and however the lines arrive, are each answered with the
/// matching username/password for that name. No secret value ever appears in the notes.
///
/// Notes are our own status text. They are never fed to ConnectText.Classify, and their wording avoids its
/// trigger words anyway (0.7.4 logged "asked for the private key password", which the window took for an error).
/// </summary>
public sealed class PromptDriver
{
    public sealed record Step(string? Send = null, string? Note = null, string? Error = null, int Id = 0);

    readonly string _user, _pass, _key;
    readonly Queue<(string Prompt, string Part)> _queue = new();
    (string Prompt, string Part, int Id)? _inflight;
    int _nextId;

    public PromptDriver(string user, string pass, string keyPass) { _user = user; _pass = pass; _key = keyPass; }

    public int InFlightId => _inflight?.Id ?? 0;

    public static string Label(string prompt) => prompt == "Private Key" ? "key-file" : "account login";

    /// <summary>Feed every management line. Returns what to send and what to note, in order.</summary>
    public List<Step> OnLine(string line)
    {
        var steps = new List<Step>();
        var need = Management.PasswordNeed(line);
        if (need != null)
        {
            steps.Add(new Step(Note: "OpenVPN is asking for " + Label(need)));
            if (need == "Private Key" && _key.Length == 0)
            {
                steps.Add(new Step(Error: "private key password missing"));
                return steps;
            }
            if (need == "Auth") { _queue.Enqueue(("Auth", "username")); _queue.Enqueue(("Auth", "password")); }
            else _queue.Enqueue((need, "password"));
            Pump(steps);
            return steps;
        }
        if (_inflight is { } cur)
        {
            if (line.StartsWith("SUCCESS: '" + cur.Prompt + "'", StringComparison.Ordinal) &&
                line.Contains(cur.Part + " entered", StringComparison.Ordinal))
            {
                steps.Add(new Step(Note: Label(cur.Prompt) + ": " + cur.Part + " accepted by OpenVPN"));
                _inflight = null;
                Pump(steps);
            }
            else if (line.StartsWith("ERROR:", StringComparison.Ordinal))
            {
                steps.Add(new Step(Note: "OpenVPN refused " + cur.Part + " for " + Label(cur.Prompt) + ": " + line));
                _inflight = null;
                Pump(steps);
            }
        }
        return steps;
    }

    /// <summary>No confirmation arrived for the answer with this id: note it and move on.</summary>
    public List<Step> OnTimeout(int id)
    {
        var steps = new List<Step>();
        if (_inflight is { } cur && cur.Id == id)
        {
            steps.Add(new Step(Note: "no confirmation for " + cur.Part + " of " + Label(cur.Prompt) + " after 5 s; continuing"));
            _inflight = null;
            Pump(steps);
        }
        return steps;
    }

    void Pump(List<Step> steps)
    {
        if (_inflight != null || _queue.Count == 0) return;
        var (prompt, part) = _queue.Dequeue();
        var command = prompt switch
        {
            "Auth" when part == "username" => Management.Username(_user),
            "Auth" => Management.PasswordAuth(_pass),
            _ => Management.PasswordKey(_key)
        };
        _inflight = (prompt, part, ++_nextId);
        steps.Add(new Step(Send: command, Note: Label(prompt) + ": " + part + " sent (value hidden)", Id: _nextId));
    }
}
