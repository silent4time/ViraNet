using System.IO.Pipes;
using System.ServiceProcess;
using System.Text;
using System.Text.Json;

namespace ViraNet.Desktop;

/// <summary>
/// App side of the tunnel service pipe. One connection is kept for the app's lifetime, so connecting again or
/// switching servers is just another command: no new process and no UAC prompt.
/// </summary>
public sealed class ServiceClient : IDisposable
{
    static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };
    public const string MsgNotInstalled = "سرویس تونل ViraNet روی این رایانه نصب نیست. برنامه را با فایل نصب ViraNet دوباره نصب کنید.";
    public const string MsgNotRunning = "سرویس تونل ViraNet اجرا نمی‌شود. رایانه را یک بار راه‌اندازی دوباره کنید یا برنامه را دوباره نصب کنید.";

    public const string MsgImpostor = "برنامهٔ دیگری به‌جای سرویس تونل پاسخ داد؛ اتصال انجام نشد.";
    /// <summary>Values from the last successful identity check (for the connection log).</summary>
    public static string LastIdentity { get; private set; } = "";

    readonly object _gate = new();
    NamedPipeClientStream? _pipe;
    StreamWriter? _writer;
    public event Action<TunnelEvent>? Event;

    public void Send(TunnelCommand command)
    {
        lock (_gate)
        {
            for (var attempt = 0; attempt < 2; attempt++)
            {
                EnsureConnected();
                try
                {
                    _writer!.WriteLine(JsonSerializer.Serialize(command, Json));
                    return;
                }
                catch (IOException)
                {
                    Drop();
                }
            }
            throw new ProfileException(FailKind.Service, MsgNotRunning);
        }
    }

    void EnsureConnected()
    {
        if (_pipe is { IsConnected: true }) return;
        Drop();
        StartServiceIfStopped();
        var pipe = new NamedPipeClientStream(".", PipePeer.PipeName, PipeDirection.InOut, PipeOptions.Asynchronous);
        try
        {
            pipe.Connect(8000);
        }
        catch (Exception ex) when (ex is System.TimeoutException or IOException)
        {
            pipe.Dispose();
            throw new ProfileException(FailKind.Service, MsgNotRunning);
        }
        catch (UnauthorizedAccessException)
        {
            pipe.Dispose();
            throw new ProfileException(FailKind.Service, "این حساب ویندوز اجازهٔ استفاده از سرویس تونل ViraNet را ندارد (فقط کاربر واردشده به همین رایانه).");
        }
        if (!PipePeer.ServerIsOurService(pipe))
        {
            pipe.Dispose();
            throw new ProfileException(FailKind.Service, MsgImpostor + "\n" + "identity check " + PipePeer.LastReason + "\n" + PipePeer.LastDiag);
        }
        LastIdentity = PipePeer.LastDiag;
        var reader = new StreamReader(pipe, Encoding.UTF8, false, 1024, leaveOpen: true);
        if (reader.ReadLine() == null)
        {
            pipe.Dispose();
            throw new ProfileException(FailKind.Service, MsgNotRunning);
        }
        _pipe = pipe;
        _writer = new StreamWriter(pipe, new UTF8Encoding(false), 1024, leaveOpen: true) { AutoFlush = true };
        var thread = new Thread(() => Read(reader, pipe)) { IsBackground = true, Name = "viranet-service-pipe" };
        thread.Start();
    }

    static void StartServiceIfStopped()
    {
        try
        {
            using var sc = new ServiceController(TunnelService.Name);
            var status = sc.Status;
            if (status is ServiceControllerStatus.Stopped or ServiceControllerStatus.StopPending)
            {
                // The setup lets the interactive user start (not stop or change) this one service.
                sc.Start();
                sc.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(15));
            }
        }
        catch (InvalidOperationException ex) when (ex.InnerException is System.ComponentModel.Win32Exception { NativeErrorCode: 1060 })
        {
            throw new ProfileException(FailKind.Service, MsgNotInstalled);
        }
        catch (Exception) { }
    }

    void Read(StreamReader reader, NamedPipeClientStream pipe)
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
        catch (Exception) { }
        lock (_gate)
        {
            if (_pipe == pipe) Drop();
        }
        Event?.Invoke(new TunnelEvent { Ev = "closed" });
    }

    public void Disconnect(int seq)
    {
        try { Send(new TunnelCommand { Cmd = "disconnect", Seq = seq }); }
        catch (Exception) { }
    }

    void Drop()
    {
        try { _pipe?.Dispose(); } catch (Exception) { }
        _pipe = null;
        _writer = null;
    }

    public void Dispose()
    {
        lock (_gate) Drop();
    }
}
