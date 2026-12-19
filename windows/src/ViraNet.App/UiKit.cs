using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Shapes;

namespace ViraNet.Desktop;

/// <summary>
/// viranet palette and view helpers. Colors, radii, sizes and icons follow the Android app
/// (android/main/src/skeleton/java/ir/viranet/Ui.kt and MainActivity.kt) so both clients look the same.
/// </summary>
public static class UiKit
{
    public static readonly SolidColorBrush Navy = Hex("#16324F");
    public static readonly SolidColorBrush NavyDeep = Hex("#0C1D30");
    public static readonly SolidColorBrush Teal = Hex("#0F6E6B");
    public static readonly SolidColorBrush TealBright = Hex("#14918C");
    public static readonly SolidColorBrush TealSoft = Hex("#E2F1F0");
    public static readonly SolidColorBrush Ink = Hex("#13202E");
    public static readonly SolidColorBrush Muted = Hex("#5C6B7A");
    public static readonly SolidColorBrush Faint = Hex("#8A97A5");
    public static readonly SolidColorBrush Line = Hex("#D3DCE5");
    public static readonly SolidColorBrush FieldLine = Hex("#AEBBC8");
    public static readonly SolidColorBrush Paper = Hex("#F1F4F8");
    public static readonly SolidColorBrush Card = Frozen(Brushes.White);
    public static readonly SolidColorBrush Danger = Hex("#B3261E");
    public static readonly SolidColorBrush DangerSoft = Hex("#FCEBEA");
    public static readonly SolidColorBrush DangerLine = Hex("#F2C4C0");
    public static readonly SolidColorBrush Amber = Hex("#B86E00");
    public static readonly SolidColorBrush AmberSoft = Hex("#FFF3E0");
    public static readonly SolidColorBrush IdleSoft = Hex("#E8EDF3");

    /// <summary>Material icons (Apache License 2.0), the same path data as the Android vn_ic_* drawables.</summary>
    public static class Icons
    {
        public const string Power = "M13,3h-2v10h2L13,3zM17.83,5.17l-1.42,1.42C17.99,7.86 19,9.81 19,12c0,3.87 -3.13,7 -7,7s-7,-3.13 -7,-7c0,-2.19 1.01,-4.14 2.58,-5.42L6.17,5.17C4.23,6.82 3,9.26 3,12c0,4.97 4.03,9 9,9s9,-4.03 9,-9c0,-2.74 -1.23,-5.18 -3.17,-6.83z";
        public const string Down = "M20,12l-1.41,-1.41L13,16.17V4h-2v12.17l-5.58,-5.59L4,12l8,8 8,-8z";
        public const string Up = "M4,12l1.41,1.41L11,7.83V20h2V7.83l5.58,5.59L20,12l-8,-8 -8,8z";
        public const string Eye = "M12,4.5C7,4.5 2.73,7.61 1,12c1.73,4.39 6,7.5 11,7.5s9.27,-3.11 11,-7.5c-1.73,-4.39 -6,-7.5 -11,-7.5zM12,17c-2.76,0 -5,-2.24 -5,-5s2.24,-5 5,-5 5,2.24 5,5 -2.24,5 -5,5zM12,9c-1.66,0 -3,1.34 -3,3s1.34,3 3,3 3,-1.34 3,-3 -1.34,-3 -3,-3z";
        public const string EyeOff = "M12,7c2.76,0 5,2.24 5,5 0,0.65 -0.13,1.26 -0.36,1.83l2.92,2.92c1.51,-1.26 2.7,-2.89 3.43,-4.75 -1.73,-4.39 -6,-7.5 -11,-7.5 -1.4,0 -2.74,0.25 -3.98,0.7l2.16,2.16C10.74,7.13 11.35,7 12,7zM2,4.27l2.28,2.28 0.46,0.46C3.08,8.3 1.78,10.02 1,12c1.73,4.39 6,7.5 11,7.5 1.55,0 3.03,-0.3 4.38,-0.84l0.42,0.42L19.73,22 21,20.73 3.27,3 2,4.27zM7.53,9.8l1.55,1.55c-0.05,0.21 -0.08,0.43 -0.08,0.65 0,1.66 1.34,3 3,3 0.22,0 0.44,-0.03 0.65,-0.08l1.55,1.55c-0.67,0.33 -1.41,0.53 -2.2,0.53 -2.76,0 -5,-2.24 -5,-5 0,-0.79 0.2,-1.53 0.53,-2.2zM11.84,9.02l3.15,3.15 0.02,-0.16c0,-1.66 -1.34,-3 -3,-3l-0.17,0.01z";
        public const string Lock = "M12,17c1.1,0 2,-0.9 2,-2s-0.9,-2 -2,-2 -2,0.9 -2,2 0.9,2 2,2zM18,8h-1V6c0,-2.76 -2.24,-5 -5,-5S7,3.24 7,6v2H6c-1.1,0 -2,0.9 -2,2v10c0,1.1 0.9,2 2,2h12c1.1,0 2,-0.9 2,-2V10c0,-1.1 -0.9,-2 -2,-2zM8.9,6c0,-1.71 1.39,-3.1 3.1,-3.1s3.1,1.39 3.1,3.1v2H8.9V6zM18,20H6V10h12v10z";
        public const string Apps = "M4,8h4V4H4V8zM10,20h4v-4h-4V20zM4,20h4v-4H4V20zM4,14h4v-4H4V14zM10,14h4v-4h-4V14zM16,4v4h4V4H16zM10,8h4V4h-4V8zM16,14h4v-4h-4V14zM16,20h4v-4h-4V20z";
        public const string Shield = "M12,1L3,5v6c0,5.55 3.84,10.74 9,12 5.16,-1.26 9,-6.45 9,-12V5l-9,-4zM10,17l-4,-4 1.41,-1.41L10,14.17l6.59,-6.59L18,9l-8,8z";
        public const string Logout = "M17,7l-1.41,1.41L18.17,11H8v2h10.17l-2.58,2.58L17,17l5,-5zM4,5h8V3H4c-1.1,0 -2,0.9 -2,2v14c0,1.1 0.9,2 2,2h8v-2H4V5z";
        public const string Alert = "M11,15h2v2h-2zM11,7h2v6h-2zM11.99,2C6.47,2 2,6.48 2,12s4.47,10 9.99,10C17.52,22 22,17.52 22,12S17.52,2 11.99,2zM12,20c-4.42,0 -8,-3.58 -8,-8s3.58,-8 8,-8 8,3.58 8,8 -3.58,8 -8,8z";
        public const string Back = "M20,11H7.83l5.59,-5.59L12,4l-8,8 8,8 1.41,-1.41L7.83,13H20v-2z";
        public const string User = "M12,5.9c1.16,0 2.1,0.94 2.1,2.1s-0.94,2.1 -2.1,2.1S9.9,9.16 9.9,8s0.94,-2.1 2.1,-2.1m0,9c2.97,0 6.1,1.46 6.1,2.1v1.1H5.9V17c0,-0.64 3.13,-2.1 6.1,-2.1M12,4C9.79,4 8,5.79 8,8s1.79,4 4,4 4,-1.79 4,-4 -1.79,-4 -4,-4zM12,13c-2.67,0 -8,1.34 -8,4v3h16v-3c0,-2.66 -5.33,-4 -8,-4z";
        public const string Info = "M11,7h2v2h-2zM11,11h2v6h-2zM12,2C6.48,2 2,6.48 2,12s4.48,10 10,10 10,-4.48 10,-10S17.52,2 12,2zM12,20c-4.41,0 -8,-3.59 -8,-8s3.59,-8 8,-8 8,3.59 8,8 -3.59,8 -8,8z";
    }

    public static FontFamily? Font;

    static SolidColorBrush Frozen(SolidColorBrush b) { var c = b.Clone(); c.Freeze(); return c; }

    public static SolidColorBrush Hex(string hex)
    {
        var converted = ColorConverter.ConvertFromString(hex);
        var brush = new SolidColorBrush(converted is Color color ? color : Colors.Black);
        brush.Freeze();
        return brush;
    }

    public static SolidColorBrush Alpha(byte a, Color c)
    {
        var b = new SolidColorBrush(Color.FromArgb(a, c.R, c.G, c.B));
        b.Freeze();
        return b;
    }

    public static TextBlock Text(string text, double size, bool bold = false, Brush? color = null)
    {
        var block = new TextBlock
        {
            Text = text,
            FontSize = size,
            FontWeight = bold ? FontWeights.Bold : FontWeights.Normal,
            Foreground = color ?? Ink,
            TextWrapping = TextWrapping.Wrap,
            LineHeight = size * 1.5,
            LineStackingStrategy = LineStackingStrategy.BlockLineHeight,
            UseLayoutRounding = true
        };
        if (Font != null) block.FontFamily = Font;
        return block;
    }

    /// <summary>Left-to-right text such as a username, an IP address or a file path.</summary>
    public static TextBlock Ltr(string text, double size, bool bold = false, Brush? color = null)
    {
        var t = Text(text, size, bold, color);
        t.FlowDirection = FlowDirection.LeftToRight;
        t.TextWrapping = TextWrapping.NoWrap;
        t.TextTrimming = TextTrimming.CharacterEllipsis;
        return t;
    }

    public static System.Windows.Shapes.Path Icon(string data, Brush tint, double size = 22)
    {
        // Android marks vn_ic_back and vn_ic_logout autoMirrored; they flip in the right-to-left layout. Others never flip.
        var mirrored = data == Icons.Back || data == Icons.Logout;
        var path = new System.Windows.Shapes.Path
        {
            Data = Geometry.Parse(data),
            Fill = tint,
            Width = size,
            Height = size,
            Stretch = Stretch.Uniform,
            VerticalAlignment = VerticalAlignment.Center,
            SnapsToDevicePixels = true
        };
        if (!mirrored) path.FlowDirection = FlowDirection.LeftToRight;
        return path;
    }

    public static Border CardBox(UIElement child, double radius = 20, double pad = 18)
    {
        return new Border
        {
            Background = Card,
            CornerRadius = new CornerRadius(radius),
            Padding = new Thickness(pad),
            Child = child,
            BorderBrush = Line,
            BorderThickness = new Thickness(1),
            UseLayoutRounding = true,
            SnapsToDevicePixels = true
        };
    }

    /// <summary>Vertical stack with a fixed gap between items, like the Android LinearLayout + u.gap pattern.</summary>
    public static StackPanel Column(double padH = 16, double top = 6, double bottom = 24)
    {
        return new StackPanel { Margin = new Thickness(padH, top, padH, bottom), UseLayoutRounding = true, SnapsToDevicePixels = true };
    }

    public static UIElement Gap(double h) => new Border { Height = h };

    public static Button Primary(string label, Action click, Brush? color = null, double size = 16, double height = 52)
    {
        var b = MakeButton(label, color ?? Teal, Brushes.White, null, size, height);
        b.Click += (_, _) => click();
        return b;
    }

    public static Button Secondary(string label, Action click, Brush? color = null, double size = 15, double height = 48)
    {
        var c = color ?? Teal;
        var b = MakeButton(label, Card, c, c, size, height);
        b.Click += (_, _) => click();
        return b;
    }

    public static Button Link(string label, Action click, Brush? color = null, double size = 14)
    {
        var b = new Button
        {
            Content = label,
            Foreground = color ?? Teal,
            FontWeight = FontWeights.Bold,
            FontSize = size,
            MinHeight = 40,
            Padding = new Thickness(8, 0, 8, 0),
            Cursor = Cursors.Hand,
            Style = (Style)Application.Current.Resources["VnLink"],
            HorizontalAlignment = HorizontalAlignment.Center
        };
        if (Font != null) b.FontFamily = Font;
        b.Click += (_, _) => click();
        return b;
    }

    public static Button IconButton(string data, Brush tint, string desc, Action click, double size = 22, double box = 44)
    {
        var b = new Button
        {
            Content = Icon(data, tint, size),
            Width = box,
            Height = box,
            ToolTip = desc,
            Cursor = Cursors.Hand,
            Style = (Style)Application.Current.Resources["VnLink"]
        };
        System.Windows.Automation.AutomationProperties.SetName(b, desc);
        b.Click += (_, _) => click();
        return b;
    }

    /// <summary>Button with an icon before the label (for example «خروج» with the logout arrow).</summary>
    public static Button IconLabelButton(string data, string label, Brush color, Action click, double font = 15, double height = 48)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Center };
        row.Children.Add(Icon(data, color, Math.Max(16, font + 5)));
        var t = Text(label, font, true, color);
        t.Margin = new Thickness(8, 0, 0, 0);
        t.VerticalAlignment = VerticalAlignment.Center;
        row.Children.Add(t);
        var b = MakeButton("", Card, color, color, font, height);
        b.Content = row;
        b.Click += (_, _) => click();
        return b;
    }

    static Button MakeButton(string label, Brush bg, Brush fg, Brush? border, double size, double height)
    {
        var b = new Button
        {
            Content = label,
            Background = bg,
            Foreground = fg,
            BorderBrush = border ?? Brushes.Transparent,
            BorderThickness = new Thickness(border == null ? 0 : 1),
            FontWeight = FontWeights.Bold,
            FontSize = size,
            MinHeight = height,
            Padding = new Thickness(14, 6, 14, 6),
            Cursor = Cursors.Hand,
            Style = (Style)Application.Current.Resources["VnButton"]
        };
        if (Font != null) b.FontFamily = Font;
        return b;
    }

    /// <summary>Rounded field with a leading icon. Focus paints a 2px teal border, as on Android.</summary>
    public static Border FieldBox(string iconData, Control input, UIElement? trailing = null, double minHeight = 54, double iconSize = 22)
    {
        var grid = new Grid { MinHeight = minHeight };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        var icon = Icon(iconData, Muted, iconSize);
        icon.Margin = new Thickness(14, 0, 4, 0);
        grid.Children.Add(icon);
        Grid.SetColumn(input, 1);
        input.BorderThickness = new Thickness(0);
        input.Background = Brushes.Transparent;
        input.FontSize = 16;
        input.Foreground = Ink;
        input.Padding = new Thickness(8, 10, 8, 10);
        input.VerticalContentAlignment = VerticalAlignment.Center;
        input.FlowDirection = FlowDirection.LeftToRight;
        input.HorizontalContentAlignment = HorizontalAlignment.Left;
        grid.Children.Add(input);
        if (trailing != null)
        {
            Grid.SetColumn(trailing, 2);
            grid.Children.Add(trailing);
        }
        var box = new Border
        {
            Background = Card,
            BorderBrush = FieldLine,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(14),
            Padding = new Thickness(0, 0, 6, 0),
            Child = grid
        };
        input.GotKeyboardFocus += (_, _) => { box.BorderBrush = Teal; box.BorderThickness = new Thickness(2); box.Padding = new Thickness(0, 0, 5, 0); };
        input.LostKeyboardFocus += (_, _) => { box.BorderBrush = FieldLine; box.BorderThickness = new Thickness(1); box.Padding = new Thickness(0, 0, 6, 0); };
        return box;
    }

    public static Ellipse Dot(Brush fill, double size) => new() { Width = size, Height = size, Fill = fill, VerticalAlignment = VerticalAlignment.Center };

    /// <summary>Icon followed by a bold title, used as the head row of the cards.</summary>
    public static Grid Head(string iconData, Brush tint, string title, double size, Brush color)
    {
        var g = new Grid();
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        g.Children.Add(Icon(iconData, tint, 22));
        var t = Text(title, size, true, color);
        t.Margin = new Thickness(10, 0, 0, 0);
        t.VerticalAlignment = VerticalAlignment.Center;
        Grid.SetColumn(t, 1);
        g.Children.Add(t);
        return g;
    }

    public static Image Mark(double size)
    {
        var img = new Image
        {
            Width = size,
            Height = size,
            Stretch = Stretch.Uniform,
            FlowDirection = FlowDirection.LeftToRight,
            Source = new System.Windows.Media.Imaging.BitmapImage(new Uri("pack://application:,,,/Assets/Images/vn_mark.png"))
        };
        RenderOptions.SetBitmapScalingMode(img, BitmapScalingMode.Fant);
        img.UseLayoutRounding = true;
        img.SnapsToDevicePixels = true;
        img.Clip = new RectangleGeometry(new Rect(0, 0, size, size), size * 0.22, size * 0.22);
        System.Windows.Automation.AutomationProperties.SetName(img, "viranet");
        return img;
    }

    /// <summary>
    /// Font, padding and control sizes chosen from the actual window height so the home and login
    /// screens fit without a ScrollViewer and without a Viewbox (scaling a rendered tree made text fuzzy).
    /// </summary>
    public record struct Layout
    {
        public double PadH, PadTop, PadBottom, Bar, Mark, Brand, Gap, Section,
            HeroPad, HeroRadius, ChipFont, Frame, Ring, Core, Power, CoreLabel,
            NameFont, StatusFont, CardPad, CardRadius, CardPadSm,
            Title, Body, Small, Icon, ButtonH, ButtonFont, FieldH,
            LoginMark, LoginBrand, LoginHeroBottom, LoginCardPad, TileValue, TilePad;

        public static Layout For(double paneHeight, int extraCards = 0)
        {
            // Comfortable from ~800 DIP of pane (1080p at 100–125 %), compact at ~560 (1366×768 at 125 %).
            // The failed state does not add a card (it replaces the traffic card), so it never shrinks the UI.
            var budget = paneHeight - extraCards * 170;
            var raw = (budget - 560) / 240.0;
            var t = Math.Clamp(raw, 0, 1);
            // Below the compact end only spacing tightens further; fonts stay readable (min ×0.92).
            var s = raw < 0 ? Math.Clamp(-raw, 0, 1) : 0;
            double Mix(double tight, double full) => tight + (full - tight) * t;
            double L(double tight, double full) => Math.Round(Mix(tight, full) * (1 - 0.35 * s));
            double F(double tight, double full) => Math.Round(Mix(tight, full) * (1 - 0.08 * s) * 2) / 2;
            return new Layout
            {
                PadH = L(10, 16), PadTop = L(2, 6), PadBottom = L(4, 10),
                Bar = L(38, 50), Mark = L(26, 34), Brand = F(17, 21),
                Gap = L(4, 8), Section = L(6, 10),
                HeroPad = L(8, 14), HeroRadius = L(16, 22), ChipFont = F(13, 15),
                Frame = L(104, 160), Ring = L(100, 154), Core = L(84, 124),
                Power = L(24, 34), CoreLabel = F(13.5, 16.5),
                NameFont = F(15, 17.5), StatusFont = F(12.5, 14),
                CardPad = L(10, 14), CardRadius = L(14, 20), CardPadSm = L(8, 10),
                Title = F(14.5, 16.5), Body = F(13, 14.5), Small = F(12, 13),
                Icon = L(19, 23), ButtonH = L(38, 46), ButtonFont = F(13.5, 15),
                FieldH = L(44, 54),
                LoginMark = L(56, 88), LoginBrand = F(24, 30), LoginHeroBottom = L(34, 64),
                LoginCardPad = L(16, 24), TileValue = F(17, 22), TilePad = L(8, 12)
            };
        }
    }

    public static ScrollViewer Scroller(UIElement content) => new()
    {
        Content = content,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
        Background = Paper,
        Focusable = false
    };
}
