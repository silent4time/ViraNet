using System.IO.Pipes;
using Microsoft.Win32.SafeHandles;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.Cryptography.X509Certificates;
using System.Security.Principal;
using System.Text;

namespace ViraNet.Desktop;

/// <summary>
/// Who is on the other end of the tunnel pipe. App side: see ServerIsOurService (no process handle to the
/// SYSTEM service, no cert chain). Service side: ClientIsOurApp (SYSTEM may open the user's process).
/// </summary>
[SupportedOSPlatform("windows")]
public static class PipePeer
{
    public const string PipeName = "viranet-tunnel";

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetNamedPipeClientProcessId(IntPtr pipe, out uint pid);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetNamedPipeServerProcessId(IntPtr pipe, out uint pid);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool QueryFullProcessImageName(IntPtr process, int flags, StringBuilder name, ref int size);
    [DllImport("kernel32.dll")]
    static extern bool ProcessIdToSessionId(uint pid, out uint session);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")]
    static extern IntPtr LocalFree(IntPtr handle);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern int GetSecurityInfo(IntPtr handle, int objectType, uint securityInfo,
        out IntPtr ownerSid, out IntPtr groupSid, out IntPtr dacl, out IntPtr sacl, out IntPtr descriptor);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr OpenSCManager(string? machine, string? database, uint access);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr OpenService(IntPtr scm, string name, uint access);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool CloseServiceHandle(IntPtr handle);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool QueryServiceStatusEx(IntPtr service, int info, IntPtr buffer, int size, out int needed);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool QueryServiceConfig(IntPtr service, IntPtr buffer, int size, out int needed);

    const uint ScManagerConnect = 0x0001;
    const uint ServiceQueryConfig = 0x0001;
    const uint ServiceQueryStatus = 0x0004;
    const int StatusProcessInfo = 0;
    const int KernelObject = 6;
    const uint OwnerInfo = 0x00000001;

    static string? ImageOf(uint pid)
    {
        var process = OpenProcess(0x1000, false, pid);
        if (process == IntPtr.Zero) return null;
        try
        {
            var buffer = new StringBuilder(1024);
            var size = buffer.Capacity;
            return QueryFullProcessImageName(process, 0, buffer, ref size) ? buffer.ToString() : null;
        }
        finally { CloseHandle(process); }
    }

    static bool TryOwnerIsLocalSystem(SafePipeHandle handle, out bool isSystem, out string why)
    {
        isSystem = false;
        why = "";
        var err = GetSecurityInfo(handle.DangerousGetHandle(), KernelObject, OwnerInfo,
            out var owner, out _, out _, out _, out var descriptor);
        if (err != 0 || owner == IntPtr.Zero)
        {
            why = "unreadable:" + err;
            return false;
        }
        try
        {
            isSystem = new SecurityIdentifier(owner).IsWellKnown(WellKnownSidType.LocalSystemSid);
            why = isSystem ? "system" : "not-system";
            return true;
        }
        catch (ArgumentException ex)
        {
            why = "unreadable:" + ex.GetType().Name;
            return false;
        }
        finally { if (descriptor != IntPtr.Zero) LocalFree(descriptor); }
    }

    static bool OurInstallImage(string? image)
    {
        var exe = Environment.ProcessPath;
        if (PeerPath.SameFile(image, exe)) return true;
        return PeerPath.Under(image, AppPaths.ExeDir) &&
               string.Equals(Path.GetFileName(image), Path.GetFileName(exe ?? "ViraNet.exe"), StringComparison.OrdinalIgnoreCase);
    }

    /// <summary>Authenticode signer thumbprint, read from the PE. Does not build a chain or call WinVerifyTrust.</summary>
    public static string? ThumbprintOf(string? path)
    {
        if (string.IsNullOrWhiteSpace(path) || !File.Exists(path)) return null;
        try
        {
            using var cert = new X509Certificate2(X509Certificate.CreateFromSignedFile(path));
            return cert.Thumbprint;
        }
        catch (Exception) { return null; }
    }

    static bool SignatureMatchesPin(string? peerFile)
    {
        var peer = ThumbprintOf(peerFile);
        var self = ThumbprintOf(Environment.ProcessPath);
        // Production builds are signed. Unsigned pair is allowed only for local development.
        if (self == null && peer == null) return true;
        return PeerPath.ThumbprintEquals(peer, PeerPath.SignedThumbprint) &&
               PeerPath.ThumbprintEquals(self, PeerPath.SignedThumbprint);
    }

    /// <summary>Service side (runs as SYSTEM, so it can open the client process): only our signed ViraNet.exe from this install folder may drive the tunnel.</summary>
    public static bool ClientIsOurApp(NamedPipeServerStream pipe, out string why)
    {
        why = "";
        if (!GetNamedPipeClientProcessId(pipe.SafePipeHandle.DangerousGetHandle(), out var pid)) { why = "client pid error " + Marshal.GetLastWin32Error(); return false; }
        if (ProcessIdToSessionId(pid, out var session) && session == 0) { why = "client pid " + pid + " is in session 0"; return false; }
        var image = ImageOf(pid);
        if (!OurInstallImage(image)) { why = "client pid " + pid + " image " + (image ?? "unreadable") + " is not " + AppPaths.ExeDir + "ViraNet.exe"; return false; }
        if (!SignatureMatchesPin(image)) { why = "client image thumbprint " + (ThumbprintOf(image) ?? "none") + " is not the pinned cert"; return false; }
        why = "client pid " + pid + " session " + session + " ok";
        return true;
    }

    /// <summary>Why ServerIsOurService last returned false: the failing check and the observed values.</summary>
    public static string LastReason { get; private set; } = "";

    /// <summary>Every value the last ServerIsOurService call observed (no secrets), pass or fail.</summary>
    public static string LastDiag { get; private set; } = "";

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetNamedPipeServerSessionId(IntPtr pipe, out uint session);

    /// <summary>
    /// App side. Minimal check that works for a standard (unelevated) user and needs no trusted cert chain:
    ///   1. the pipe server PID (GetNamedPipeServerProcessId, needs no process handle) equals the PID the
    ///      service control manager reports for ViraNetTunnel (QueryServiceStatusEx; the setup grants
    ///      interactive users SERVICE_QUERY_STATUS/QUERY_CONFIG);
    ///   2. ViraNetTunnel runs as LocalSystem (QueryServiceConfig);
    ///   3. the pipe server session (GetNamedPipeServerSessionId) is 0 when readable;
    ///   4. the pipe owner is SYSTEM when the owner is readable.
    /// Only an administrator can register the ViraNetTunnel service, so a PID match means the pipe is ours.
    /// Image path, Authenticode thumbprint and the old OpenProcess-based values are logged only.
    ///
    /// 0.7.2/0.7.3 failed on real PCs because they called ProcessIdToSessionId(servicePid): that opens the
    /// LocalSystem service process, which a standard user (or a UAC-filtered admin) cannot do, so the call
    /// returned FALSE (access denied) and the code treated it as "not session 0" → impostor.
    /// CI ran the app as an elevated administrator, where the call succeeds.
    /// </summary>
    public static bool ServerIsOurService(NamedPipeClientStream pipe)
    {
        LastReason = "";
        var d = new List<string>();
        var h = pipe.SafePipeHandle.DangerousGetHandle();
        bool Fail(string check, string value)
        {
            LastReason = check + ": " + value;
            d.Insert(0, "FAILED " + check);
            LastDiag = string.Join("; ", d);
            return false;
        }

        if (!GetNamedPipeServerProcessId(h, out var pid) || pid == 0)
            return Fail("pipe-server-pid", "GetNamedPipeServerProcessId error " + Marshal.GetLastWin32Error());
        d.Add("pipePid=" + pid);

        // Diagnostic only: what 0.7.2/0.7.3 did (needs a handle to the SYSTEM process).
        d.Add(ProcessIdToSessionId(pid, out var legacySession)
            ? "legacyProcessIdToSessionId=ok(" + legacySession + ")"
            : "legacyProcessIdToSessionId=error " + Marshal.GetLastWin32Error());

        var haveSession = GetNamedPipeServerSessionId(h, out var session);
        d.Add(haveSession ? "pipeSession=" + session : "pipeSession=error " + Marshal.GetLastWin32Error());

        if (!TryReadTunnelService(out var servicePid, out var state, out var binPath, out var account, out var scmWhy))
        {
            d.Add("scm=" + scmWhy);
            return Fail("scm-query", scmWhy);
        }
        d.Add("scmPid=" + servicePid);
        d.Add("scmState=" + state);
        d.Add("account=" + account);
        var exe = PeerPath.ExeFromBinPath(binPath);
        d.Add("image=" + exe);
        d.Add("underInstallDir=" + PeerPath.Under(exe, AppPaths.ExeDir));
        d.Add("thumb=" + (ThumbprintOf(exe) ?? "none"));
        var live = ImageOf(pid);
        d.Add("liveImage=" + (live ?? "n/a"));
        var ownerRead = TryOwnerIsLocalSystem(pipe.SafePipeHandle, out var ownerOk, out var ownerWhy);
        d.Add("pipeOwner=" + ownerWhy);

        if (servicePid == 0 || servicePid != pid)
            return Fail("pid-match", "pipe pid " + pid + " != ViraNetTunnel pid " + servicePid + " (state " + state + ")");
        if (!AccountIsLocalSystem(account))
            return Fail("service-account", "'" + account + "'");
        if (haveSession && session != 0)
            return Fail("pipe-session", session.ToString());
        if (ownerRead && !ownerOk)
            return Fail("pipe-owner", ownerWhy);
        LastDiag = "OK; " + string.Join("; ", d);
        return true;
    }

    static bool AccountIsLocalSystem(string? account)
    {
        var a = (account ?? "").Trim();
        if (a.Length == 0) return true;
        return a.Equals("LocalSystem", StringComparison.OrdinalIgnoreCase) ||
               a.Equals(@"NT AUTHORITY\SYSTEM", StringComparison.OrdinalIgnoreCase) ||
               a.Equals(@".\LocalSystem", StringComparison.OrdinalIgnoreCase) ||
               a.Equals("SYSTEM", StringComparison.OrdinalIgnoreCase);
    }

    static bool TryReadTunnelService(out uint pid, out uint state, out string binPath, out string account, out string why)
    {
        pid = 0;
        state = 0;
        binPath = "";
        account = "";
        why = "";
        var scm = OpenSCManager(null, null, ScManagerConnect);
        if (scm == IntPtr.Zero) { why = "OpenSCManager " + Marshal.GetLastWin32Error(); return false; }
        try
        {
            var service = OpenService(scm, TunnelService.Name, ServiceQueryConfig | ServiceQueryStatus);
            if (service == IntPtr.Zero) { why = "OpenService " + Marshal.GetLastWin32Error(); return false; }
            try
            {
                var statusSize = Marshal.SizeOf<ServiceStatusProcess>();
                var statusBuf = Marshal.AllocHGlobal(statusSize);
                try
                {
                    if (!QueryServiceStatusEx(service, StatusProcessInfo, statusBuf, statusSize, out _))
                    { why = "QueryServiceStatusEx " + Marshal.GetLastWin32Error(); return false; }
                    var st = Marshal.PtrToStructure<ServiceStatusProcess>(statusBuf);
                    pid = st.ProcessId;
                    state = st.CurrentState;
                }
                finally { Marshal.FreeHGlobal(statusBuf); }

                QueryServiceConfig(service, IntPtr.Zero, 0, out var needed);
                if (needed <= 0) { why = "QueryServiceConfig size " + needed + " / " + Marshal.GetLastWin32Error(); return false; }
                var cfgBuf = Marshal.AllocHGlobal(needed);
                try
                {
                    if (!QueryServiceConfig(service, cfgBuf, needed, out _))
                    { why = "QueryServiceConfig " + Marshal.GetLastWin32Error(); return false; }
                    // Pointers inside the same buffer; read them without relying on string marshaling layout.
                    binPath = ReadCfgString(cfgBuf, 16);
                    account = ReadCfgString(cfgBuf, 48);
                    return true;
                }
                finally { Marshal.FreeHGlobal(cfgBuf); }
            }
            finally { CloseServiceHandle(service); }
        }
        finally { CloseServiceHandle(scm); }
    }

    static string ReadCfgString(IntPtr cfg, int pointerOffset)
    {
        var p = Marshal.ReadIntPtr(cfg, pointerOffset);
        return p == IntPtr.Zero ? "" : (Marshal.PtrToStringUni(p) ?? "");
    }

    [StructLayout(LayoutKind.Sequential)]
    struct ServiceStatusProcess
    {
        public uint ServiceType, CurrentState, ControlsAccepted, Win32ExitCode, ServiceSpecificExitCode,
            CheckPoint, WaitHint, ProcessId, ServiceFlags;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct QueryServiceConfigData
    {
        public uint ServiceType, StartType, ErrorControl;
        public string? BinaryPathName;
        public string? LoadOrderGroup;
        public uint TagId;
        public IntPtr Dependencies;
        public string? ServiceStartName;
        public string? DisplayName;
    }
}
