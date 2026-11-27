using System.Diagnostics;
using System.IO.Pipes;
using System.Security.Principal;
using System.Text;
using System.Text.Json;

namespace ViraNet.Desktop;

public sealed class HelperClient : IDisposable
{
    static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };
    readonly object _write = new();
    NamedPipeServerStream? _pipe;
    StreamWriter? _writer;
    Process? _process;
    public event Action<TunnelEvent>? Event;

    public void Start(TunnelCommand command)
    {
        Stop();
        var name = "viranet-" + Guid.NewGuid().ToString("N");
        _pipe = new NamedPipeServerStream(name, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous);
        var wait = _pipe.WaitForConnectionAsync();
        _process = Launch(name);
        if (!wait.Wait(TimeSpan.FromSeconds(90)))
        {
            Stop();
            throw new ProfileException(FailKind.Permission);
        }
        _writer = new StreamWriter(_pipe, new UTF8Encoding(false), 1024, leaveOpen: true) { AutoFlush = true };
        var reader = new StreamReader(_pipe, Encoding.UTF8, false, 1024, leaveOpen: true);
        var ready = reader.ReadLine();
        if (ready == null) throw new ProfileException(FailKind.Service, "سرویس کمکی بسته شد");
        var thread = new Thread(() => Read(reader)) { IsBackground = true, Name = "viranet-pipe" };
        thread.Start();
        lock (_write) _writer.WriteLine(JsonSerializer.Serialize(command, Json));
    }

    public void Disconnect()
    {
        try
        {
            lock (_write) _writer?.WriteLine("{\"cmd\":\"disconnect\"}");
        }
        catch (IOException) { }
        try { _pipe?.Dispose(); } catch (Exception) { }
        _pipe = null;
        _writer = null;
        try
        {
            if (_process is { HasExited: false }) _process.WaitForExit(4000);
        }
        catch (Exception) { }
        try { _process?.Kill(true); } catch (Exception) { }
        _process = null;
    }

    void Read(StreamReader reader)
    {
        try
        {
            string? line;
            while ((line = reader.ReadLine()) != null)
            {
                try
                {
                    var ev = JsonSerializer.Deserialize<TunnelEvent>(line, Json);
                    if (ev != null) Event?.Invoke(ev);
                }
                catch (JsonException) { }
            }
        }
        catch (IOException) { }
        Event?.Invoke(new TunnelEvent { Ev = "closed" });
    }

    static Process Launch(string pipe)
    {
        var exe = Environment.ProcessPath ?? throw new ProfileException(FailKind.Service);
        var elevated = IsAdmin();
        var psi = new ProcessStartInfo(exe, "--helper --pipe " + pipe)
        {
            UseShellExecute = true,
            WindowStyle = ProcessWindowStyle.Hidden,
            Verb = elevated ? "" : "runas"
        };
        try
        {
            return Process.Start(psi) ?? throw new ProfileException(FailKind.Permission);
        }
        catch (System.ComponentModel.Win32Exception)
        {
            throw new ProfileException(FailKind.Permission);
        }
    }

    static bool IsAdmin()
    {
        using var id = WindowsIdentity.GetCurrent();
        return new WindowsPrincipal(id).IsInRole(WindowsBuiltInRole.Administrator);
    }

    void Stop()
    {
        try { _process?.Kill(true); } catch (Exception) { }
        try { _pipe?.Dispose(); } catch (Exception) { }
        _process = null;
        _pipe = null;
        _writer = null;
    }

    public void Dispose() => Stop();
}
