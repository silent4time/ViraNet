using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;

namespace ViraNet.Desktop;

public sealed class OpenVpnSession : IDisposable
{
    public event Action<string, string>? StateChanged;
    public event Action<long, long>? Bytes;
    public event Action<string>? LogLine;
    public event Action? Exited;
    /// <summary>Every management line as received (diagnostics; OpenVPN never echoes secrets there).</summary>
    public event Action<string>? Raw;

    Process? _process;
    IntPtr _job;
    TcpClient? _tcp;
    StreamWriter? _writer;
    readonly object _write = new();
    string? _profilePath;
    string? _passPath;
    int _port;
    volatile bool _stopping;

    public void Start(string profile, string user, string pass, string keyPass)
    {
        var exe = AppPaths.OpenVpnExe;
        if (!File.Exists(exe))
            throw new ProfileException(FailKind.Service, "openvpn.exe در پوشهٔ vpn کنار برنامه نیست");
        var dir = Path.Combine(AppPaths.ProgramData, "run");
        Directory.CreateDirectory(dir);
        TryDelete(Path.Combine(dir, "session.ovpn"));
        TryDelete(Path.Combine(dir, "mgmt.pass"));
        _profilePath = Path.Combine(dir, "session.ovpn");
        _passPath = Path.Combine(dir, "mgmt.pass");
        var mgmt = Convert.ToHexString(RandomNumberGenerator.GetBytes(16));
        WritePrivate(_profilePath, profile);
        WritePrivate(_passPath, mgmt);
        ProtectDirectory(dir);
        _port = FreePort();
        var psi = new ProcessStartInfo(exe)
        {
            WorkingDirectory = AppPaths.VpnDir,
            UseShellExecute = false,
            CreateNoWindow = true,
            // Option errors and early failures are only printed to stdout, before the management interface exists.
            // No console input: a prompt that slipped past the management interface must fail, not hang silently.
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = new UTF8Encoding(false),
            StandardErrorEncoding = new UTF8Encoding(false)
        };
        psi.ArgumentList.Add("--config");
        psi.ArgumentList.Add(_profilePath);
        psi.ArgumentList.Add("--management");
        psi.ArgumentList.Add("127.0.0.1");
        psi.ArgumentList.Add(_port.ToString());
        psi.ArgumentList.Add(_passPath);
        foreach (var arg in new[] { "--management-query-passwords", "--management-hold", "--management-signal" })
            psi.ArgumentList.Add(arg);
        psi.ArgumentList.Add("--auth-retry");
        psi.ArgumentList.Add("nointeract");
        psi.ArgumentList.Add("--connect-retry-max");
        psi.ArgumentList.Add("2");
        psi.ArgumentList.Add("--windows-driver");
        psi.ArgumentList.Add("wintun");
        psi.ArgumentList.Add("--dev-node");
        psi.ArgumentList.Add("ViraNet");
        psi.ArgumentList.Add("--verb");
        psi.ArgumentList.Add("3");
        _process = Process.Start(psi) ?? throw new ProfileException(FailKind.Service);
        BindJob(_process);
        try { _process.StandardInput.Close(); } catch (Exception) { }
        _process.OutputDataReceived += (_, e) => Output(e.Data);
        _process.ErrorDataReceived += (_, e) => Output(e.Data);
        _process.BeginOutputReadLine();
        _process.BeginErrorReadLine();
        _tcp = new TcpClient();
        var connected = false;
        for (var i = 0; i < 50 && !_stopping; i++)
        {
            try
            {
                _tcp.Connect(IPAddress.Loopback, _port);
                connected = true;
                break;
            }
            catch (SocketException)
            {
                if (_process.HasExited)
                {
                    _process.WaitForExit();
                    throw new ProfileException(FailKind.Service, "OpenVPN بلافاصله بسته شد: " + LastLines());
                }
                Thread.Sleep(100);
            }
        }
        if (!connected) throw new ProfileException(FailKind.Service, "رابط مدیریت OpenVPN باز نشد");
        var stream = _tcp.GetStream();
        _writer = new StreamWriter(stream, new UTF8Encoding(false)) { AutoFlush = true, NewLine = "\n" };
        var reader = new StreamReader(stream, Encoding.UTF8);
        // Everything after connecting follows OpenVPN's prompts, in the order the OpenVPN GUI uses: answer
        // "ENTER PASSWORD:", then turn on state/bytecount, and release the hold only once ">HOLD:" has been
        // printed. A "hold release" sent earlier is consumed before OpenVPN starts waiting and it then waits forever.
        var thread = new Thread(() => Read(reader, mgmt, user, pass, keyPass)) { IsBackground = true, Name = "viranet-mgmt" };
        thread.Start();
    }

    readonly Queue<string> _tail = new();

    void Output(string? line)
    {
        if (string.IsNullOrWhiteSpace(line)) return;
        // openvpn prefixes a timestamp; the app adds its own.
        var text = System.Text.RegularExpressions.Regex.Replace(line, @"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ", "");
        lock (_tail)
        {
            _tail.Enqueue(text);
            while (_tail.Count > 8) _tail.Dequeue();
        }
        LogLine?.Invoke(text);
    }

    public string LastLines()
    {
        lock (_tail) return string.Join(" | ", _tail.Where(l => !l.StartsWith("MANAGEMENT:", StringComparison.Ordinal)).TakeLast(4));
    }

    /// <summary>Reads the first management output up to the password prompt (which has no newline) or a full line.</summary>
    static string FirstOutput(StreamReader reader)
    {
        var sb = new StringBuilder();
        int c;
        while ((c = reader.Read()) >= 0)
        {
            if (c == '\n') break;
            if (c != '\r') sb.Append((char)c);
            if (sb.ToString() == "ENTER PASSWORD:") break;
        }
        return sb.ToString();
    }

    void Send(params string[] lines)
    {
        lock (_write)
        {
            if (_writer == null) return;
            foreach (var l in lines) _writer.WriteLine(l);
        }
    }

    string? _authPending;
    int _authGen;
    System.Threading.Timer? _authTimer;

    void SendAuthPassword(int gen)
    {
        lock (_write)
        {
            if (gen != _authGen || _authPending == null || _writer == null) return;
            var pass = _authPending;
            _authPending = null;
            try { _writer.WriteLine(Management.PasswordAuth(pass)); }
            catch (Exception) { }
        }
    }

    void Read(StreamReader reader, string mgmt, string user, string pass, string keyPass)
    {
        try
        {
            string? line;
            Raw?.Invoke("management reader started");
            var first = FirstOutput(reader);
            var setup = false;
            var authFailed = false;
            void Setup()
            {
                if (setup) return;
                setup = true;
                Send("state on", "bytecount 1");
            }
            if (first == "ENTER PASSWORD:")
                Send(mgmt);
            else
            {
                Raw?.Invoke("mgmt< " + first + " (no password prompt)");
                Setup();
                if (first.StartsWith(">HOLD:", StringComparison.Ordinal)) Send("hold release");
            }
            while ((line = reader.ReadLine()) != null && !_stopping)
            {
                if (!line.StartsWith(">BYTECOUNT:", StringComparison.Ordinal)) Raw?.Invoke("mgmt< " + line);
                if (line.StartsWith("SUCCESS: password is correct", StringComparison.Ordinal) || line.StartsWith(">INFO:", StringComparison.Ordinal))
                    Setup();
                if (line.StartsWith("SUCCESS: 'Auth' username entered", StringComparison.Ordinal))
                    SendAuthPassword(_authGen);
                if (line.StartsWith("ERROR: bad password", StringComparison.Ordinal))
                    LogLine?.Invoke("management password refused");
                if (line.StartsWith(">PASSWORD:Verification Failed", StringComparison.Ordinal))
                    authFailed = true;
                if (line.StartsWith(">HOLD:", StringComparison.Ordinal))
                {
                    Setup();
                    // OpenVPN holds again before every restart (ping-restart, network change). Release those so the
                    // tunnel reconnects by itself, but not after the server refused the account: the app shows that.
                    if (!authFailed) Send("hold release");
                    continue;
                }
                if (Management.TryState(line, out var name, out var detail))
                    StateChanged?.Invoke(name, detail);
                else if (Management.TryByteCount(line, out var inn, out var outb))
                    Bytes?.Invoke(inn, outb);
                else if (Management.PasswordNeed(line) is { } which)
                {
                    LogLine?.Invoke("OpenVPN asked for " + (which == "Auth" ? "username/password" : "the private key password") + "; answered");
                    lock (_write)
                    {
                        if (_writer == null) return;
                        if (which == "Private Key")
                        {
                            if (keyPass.Length == 0)
                            {
                                LogLine?.Invoke("private key password missing");
                                continue;
                            }
                            _writer.WriteLine(Management.PasswordKey(keyPass));
                        }
                        else
                        {
                            // Username first, password only after OpenVPN confirms it (or after 3 s). Writing both
                            // lines at once sometimes left OpenVPN waiting for the password forever after a
                            // server switch (seen in CI: CMD 'username' logged, 'password' never).
                            _writer.WriteLine(Management.Username(user));
                            var gen = ++_authGen;
                            _authPending = pass;
                            _authTimer?.Dispose();
                            _authTimer = new System.Threading.Timer(_ => SendAuthPassword(gen), null, 3000, Timeout.Infinite);
                        }
                    }
                }
                else if (Management.LogText(line) is { } text)
                    LogLine?.Invoke(text);
                else if (line.StartsWith(">", StringComparison.Ordinal) || line.StartsWith("ERROR", StringComparison.Ordinal))
                    LogLine?.Invoke("mgmt " + line);
            }
        }
        catch (IOException) { }
        catch (Exception ex)
        {
            LogLine?.Invoke("management reader: " + ex.Message);
        }
        Raw?.Invoke("management reader ended");
        if (!_stopping) Exited?.Invoke();
    }

    public void Stop()
    {
        _stopping = true;
        try
        {
            lock (_write) _writer?.WriteLine("signal SIGTERM");
        }
        catch (IOException) { }
        try
        {
            if (_process is { HasExited: false } && !_process.WaitForExit(4000))
                _process.Kill(true);
        }
        catch (Exception) { }
        Cleanup();
        if (_job != IntPtr.Zero)
        {
            CloseHandle(_job);
            _job = IntPtr.Zero;
        }
    }

    public void Dispose() => Stop();

    void Cleanup()
    {
        try { _tcp?.Dispose(); } catch (Exception) { }
        TryDelete(_profilePath);
        TryDelete(_passPath);
    }

    static void WritePrivate(string path, string text)
    {
        File.WriteAllText(path, text);
        try
        {
            var sec = new FileSecurity();
            sec.SetAccessRuleProtection(true, false);
            void Allow(SecurityIdentifier sid) =>
                sec.AddAccessRule(new FileSystemAccessRule(sid, FileSystemRights.FullControl, AccessControlType.Allow));
            Allow(new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null));
            Allow(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null));
            if (WindowsIdentity.GetCurrent().User is { } user) Allow(user);
            new FileInfo(path).SetAccessControl(sec);
        }
        catch (Exception) { }
    }

    static void ProtectDirectory(string dir)
    {
        try
        {
            var sec = new DirectorySecurity();
            sec.SetAccessRuleProtection(true, false);
            void Allow(SecurityIdentifier sid) =>
                sec.AddAccessRule(new FileSystemAccessRule(sid, FileSystemRights.FullControl,
                    InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
            Allow(new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null));
            Allow(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null));
            if (WindowsIdentity.GetCurrent().User is { } user) Allow(user);
            new DirectoryInfo(dir).SetAccessControl(sec);
        }
        catch (Exception) { }
    }

    static void TryDelete(string? path)
    {
        try
        {
            if (!string.IsNullOrEmpty(path) && File.Exists(path)) File.Delete(path);
        }
        catch (IOException) { }
    }

    void BindJob(Process process)
    {
        _job = CreateJobObject(IntPtr.Zero, null);
        if (_job == IntPtr.Zero) return;
        var info = new JobLimit { Basic = new BasicLimit { LimitFlags = 0x2000 } };
        var ptr = Marshal.AllocHGlobal(Marshal.SizeOf<JobLimit>());
        try
        {
            Marshal.StructureToPtr(info, ptr, false);
            SetInformationJobObject(_job, 9, ptr, (uint)Marshal.SizeOf<JobLimit>());
            AssignProcessToJobObject(_job, process.Handle);
        }
        finally { Marshal.FreeHGlobal(ptr); }
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr CreateJobObject(IntPtr attrs, string? name);
    [DllImport("kernel32.dll")]
    static extern bool SetInformationJobObject(IntPtr job, int cls, IntPtr info, uint len);
    [DllImport("kernel32.dll")]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);

    [StructLayout(LayoutKind.Sequential)]
    struct BasicLimit
    {
        public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass, SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct JobLimit
    {
        public BasicLimit Basic;
        public ulong R1, R2, R3, R4, R5, R6;
        public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcess, PeakJob;
    }

    static int FreePort()
    {
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        var port = ((IPEndPoint)listener.LocalEndpoint).Port;
        listener.Stop();
        return port;
    }
}
