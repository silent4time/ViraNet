using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace ViraNet.Desktop;

public static class UiKit
{
    public static readonly SolidColorBrush Navy = Hex("#16324F");
    public static readonly SolidColorBrush NavyDeep = Hex("#0C1D30");
    public static readonly SolidColorBrush Teal = Hex("#0F6E6B");
    public static readonly SolidColorBrush Ink = Hex("#13202E");
    public static readonly SolidColorBrush Muted = Hex("#5C6B7A");
    public static readonly SolidColorBrush Faint = Hex("#8A97A5");
    public static readonly SolidColorBrush Paper = Hex("#F1F4F8");
    public static readonly SolidColorBrush Card = Brushes.White;
    public static readonly SolidColorBrush Danger = Hex("#B3261E");
    public static readonly SolidColorBrush DangerSoft = Hex("#FCEBEA");
    public static readonly SolidColorBrush Amber = Hex("#B86E00");
    public static readonly SolidColorBrush Line = Hex("#D3DCE5");

    public static SolidColorBrush Hex(string hex)
    {
        var converted = ColorConverter.ConvertFromString(hex);
        return new SolidColorBrush(converted is Color color ? color : Colors.Black);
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
            TextAlignment = TextAlignment.Right
        };
        return block;
    }

    public static Border CardBox(UIElement child, Thickness? pad = null)
    {
        return new Border
        {
            Background = Card,
            CornerRadius = new CornerRadius(18),
            Padding = pad ?? new Thickness(18),
            Margin = new Thickness(0, 0, 0, 12),
            Child = child,
            Effect = new System.Windows.Media.Effects.DropShadowEffect
            {
                BlurRadius = 16, ShadowDepth = 1, Opacity = 0.08, Color = Colors.Black
            }
        };
    }

    public static Button Primary(string label, Action click)
    {
        var button = new Button
        {
            Content = label,
            Background = Teal,
            Foreground = Brushes.White,
            FontWeight = FontWeights.Bold,
            FontSize = 16,
            Height = 48,
            BorderThickness = new Thickness(0),
            Cursor = System.Windows.Input.Cursors.Hand,
            Margin = new Thickness(0, 8, 0, 0)
        };
        button.Click += (_, _) => click();
        return button;
    }

    public static Button Quiet(string label, Action click)
    {
        var button = new Button
        {
            Content = label,
            Background = Brushes.Transparent,
            Foreground = Navy,
            BorderBrush = Line,
            BorderThickness = new Thickness(1),
            Height = 40,
            FontSize = 14,
            Margin = new Thickness(4, 0, 4, 0),
            Cursor = System.Windows.Input.Cursors.Hand
        };
        button.Click += (_, _) => click();
        return button;
    }

    public static TextBox Field(bool password = false)
    {
        return new TextBox
        {
            FontSize = 16,
            Padding = new Thickness(12, 10, 12, 10),
            FlowDirection = FlowDirection.LeftToRight,
            TextAlignment = TextAlignment.Left,
            Margin = new Thickness(0, 4, 0, 10),
            Background = Brushes.White,
            BorderBrush = Hex("#AEBBC8")
        };
    }

    public static StackPanel Page()
    {
        return new StackPanel { Margin = new Thickness(18, 12, 18, 18) };
    }

    public static UIElement? Logo(double height)
    {
        try
        {
            var img = new Image
            {
                Height = height,
                Stretch = Stretch.Uniform,
                HorizontalAlignment = HorizontalAlignment.Center,
                Source = new System.Windows.Media.Imaging.BitmapImage(new Uri("pack://application:,,,/Assets/Images/logo.png"))
            };
            return img;
        }
        catch { return null; }
    }
}
