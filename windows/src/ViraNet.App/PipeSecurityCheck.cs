using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;

namespace ViraNet.Desktop;

/// <summary>Who is on the other end of the tunnel pipe.</summary>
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

    static bool SameExe(string? image) =>
        image != null && string.Equals(Path.GetFullPath(image), Path.GetFullPath(Environment.ProcessPath ?? ""), StringComparison.OrdinalIgnoreCase);

    /// <summary>Service side: only ViraNet.exe from the service's own folder may drive the tunnel.</summary>
    public static bool ClientIsOurApp(NamedPipeServerStream pipe) =>
        GetNamedPipeClientProcessId(pipe.SafePipeHandle.DangerousGetHandle(), out var pid) && SameExe(ImageOf(pid));

    /// <summary>
    /// App side: the pipe must be served by our ViraNet.exe running in session 0 (a Windows service), so another
    /// program that grabbed the pipe name cannot collect the account password.
    /// </summary>
    public static bool ServerIsOurService(NamedPipeClientStream pipe)
    {
        if (!GetNamedPipeServerProcessId(pipe.SafePipeHandle.DangerousGetHandle(), out var pid)) return false;
        if (!ProcessIdToSessionId(pid, out var session) || session != 0) return false;
        return SameExe(ImageOf(pid));
    }
}
