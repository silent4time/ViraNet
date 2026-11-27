using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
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
        var sec = new PipeSecurity();
        var user = WindowsIdentity.GetCurrent().User ?? throw new ProfileException(FailKind.Service);
        sec.AddAccessRule(new PipeAccessRule(user, PipeAccessRights.ReadWrite | PipeAccessRights.CreateNewInstance, AccessControlType.Allow));
        _pipe = NamedPipeServerStreamAcl.Create(name, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 0, 0, sec);
        _process = Launch(name);
        var deadline = DateTime.UtcNow.AddSeconds(90);
        var accepted = false;
        while (DateTime.UtcNow < deadline)
        {
            var wait = _pipe.WaitForConnectionAsync();
            if (!wait.Wait(deadline - DateTime.UtcNow)) break;
            if (PipePeer.IsElevatedCopy(_pipe, Environment.ProcessPath))
            {
                accepted = true;
                break;
            }
            _pipe.Disconnect();
        }
        if (!accepted)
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
            WorkingDirectory = AppPaths.ExeDir,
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

    static class PipePeer
    {
        const uint QueryLimited = 0x1000;
        const uint TokenQuery = 0x0008;
        const int TokenElevationClass = 20;

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool GetNamedPipeClientProcessId(IntPtr pipe, out uint pid);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool QueryFullProcessImageName(IntPtr process, int flags, StringBuilder name, ref int size);

        [DllImport("advapi32.dll", SetLastError = true)]
        static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);

        [StructLayout(LayoutKind.Sequential)]
        struct TokenElevation
        {
            public int IsElevated;
        }

        [DllImport("advapi32.dll", SetLastError = true)]
        static extern bool GetTokenInformation(IntPtr token, int cls, out TokenElevation elevation, int len, out int returned);

        [DllImport("kernel32.dll")]
        static extern bool CloseHandle(IntPtr handle);

        public static bool IsElevatedCopy(NamedPipeServerStream pipe, string? expectedExe)
        {
            if (!GetNamedPipeClientProcessId(pipe.SafePipeHandle.DangerousGetHandle(), out var pid)) return false;
            var process = OpenProcess(QueryLimited, false, pid);
            if (process == IntPtr.Zero) return false;
            try
            {
                var buffer = new StringBuilder(1024);
                var size = buffer.Capacity;
                if (!QueryFullProcessImageName(process, 0, buffer, ref size)) return false;
                if (!string.IsNullOrEmpty(expectedExe) &&
                    !string.Equals(buffer.ToString(), expectedExe, StringComparison.OrdinalIgnoreCase))
                    return false;
                if (!OpenProcessToken(process, TokenQuery, out var token))
                {
                    // A medium-integrity UI often cannot read a high-integrity helper token.
                    // The image-path check above already rejected every other executable.
                    return true;
                }
                try
                {
                    if (!GetTokenInformation(token, TokenElevationClass, out var elevated, Marshal.SizeOf<TokenElevation>(), out _))
                        return true;
                    return elevated.IsElevated != 0;
                }
                finally { CloseHandle(token); }
            }
            finally { CloseHandle(process); }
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
