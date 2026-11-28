using System.IO.Pipes;
using Microsoft.Win32.SafeHandles;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.Cryptography.X509Certificates;
using System.Security.Principal;
using System.Text;

namespace ViraNet.Desktop;

/// <summary>
/// Who is on the other end of the tunnel pipe. The previous check compared process image paths via
/// OpenProcess+QueryFullProcessImageName, which an unelevated user often cannot do against a LocalSystem
/// service, so a real service looked like an impostor on a normal PC (CI runners are typically elevated).
///
/// The check does not call WinVerifyTrust and does not require the self-signed cert to be in a trust
/// store. It pins the Authenticode thumbprint extracted from the PE, requires the pipe owner and the
/// service account to be LocalSystem, and requires the pipe server PID to be the ViraNetTunnel service
/// whose ImagePath sits in this install folder.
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

    static bool OwnerIsLocalSystem(SafePipeHandle handle)
    {
        var err = GetSecurityInfo(handle.DangerousGetHandle(), KernelObject, OwnerInfo,
            out var owner, out _, out _, out _, out var descriptor);
        if (err != 0 || owner == IntPtr.Zero) return false;
        try
        {
            return new SecurityIdentifier(owner).IsWellKnown(WellKnownSidType.LocalSystemSid);
        }
        catch (ArgumentException) { return false; }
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

    /// <summary>Service side: only our signed ViraNet.exe from this install folder may drive the tunnel.</summary>
    public static bool ClientIsOurApp(NamedPipeServerStream pipe)
    {
        if (!GetNamedPipeClientProcessId(pipe.SafePipeHandle.DangerousGetHandle(), out var pid)) return false;
        if (ProcessIdToSessionId(pid, out var session) && session == 0) return false;
        var image = ImageOf(pid);
        return OurInstallImage(image) && SignatureMatchesPin(image);
    }

    /// <summary>
    /// App side: the pipe must belong to the ViraNetTunnel LocalSystem service, running our signed exe
    /// from this install folder. Does not require the signing cert to be trusted on the machine.
    /// </summary>
    public static bool ServerIsOurService(NamedPipeClientStream pipe)
    {
        if (!GetNamedPipeServerProcessId(pipe.SafePipeHandle.DangerousGetHandle(), out var pid) || pid == 0)
            return false;
        if (!ProcessIdToSessionId(pid, out var session) || session != 0) return false;
        if (!OwnerIsLocalSystem(pipe.SafePipeHandle)) return false;
        if (!TryReadTunnelService(out var servicePid, out var binPath, out var account)) return false;
        if (servicePid == 0 || servicePid != pid) return false;
        if (!AccountIsLocalSystem(account)) return false;
        var exe = PeerPath.ExeFromBinPath(binPath);
        if (!OurInstallImage(exe)) return false;
        // Prefer the path from the service config (readable without opening the SYSTEM process).
        // If OpenProcess happens to work, the live image must be the same file.
        var live = ImageOf(pid);
        if (live != null && !PeerPath.SameFile(live, exe)) return false;
        return SignatureMatchesPin(exe);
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

    static bool TryReadTunnelService(out uint pid, out string binPath, out string account)
    {
        pid = 0;
        binPath = "";
        account = "";
        var scm = OpenSCManager(null, null, ScManagerConnect);
        if (scm == IntPtr.Zero) return false;
        try
        {
            var service = OpenService(scm, TunnelService.Name, ServiceQueryConfig | ServiceQueryStatus);
            if (service == IntPtr.Zero) return false;
            try
            {
                var statusSize = Marshal.SizeOf<ServiceStatusProcess>();
                var statusBuf = Marshal.AllocHGlobal(statusSize);
                try
                {
                    if (!QueryServiceStatusEx(service, StatusProcessInfo, statusBuf, statusSize, out _) )
                        return false;
                    pid = Marshal.PtrToStructure<ServiceStatusProcess>(statusBuf).ProcessId;
                }
                finally { Marshal.FreeHGlobal(statusBuf); }

                QueryServiceConfig(service, IntPtr.Zero, 0, out var needed);
                if (needed <= 0) return false;
                var cfgBuf = Marshal.AllocHGlobal(needed);
                try
                {
                    if (!QueryServiceConfig(service, cfgBuf, needed, out _)) return false;
                    var cfg = Marshal.PtrToStructure<QueryServiceConfigData>(cfgBuf);
                    binPath = cfg.BinaryPathName ?? "";
                    account = cfg.ServiceStartName ?? "";
                    return true;
                }
                finally { Marshal.FreeHGlobal(cfgBuf); }
            }
            finally { CloseServiceHandle(service); }
        }
        finally { CloseServiceHandle(scm); }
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
