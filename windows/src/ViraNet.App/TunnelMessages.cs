namespace ViraNet.Desktop;

public sealed class TunnelCommand
{
    public string Cmd { get; set; } = "";
    /// <summary>Number of the app's connect attempt; events carry it so late events of a replaced tunnel are ignored.</summary>
    public int Seq { get; set; }
    public string Profile { get; set; } = "";
    public string User { get; set; } = "";
    public string Pass { get; set; } = "";
    public string KeyPass { get; set; } = "";
    public string Mode { get; set; } = "all";
    public List<string> Exes { get; set; } = new();
    public string ServerHost { get; set; } = "";
    public int ServerPort { get; set; }
    public string SelfExe { get; set; } = "";
}

public sealed class TunnelEvent
{
    public string Ev { get; set; } = "";
    public int Seq { get; set; }
    public string State { get; set; } = "";
    public string Detail { get; set; } = "";
    public string Line { get; set; } = "";
    public long In { get; set; }
    public long Out { get; set; }
    public string Kind { get; set; } = "";
    public string Message { get; set; } = "";
}
