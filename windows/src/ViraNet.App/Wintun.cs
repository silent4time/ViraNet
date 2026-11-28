using System.Runtime.InteropServices;

namespace ViraNet.Desktop;

/// <summary>
/// The "ViraNet" Wintun adapter. openvpn.exe does not create adapters (tun.c tun_open_device only looks them up and
/// fails with "There are no TAP-Windows, Wintun or ovpn-dco adapters"), so the tunnel service creates one with
/// wintun.dll (which also installs the signed Wintun driver) and keeps the handle open: a Wintun 0.14 adapter made by
/// WintunCreateAdapter is removed when its handle is closed, i.e. when the service stops.
/// </summary>
public static class Wintun
{
    public const string AdapterName = "ViraNet";
    // Fixed GUID, so Windows keeps one network profile for the adapter instead of a new one per start.
    static readonly Guid AdapterGuid = new("6c1e3b52-7a0d-4e39-9b4f-2a9f0d6e7a12");

    [UnmanagedFunctionPointer(CallingConvention.Winapi, CharSet = CharSet.Unicode, SetLastError = true)]
    delegate IntPtr CreateFn(string name, string type, ref Guid guid);
    [UnmanagedFunctionPointer(CallingConvention.Winapi, CharSet = CharSet.Unicode, SetLastError = true)]
    delegate IntPtr OpenFn(string name);
    [UnmanagedFunctionPointer(CallingConvention.Winapi)]
    delegate void CloseFn(IntPtr adapter);

    static readonly object Gate = new();
    static IntPtr _lib, _adapter;
    static CloseFn? _close;

    /// <summary>Creates the adapter once per service run. Throws with the Win32 error when it cannot.</summary>
    public static void Ensure(Action<string>? log = null)
    {
        lock (Gate)
        {
            if (_adapter != IntPtr.Zero) return;
            if (_lib == IntPtr.Zero)
                _lib = NativeLibrary.Load(Path.Combine(AppPaths.VpnDir, "wintun.dll"));
            var create = Marshal.GetDelegateForFunctionPointer<CreateFn>(NativeLibrary.GetExport(_lib, "WintunCreateAdapter"));
            var open = Marshal.GetDelegateForFunctionPointer<OpenFn>(NativeLibrary.GetExport(_lib, "WintunOpenAdapter"));
            _close = Marshal.GetDelegateForFunctionPointer<CloseFn>(NativeLibrary.GetExport(_lib, "WintunCloseAdapter"));
            // A leftover adapter of this name (e.g. after a crash) is reused.
            var h = open(AdapterName);
            if (h != IntPtr.Zero)
            {
                log?.Invoke("Wintun adapter ViraNet opened");
            }
            else
            {
                var guid = AdapterGuid;
                h = create(AdapterName, "ViraNet", ref guid);
                if (h == IntPtr.Zero)
                {
                    var err = Marshal.GetLastWin32Error();
                    throw new ProfileException(FailKind.Service,
                        "کارت شبکهٔ Wintun ساخته نشد (خطای ویندوز " + err + ": " + new System.ComponentModel.Win32Exception(err).Message + ")");
                }
                log?.Invoke("Wintun adapter ViraNet created");
                // Give the network stack a moment to publish the adapter name that openvpn looks up.
                Thread.Sleep(1500);
            }
            _adapter = h;
        }
    }

    public static void Close()
    {
        lock (Gate)
        {
            if (_adapter != IntPtr.Zero && _close != null) _close(_adapter);
            _adapter = IntPtr.Zero;
        }
    }
}
