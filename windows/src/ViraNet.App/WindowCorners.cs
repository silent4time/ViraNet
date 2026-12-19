using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;

namespace ViraNet.Desktop;

/// <summary>
/// Rounded outer corners of the main window on Windows 10 and Windows 11.
/// Windows 11 (build 22000+) rounds the window itself through DWM (smooth, anti-aliased, with the system shadow).
/// Windows 10 has no such DWM option, so the window region is clipped to a rounded rectangle; the standard
/// title bar, dragging, minimize/close, the taskbar and the tray keep working because the window style is unchanged.
/// </summary>
static class WindowCorners
{
    const int DwmwaWindowCornerPreference = 33;
    const int DwmwcpRound = 2;

    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    [DllImport("gdi32.dll")]
    static extern IntPtr CreateRoundRectRgn(int left, int top, int right, int bottom, int ellipseWidth, int ellipseHeight);

    [DllImport("user32.dll")]
    static extern int SetWindowRgn(IntPtr hwnd, IntPtr region, bool redraw);

    [DllImport("user32.dll")]
    static extern bool GetWindowRect(IntPtr hwnd, out Rect rect);

    [StructLayout(LayoutKind.Sequential)]
    struct Rect { public int Left, Top, Right, Bottom; }

    public static bool IsWindows11 => Environment.OSVersion.Version.Build >= 22000;

    /// <summary>Corner radius in device-independent pixels.</summary>
    public const double Radius = 12;

    public static void Attach(Window window)
    {
        window.SourceInitialized += (_, _) => Apply(window);
        window.SizeChanged += (_, _) => Apply(window);
        window.StateChanged += (_, _) => Apply(window);
        window.DpiChanged += (_, _) => window.Dispatcher.BeginInvoke(() => Apply(window));
    }

    static void Apply(Window window)
    {
        var hwnd = new WindowInteropHelper(window).Handle;
        if (hwnd == IntPtr.Zero) return;
        try
        {
            if (IsWindows11)
            {
                var pref = DwmwcpRound;
                DwmSetWindowAttribute(hwnd, DwmwaWindowCornerPreference, ref pref, sizeof(int));
                return;
            }
            if (window.WindowState == WindowState.Minimized) return;
            if (!GetWindowRect(hwnd, out var r)) return;
            var w = r.Right - r.Left;
            var h = r.Bottom - r.Top;
            if (w <= 0 || h <= 0) return;
            var dpi = System.Windows.Media.VisualTreeHelper.GetDpi(window).DpiScaleX;
            var d = (int)Math.Round(Radius * 2 * dpi);
            // The region is owned by the system after SetWindowRgn succeeds.
            var rgn = CreateRoundRectRgn(0, 0, w + 1, h + 1, d, d);
            if (rgn != IntPtr.Zero) SetWindowRgn(hwnd, rgn, true);
        }
        catch (Exception) { }
    }
}
