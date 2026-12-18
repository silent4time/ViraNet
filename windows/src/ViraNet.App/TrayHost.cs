using System.Drawing;
using System.Windows;
using Forms = System.Windows.Forms;

namespace ViraNet.Desktop;

public sealed class TrayHost : IDisposable
{
    readonly Forms.NotifyIcon _icon;
    public event Action? OpenRequested;
    public event Action? ConnectRequested;
    public event Action? DisconnectRequested;
    public event Action? ExitRequested;

    public TrayHost(bool visible = true)
    {
        _icon = new Forms.NotifyIcon
        {
            Text = "viranet",
            Visible = visible,
            Icon = LoadIcon()
        };
        var menu = new Forms.ContextMenuStrip();
        menu.RightToLeft = Forms.RightToLeft.Yes;
        menu.Items.Add("باز کردن", null, (_, _) => OpenRequested?.Invoke());
        menu.Items.Add("اتصال", null, (_, _) => ConnectRequested?.Invoke());
        menu.Items.Add("قطع", null, (_, _) => DisconnectRequested?.Invoke());
        menu.Items.Add("خروج", null, (_, _) => ExitRequested?.Invoke());
        _icon.ContextMenuStrip = menu;
        _icon.DoubleClick += (_, _) => OpenRequested?.Invoke();
    }

    public void Status(string text)
    {
        _icon.Text = text.Length > 63 ? text[..63] : text;
    }

    public void Balloon(string title, string body)
    {
        _icon.BalloonTipTitle = title;
        _icon.BalloonTipText = body;
        _icon.ShowBalloonTip(6000);
    }

    static Icon LoadIcon()
    {
        try
        {
            // The same multi-size icon as the exe and the installer (made from the Android vn_mark).
            var info = Application.GetResourceStream(new Uri("pack://application:,,,/Assets/viranet.ico"));
            if (info == null) return SystemIcons.Shield;
            using var stream = info.Stream;
            return new Icon(stream, Forms.SystemInformation.SmallIconSize);
        }
        catch
        {
            return SystemIcons.Shield;
        }
    }

    public void Dispose()
    {
        _icon.Visible = false;
        _icon.Dispose();
    }
}
