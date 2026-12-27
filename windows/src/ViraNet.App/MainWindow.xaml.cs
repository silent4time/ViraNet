using System.Net.Http;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Threading;

namespace ViraNet.Desktop;

public partial class MainWindow : Window
{
    readonly Mutex _mutex;
    readonly bool _mutexOwned;
    readonly bool _preview;
    // Built in Init(): the window is on screen first, then settings, packs and the tray icon are loaded.
    AppConfig _config = null!;
    SettingsStore _settings = null!;
    IReadOnlyDictionary<string, IReadOnlyList<ServerRow>> _packs = null!;
    TrayHost _tray = null!;
    DispatcherTimer _timer = null!;
    readonly string _self;
    readonly List<string> _log = new();
    readonly ServiceClient _service = new();
    Task _sendChain = Task.CompletedTask;
    DateTime _connectStarted;
    string? _user;
    string? _pass;
    string? _account;
    /// <summary>Jalali expiry from a finished invoice, until the next login confirms it.</summary>
    string? _renewExpire;
    /// <summary>In-app update dialog. Kept across page changes until the user answers it.</summary>
    Grid? _updateOffer;
    bool _updateOfferDismissed;
    bool _aboutOpen;
    string? _rejected;
    string _phase = "idle";
    FailKind? _fail;
    string? _detail;
    string? _tunnelIp;
    /// <summary>"city  ·  address" of the tunnel's exit, and its country code (drawn as a flag picture:
    /// Windows has no flag emoji).</summary>
    string? _exitLine;
    string? _exitCc;
    Image? _exitFlag;
    CancellationTokenSource? _exitCts;
    TaskCompletionSource? _exitGo;
    DateTime _lastSessionEnd;
    DateTime _firstTry;
    int _tries;
    bool _retryChain;
    string? _retryNote;
    long _bytesIn, _bytesOut, _prevIn = -1, _prevOut = -1;
    DateTime _prevAt;
    double _rateIn, _rateOut;
    int _serverId;
    bool _reallyExit;
    bool _userStop;
    int _generation;
    bool _updateBusy;
    bool _installReady;
    bool _aboutChecked;
    string _aboutPhase = "";
    UpdateInfo? _update;
    TextBlock? _downValue, _upValue, _downUnit, _upUnit, _downTotal, _upTotal, _tunnelBlock, _statusLine, _exitBlock, _aboutStatus, _aboutNotesBody;
    Border? _aboutTrack;
    ColumnDefinition? _aboutDoneCol, _aboutRestCol;
    double _aboutFraction = -1;
    DispatcherTimer? _aboutPulse;
    Button? _aboutButton;
    FrameworkElement? _aboutNotesWrap;
    ComboBox? _serverMenu;
    double _layoutSqueeze;
    /// <summary>Preview only: the client height a real window of the requested Height would have (the CI
    /// runner's small screen clamps the off-screen window, so its ActualHeight is not the real one).</summary>
    double? _paneOverride;
    /// <summary>Rebuilds the current fit-to-window page (home or login) after the client area changes size.</summary>
    Action? _refit;
    double _refitHeight;
    /// <summary>Client-area chrome of this fixed-size window (caption + frame) on Windows 10/11 at 96 DPI.</summary>
    const double Chrome = 39;

    public MainWindow() : this(false) { }

    /// <param name="preview">Screenshot mode for CI: no single-instance lock, no tray icon, no network, no saved settings.</param>
    public MainWindow(bool preview)
    {
        _preview = preview;
        if (preview)
        {
            _mutex = new Mutex(false);
            _mutexOwned = false;
        }
        else
        {
            _mutex = new Mutex(true, @"Local\viranet-ui", out _mutexOwned);
            if (!_mutexOwned)
            {
                MessageBox.Show("viranet در حال اجراست.", "viranet", MessageBoxButton.OK, MessageBoxImage.Information);
                _reallyExit = true;
                Loaded += (_, _) => Close();
            }
        }
        InitializeComponent();
        // Fixed size like a phone screen. On a short work area the window is shorter and the layout
        // picks tighter fonts and gaps (no Viewbox — scaling the tree made the text fuzzy).
        if (!preview)
        {
            FitToWorkArea();
            DpiChanged += (_, _) => Dispatcher.BeginInvoke(FitToWorkArea);
            // The first page is built before the window has its real client height; rebuild once it does.
            Root.SizeChanged += (_, e) =>
            {
                if (e.HeightChanged && _refit != null && Math.Abs(e.NewSize.Height - _refitHeight) > 4)
                    Dispatcher.BeginInvoke(DispatcherPriority.Loaded, _refit);
            };
        }
        try
        {
            UiKit.Font = new FontFamily(new Uri("pack://application:,,,/"), "./Assets/Fonts/#Vazirmatn");
            FontFamily = UiKit.Font;
        }
        catch (Exception) { }
        _self = Environment.ProcessPath ?? "";
        StartupClock.Mark("window constructed");
        if (preview)
        {
            Init();
        }
        else
        {
            // First frame first: a plain branded placeholder is painted before anything is read from disk.
            Root.Children.Add(new TextBlock
            {
                Text = "viranet", FontSize = 34, FontWeight = FontWeights.Bold,
                Foreground = new SolidColorBrush(Color.FromRgb(0x1B, 0x4D, 0x8F)),
                HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center,
                FlowDirection = FlowDirection.LeftToRight
            });
            ContentRendered += (_, _) =>
            {
                StartupClock.Mark("first frame shown");
                if (_mutexOwned) Dispatcher.BeginInvoke(DispatcherPriority.Loaded, () => { Init(); Boot(); StartupClock.Mark("first page built"); StartupClock.Finish(); });
            };
        }
        Closing += OnClosing;
    }

    void Init()
    {
        var preview = _preview;
        _config = preview ? new AppConfig("https://preview.invalid", "viranet", "auto", "") : AppConfig.Load(AppPaths.MachineConfig, AppPaths.BesideConfig);
        _settings = preview ? new SettingsStore() : SettingsStore.Load();
        _packs = Servers.LoadPacks(AppPaths.ServerDir());
        _tray = new TrayHost(!preview);
        _tray.OpenRequested += () => Dispatcher.Invoke(ShowFromTray);
        _service.Event += ev => Dispatcher.BeginInvoke(() => OnTunnel(ev));
        _tray.ConnectRequested += () => Dispatcher.Invoke(() => { if (_user != null) Connect(); });
        _tray.DisconnectRequested += () => Dispatcher.Invoke(Disconnect);
        _tray.ExitRequested += () => Dispatcher.Invoke(ExitApp);
        _timer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(1) };
        _timer.Tick += (_, _) => PaintRates();
        if (!preview) _timer.Start();
        Title = _config.AppName;
        StartupClock.Mark("settings, packs and tray ready");
    }

    void Boot()
    {
        var saved = _settings.ReadSecret();
        if (!string.IsNullOrEmpty(_settings.SessionUser) && saved != null &&
            LoginLogic.IsConfirmedSession(_settings.SessionAccount))
        {
            _user = _settings.SessionUser;
            _pass = saved;
            _account = _settings.SessionAccount;
            ShowHome();
            // The first HttpClient (proxy detection and TLS) can stall the UI thread for many seconds on a
            // fresh install. Paint the home page first, then do the network work on the thread pool.
            AfterFirstPaint(() => { RefreshClientLinks(); _ = RecheckAsync(); _ = CheckUpdateAsync(false); });
            return;
        }
        if (!string.IsNullOrEmpty(_settings.SessionSecret) && saved == null)
            ShowLogin(LoginLogic.MsgStoreBroken);
        else
            ShowLogin(null);
        AfterFirstPaint(RefreshClientLinks);
    }

    /// <summary>Runs work after the page just built has been rendered.</summary>
    void AfterFirstPaint(Action work) => Dispatcher.BeginInvoke(DispatcherPriority.Background, work);

    async Task RecheckAsync()
    {
        if (!_config.HasBackend || _user == null || _pass == null) return;
        try
        {
            var user = LoginLogic.NormalizeUser(_user);
            var pass = LoginLogic.NormalizePass(_pass);
            var json = await Task.Run(async () =>
            {
                using var api = new ApiClient(_config.BackendUrl);
                return await api.LoginAsync(user, pass, background: true).ConfigureAwait(false);
            });
            _account = json;
            if (!string.IsNullOrEmpty(_renewExpire))
            {
                _account = OverlayExpire(json, _renewExpire);
                _renewExpire = null;
            }
            _rejected = null;
            _settings.SessionAccount = _account;
            _settings.SessionGroup = GroupOf(_account);
            _settings.Save();
            if (_phase != "connecting") ShowHome();
        }
        catch (ApiException ex) when (LoginLogic.DefiniteReject(ex))
        {
            // Same as Android: keep the dashboard, explain the rejection in a card and offer «ورود دوباره».
            _rejected = LoginLogic.MsgWrong;
            if (_phase is "connecting" or "connected") Disconnect();
            ShowHome();
        }
        catch (Exception) { }
    }

    void ShowFromTray()
    {
        Show();
        WindowState = WindowState.Normal;
        Activate();
    }

    void OnClosing(object? sender, System.ComponentModel.CancelEventArgs e)
    {
        if (_reallyExit || _preview)
        {
            if (_phase is "connecting" or "connected") _service.Disconnect(_generation);
            _service.Dispose();
            _tray?.Dispose();
            if (_mutexOwned)
            {
                try { _mutex.ReleaseMutex(); } catch (ApplicationException) { }
            }
            return;
        }
        e.Cancel = true;
        Hide();
        if (_preview) return;
        if (_settings != null && !_settings.TrayHintShown)
        {
            _tray.Balloon("viranet", "برنامه در سینی کنار ساعت مانده است.");
            _settings.TrayHintShown = true;
            _settings.Save();
        }
    }

    void ExitApp()
    {
        _reallyExit = true;
        Close();
    }

    // ---------------------------------------------------------------- Screens
    // Layout, sizes and wording follow MainActivity.kt / AppsPage.kt of the Android app.

    void FitToWorkArea()
    {
        // 516×860 on 1080p; shorter (never taller than the work area) on 1366×768 or at 125–150 %.
        Height = Math.Min(860, Math.Max(540, SystemParameters.WorkArea.Height - 16));
    }

    /// <summary>Client area in DIPs, used to pick compact vs comfortable metrics.</summary>
    double PaneHeight()
    {
        if (_paneOverride is double forced) return Math.Max(300, forced - BottomInset);
        if (IsLoaded && Root.ActualHeight > 1) return Math.Max(300, Root.ActualHeight - BottomInset);
        return Math.Max(400, Height - Chrome - BottomInset);
    }

    /// <summary>Empty space kept under the last line so it is not cut off by the window edge.</summary>
    const double BottomInset = 16;

    double PaneWidth() => !_preview && IsLoaded && Root.ActualWidth > 1 ? Root.ActualWidth : ContentWidth;

    /// <summary>
    /// If the built tree is taller than the pane, tighten Layout.For on a rebuild.
    /// Returns true when the caller should construct the page again.
    /// </summary>
    bool NeedsSqueeze(FrameworkElement tree)
    {
        tree.Measure(new Size(PaneWidth(), double.PositiveInfinity));
        var overflow = tree.DesiredSize.Height - PaneHeight();
        if (overflow <= 2 || _layoutSqueeze >= 280)
        {
            _layoutSqueeze = 0;
            return false;
        }
        _layoutSqueeze += overflow + 8;
        return true;
    }

    UIElement PageHost(FrameworkElement content)
    {
        // No fixed Width here: the page column carries its own side margins, and a fixed width plus those
        // margins pushed the right edge of every card out of the window (clipped text on the right in 0.7.3).
        content.HorizontalAlignment = HorizontalAlignment.Stretch;
        content.VerticalAlignment = VerticalAlignment.Top;
        content.UseLayoutRounding = true;
        content.SnapsToDevicePixels = true;
        return new Border
        {
            Child = content,
            Background = UiKit.Paper,
            UseLayoutRounding = true,
            SnapsToDevicePixels = true
        };
    }

    const string CopyrightText = "© ویرانت — طراحی و توسعه توسط ویرانت";

    UIElement CopyrightLine()
    {
        var t = UiKit.Text(CopyrightText, 11.5, false, UiKit.Faint);
        t.TextAlignment = TextAlignment.Center;
        t.HorizontalAlignment = HorizontalAlignment.Center;
        t.Margin = new Thickness(12, 8, 12, 8);
        return t;
    }

    void SetScreen(UIElement content)
    {
        _refit = null;
        if (content is FrameworkElement fe)
        {
            fe.UseLayoutRounding = true;
            fe.SnapsToDevicePixels = true;
        }
        Root.Children.Clear();
        Root.Children.Add(content);
        _aboutOpen = false;
        if (_updateOffer != null) Root.Children.Add(_updateOffer);
    }

    /// <summary>Header bar of the inner pages (about, tunnel apps): back arrow and title.</summary>
    StackPanel SubPage(string title, Action back)
    {
        var col = UiKit.Column(16, 10, 24);
        var bar = new Grid { MinHeight = 52 };
        bar.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        bar.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        var backButton = UiKit.IconButton(UiKit.Icons.Back, UiKit.Navy, "بازگشت", back);
        bar.Children.Add(backButton);
        var t = UiKit.Text(title, 18, true, UiKit.Navy);
        t.VerticalAlignment = VerticalAlignment.Center;
        t.Margin = new Thickness(4, 0, 0, 0);
        Grid.SetColumn(t, 1);
        bar.Children.Add(t);
        col.Children.Add(bar);
        col.Children.Add(UiKit.Gap(10));
        return col;
    }

    string VersionLabel() => "نسخهٔ " + Fmt.Fa(AppVersion.Name);

    // ---------------------------------------------------------------- Purchase and renewal (same flow as Android)

    /// <summary>The account of this session, for the renewal offers; null before login.</summary>
    JsonElement? AccountElement()
    {
        if (string.IsNullOrEmpty(_account)) return null;
        try { using var d = JsonDocument.Parse(_account); return d.RootElement.Clone(); }
        catch (JsonException) { return null; }
    }

    void BackFromShop() { if (_user != null) ShowHome(); else ShowLogin(null); }

    static Border NoticeCard(string message, Brush fg, Brush bg, Brush line, string icon)
    {
        var g = new Grid();
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        var i = UiKit.Icon(icon, fg, 20);
        i.VerticalAlignment = VerticalAlignment.Top;
        i.Margin = new Thickness(0, 2, 0, 0);
        g.Children.Add(i);
        var t = UiKit.Text(message, 14.5, false, UiKit.Ink);
        t.Margin = new Thickness(10, 0, 0, 0);
        Grid.SetColumn(t, 1);
        g.Children.Add(t);
        return new Border { Background = bg, BorderBrush = line, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(16), Padding = new Thickness(16, 14, 16, 14), Child = g };
    }

    /// <summary>Copies text and confirms on the button itself for two seconds.</summary>
    void CopyWithFeedback(Button b, string text, string done)
    {
        try { Clipboard.SetText(text); }
        catch (Exception) { return; }
        var label = b.Content;
        b.Content = done;
        var t = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
        t.Tick += (_, _) => { t.Stop(); b.Content = label; };
        t.Start();
    }

    /// <summary>Card-row radio choices styled like the tunnel-apps mode rows. Returns a getter for the picked key.</summary>
    static Func<T?> Choices<T>(Panel host, IEnumerable<(T Key, string Title, string? Detail)> items, T? initial) where T : struct
    {
        var rows = new List<(T Key, Button Row, System.Windows.Shapes.Ellipse Dot)>();
        T? picked = initial;
        void Paint()
        {
            foreach (var (k, row, dot) in rows)
            {
                var on = picked.HasValue && EqualityComparer<T>.Default.Equals(k, picked.Value);
                row.Background = on ? UiKit.TealSoft : UiKit.Card;
                row.BorderBrush = on ? UiKit.Teal : UiKit.Line;
                row.BorderThickness = new Thickness(on ? 2 : 1);
                dot.Fill = on ? UiKit.Teal : Brushes.Transparent;
                dot.Stroke = on ? UiKit.Teal : UiKit.Faint;
            }
        }
        foreach (var (key, title, detail) in items)
        {
            var g = new Grid();
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            var dot = new System.Windows.Shapes.Ellipse { Width = 18, Height = 18, StrokeThickness = 2, VerticalAlignment = VerticalAlignment.Center };
            g.Children.Add(dot);
            var tc = new StackPanel { Margin = new Thickness(10, 0, 0, 0) };
            tc.Children.Add(UiKit.Text(title, 15, true, UiKit.Ink));
            if (!string.IsNullOrEmpty(detail))
            {
                var d = UiKit.Text(detail, 13.5, false, UiKit.Teal);
                d.Margin = new Thickness(0, 2, 0, 0);
                tc.Children.Add(d);
            }
            Grid.SetColumn(tc, 1);
            g.Children.Add(tc);
            var row = new Button
            {
                Content = g,
                Padding = new Thickness(12),
                Tag = new CornerRadius(14),
                Cursor = System.Windows.Input.Cursors.Hand,
                Style = (Style)Application.Current.Resources["VnCardButton"],
                Margin = new Thickness(0, 8, 0, 0)
            };
            System.Windows.Automation.AutomationProperties.SetName(row, title);
            var k = key;
            row.Click += (_, _) => { picked = k; Paint(); };
            rows.Add((key, row, dot));
            host.Children.Add(row);
        }
        Paint();
        return () => picked;
    }

    (StackPanel Wrap, TextBox Edit) SimpleField(string label)
    {
        var wrap = new StackPanel();
        var l = UiKit.Text(label, 13.5, true, UiKit.Navy);
        l.Margin = new Thickness(2, 8, 2, 6);
        wrap.Children.Add(l);
        var edit = new TextBox
        {
            FontSize = 16, Foreground = UiKit.Ink, Background = Brushes.Transparent, BorderThickness = new Thickness(0),
            Padding = new Thickness(14, 12, 14, 12), FlowDirection = FlowDirection.LeftToRight,
            HorizontalContentAlignment = HorizontalAlignment.Left, VerticalContentAlignment = VerticalAlignment.Center
        };
        System.Windows.Input.InputMethod.SetIsInputMethodEnabled(edit, false);
        System.Windows.Automation.AutomationProperties.SetName(edit, label);
        wrap.Children.Add(new Border { Background = UiKit.Card, BorderBrush = UiKit.FieldLine, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(14), MinHeight = 52, Child = edit });
        return (wrap, edit);
    }

    async void ShowBuy(string kind)
    {
        var col = SubPage(kind == Shop.New ? "خرید اشتراک" : "تمدید اشتراک", BackFromShop);
        var page = UiKit.Scroller(col);
        var wait = UiKit.Text("در حال دریافت اطلاعات…", 14.5, false, UiKit.Muted);
        col.Children.Add(wait);
        SetScreen(page);
        string? cfg = null;
        string? error = null;
        var notConfigured = false;
        if (_preview) cfg = PreviewShopConfig;
        else
        {
            try
            {
                cfg = await Task.Run(async () =>
                {
                    using var api = new ApiClient(_config.BackendUrl);
                    return await api.ConfigAsync();
                });
                using (var parsed = JsonDocument.Parse(cfg))
                    RememberClientLinks(parsed.RootElement);
            }
            catch (ApiException ex) { error = ex.Message; notConfigured = ex.Code == ApiException.NotConfigured; }
            catch (Exception) { error = ApiException.MsgUnreachable; }
        }
        if (!Root.Children.Contains(page)) return;
        col.Children.Remove(wait);
        if (cfg == null)
        {
            col.Children.Add(NoticeCard(error ?? ApiException.MsgUnreachable, UiKit.Danger, UiKit.DangerSoft, UiKit.DangerLine, UiKit.Icons.Alert));
            if (!notConfigured)
            {
                col.Children.Add(UiKit.Gap(12));
                col.Children.Add(UiKit.Secondary("تلاش دوباره", () => ShowBuy(kind)));
            }
            col.Children.Add(UiKit.Gap(12));
            col.Children.Add(UiKit.Link("بازگشت", BackFromShop, UiKit.Navy));
            col.Children.Add(CopyrightLine());
            return;
        }
        try
        {
            using var doc = JsonDocument.Parse(cfg);
            BuyForm(col, kind, doc.RootElement.Clone());
        }
        catch (JsonException)
        {
            col.Children.Add(NoticeCard(ApiException.MsgUnreachable, UiKit.Danger, UiKit.DangerSoft, UiKit.DangerLine, UiKit.Icons.Alert));
            col.Children.Add(CopyrightLine());
        }
    }

    void BuyForm(StackPanel c, string kind, JsonElement cfg)
    {
        var plans = cfg.TryGetProperty("plans", out var pl) ? pl : default;
        var methods = cfg.TryGetProperty("methods", out var m) && m.ValueKind == JsonValueKind.Object ? m : (JsonElement?)null;
        var cardOn = methods == null || JsonOpt.Bool(methods.Value, "card", true);
        var baleOn = methods != null && JsonOpt.Bool(methods.Value, "bale");
        var bankOn = methods != null && JsonOpt.Bool(methods.Value, "bank");
        var shown = Shop.Visible(plans, kind, AccountElement());
        var prices = new Dictionary<int, long>();

        var plansCol = new StackPanel();
        plansCol.Children.Add(UiKit.Text(kind == Shop.Renew ? "پلن این حساب" : "انتخاب پلن", 15, true, UiKit.Navy));
        var items = new List<(int, string, string?)>();
        foreach (var p in shown)
        {
            var id = (int)JsonOpt.Long(p, "id");
            var price = Shop.Price(p, kind);
            prices[id] = price;
            items.Add((id, JsonOpt.Str(p, "title"), Fmt.Money(price) + " تومان"));
        }
        if (items.Count == 0)
        {
            var none = UiKit.Text(kind == Shop.Renew ? "پلنی برای تمدید این حساب پیدا نشد." : "فعلاً پلنی برای این بخش تعریف نشده است.", 14, false, UiKit.Muted);
            none.Margin = new Thickness(0, 6, 0, 0);
            plansCol.Children.Add(none);
        }
        var plan = Choices<int>(plansCol, items, items.Count == 1 ? items[0].Item1 : null);
        c.Children.Add(UiKit.CardBox(plansCol, 20, 16));
        c.Children.Add(UiKit.Gap(12));

        var methodItems = new List<(int, string, string?)>();
        if (cardOn) methodItems.Add((1, "کارت به کارت", null));
        if (baleOn) methodItems.Add((2, "پرداخت بله", null));
        if (bankOn) methodItems.Add((3, "درگاه بانک", null));
        Func<int?> method = () => methodItems.Count > 0 ? methodItems[0].Item1 : null;
        if (methodItems.Count > 1)
        {
            var mc = new StackPanel();
            mc.Children.Add(UiKit.Text("روش پرداخت", 15, true, UiKit.Navy));
            method = Choices<int>(mc, methodItems, methodItems[0].Item1);
            c.Children.Add(UiKit.CardBox(mc, 20, 16));
            c.Children.Add(UiKit.Gap(12));
        }

        var err = UiKit.Text("", 14, false, UiKit.Danger);
        err.Margin = new Thickness(0, 8, 0, 0);
        err.Visibility = Visibility.Collapsed;
        Button send = null!;
        async void Submit()
        {
            if (plan() is not int planId) { err.Text = "یک پلن انتخاب کنید."; err.Visibility = Visibility.Visible; return; }
            var how = method() switch { 2 => "bale", 3 => "bank", _ => "card" };
            var amount = prices.TryGetValue(planId, out var a) ? a : 0L;
            err.Visibility = Visibility.Collapsed;
            send.IsEnabled = false;
            send.Content = "در حال صدور…";
            if (_preview) return;
            string? reply = null, problem = null;
            var u = _user ?? "";
            var pw = _pass ?? "";
            try
            {
                reply = await Task.Run(async () =>
                {
                    using var api = new ApiClient(_config.BackendUrl);
                    return await api.OrderAsync(kind, planId, "", "", u, pw, how, amount);
                });
            }
            catch (ApiException ex) { problem = ex.Message; }
            catch (Exception) { problem = ApiException.MsgUnreachable; }
            if (reply != null)
            {
                try
                {
                    using var d = JsonDocument.Parse(reply);
                    _settings.OrderId = (int)JsonOpt.Long(d.RootElement, "id");
                    _settings.OrderToken = JsonOpt.Str(d.RootElement, "token");
                    _settings.Save();
                    ShowOrder();
                    return;
                }
                catch (JsonException) { problem = ApiException.MsgUnreachable; }
            }
            err.Text = problem ?? ApiException.MsgUnreachable;
            err.Visibility = Visibility.Visible;
            send.IsEnabled = true;
            send.Content = "صدور فاکتور";
        }
        send = UiKit.Primary("صدور فاکتور", Submit);
        var form = new StackPanel();
        form.Children.Add(err);
        form.Children.Add(UiKit.Gap(14));
        form.Children.Add(send);
        c.Children.Add(UiKit.CardBox(form, 20, 16));
        var support = JsonOpt.Str(cfg, "support_text");
        if (support.Trim().Length > 0)
        {
            c.Children.Add(UiKit.Gap(12));
            c.Children.Add(UiKit.Text(support, 14, false, UiKit.Muted));
        }
        if (_settings.OrderId != null)
        {
            c.Children.Add(UiKit.Gap(12));
            AddOpenOrder(c);
        }
        c.Children.Add(CopyrightLine());
    }

    /// <summary>An unpaid order gets its own card; one still being checked keeps the tracking link.</summary>
    async void AddOpenOrder(Panel c)
    {
        var host = new StackPanel();
        c.Children.Add(host);
        var id = _settings.OrderId ?? 0;
        var tok = _settings.OrderToken ?? "";
        var status = "";
        var receipt = false;
        try
        {
            using var api = new ApiClient(_config.BackendUrl);
            using var d = JsonDocument.Parse(await api.OrderStatusAsync(id, tok));
            status = JsonOpt.Str(d.RootElement, "status");
            receipt = JsonOpt.Bool(d.RootElement, "receipt");
        }
        catch (Exception) { }
        if (status == "pending" && !receipt)
        {
            var box = new StackPanel();
            var note = UiKit.Text("شما یک سفارش پرداخت نشده دارید", 15, true, UiKit.Amber);
            note.TextAlignment = TextAlignment.Center;
            box.Children.Add(note);
            box.Children.Add(UiKit.Gap(10));
            box.Children.Add(UiKit.Primary("تکمیل سفارش", ShowOrder));
            host.Children.Add(UiKit.CardBox(box, 20, 16));
        }
        else if (status is not ("done" or "rejected" or "expired" or "cancelled"))
            host.Children.Add(UiKit.Link("پیگیری آخرین سفارش", ShowOrder, UiKit.Navy));
    }

    async void CancelOrder()
    {
        if (MessageBox.Show(this, "این سفارش لغو شود؟ اگر مبلغ را واریز کرده‌اید لغو نکنید.", "ViraNet",
                MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes) return;
        try
        {
            using var api = new ApiClient(_config.BackendUrl);
            await api.CancelOrderAsync(_settings.OrderId ?? 0, _settings.OrderToken ?? "");
        }
        catch (Exception ex) { MessageBox.Show(this, ex.Message); return; }
        _settings.OrderId = null;
        _settings.OrderToken = null;
        _settings.Save();
        MessageBox.Show(this, "سفارش لغو شد.");
        BackFromShop();
    }

    void ShowOrder()
    {
        var col = SubPage("پیگیری سفارش", BackFromShop);
        var host = new StackPanel();
        col.Children.Add(host);
        col.Children.Add(CopyrightLine());
        var page = UiKit.Scroller(col);
        SetScreen(page);
        var id = _settings.OrderId ?? 0;
        var tok = _settings.OrderToken ?? "";

        async void Poll()
        {
            if (!Root.Children.Contains(page)) return;
            string? reply = null, problem = null;
            if (_preview) reply = PreviewOrder;
            else
            {
                try
                {
                    reply = await Task.Run(async () =>
                    {
                        using var api = new ApiClient(_config.BackendUrl);
                        return await api.OrderStatusAsync(id, tok);
                    });
                }
                catch (ApiException ex) { problem = ex.Message; }
                catch (Exception) { problem = ApiException.MsgUnreachable; }
            }
            if (!Root.Children.Contains(page)) return;
            JsonElement o = default;
            if (reply != null)
            {
                try { using var d = JsonDocument.Parse(reply); o = d.RootElement.Clone(); }
                catch (JsonException) { problem = ApiException.MsgUnreachable; }
            }
            host.Children.Clear();
            if (o.ValueKind != JsonValueKind.Object)
            {
                host.Children.Add(UiKit.Text(problem ?? ApiException.MsgUnreachable, 15, false, UiKit.Danger));
                Later(8);
                return;
            }
            PaintBill(host, o);
            var status = JsonOpt.Str(o, "status");
            if (status is not ("done" or "rejected" or "expired" or "cancelled")) Later(5);
        }
        void Later(int seconds)
        {
            if (_preview) return;
            var t = new DispatcherTimer { Interval = TimeSpan.FromSeconds(seconds) };
            t.Tick += (_, _) => { t.Stop(); Poll(); };
            t.Start();
        }
        Poll();
    }

    static int BillStep(string status) => status switch
    {
        "done" => 3,
        "processing" or "review" or "paid" => 2,
        "pending" => 1,
        _ => 0
    };

    static string BillStatus(JsonElement o)
    {
        var status = JsonOpt.Str(o, "status");
        var receipt = JsonOpt.Bool(o, "receipt");
        if (status == "done") return "تکمیل شد";
        if ((status == "review" || status == "processing") && receipt) return "در حال تکمیل";
        if (status is "review" or "processing" or "paid") return "در حال تأیید";
        if (status == "pending") return "در انتظار واریز";
        return JsonOpt.Str(o, "status_fa");
    }

    static string BillLead(JsonElement o)
    {
        var status = JsonOpt.Str(o, "status");
        var receipt = JsonOpt.Bool(o, "receipt");
        if (status == "done") return "سفارش شما کامل شد.";
        if (status == "cancelled") return "سفارش لغو شد. اگر مبلغی واریز کرده‌اید با پشتیبانی تماس بگیرید.";
        if ((status == "review" || status == "processing") && receipt) return "رسید ارسال شد. سفارش در حال تکمیل است.";
        if (status is "review" or "processing" or "paid") return "واریز ثبت شد. سفارش در حال تکمیل است.";
        if (status == "pending" && receipt) return "رسید ارسال شد. سفارش تا دیده شدن واریز منتظر می‌ماند.";
        if (status == "pending" && o.TryGetProperty("pay_left", out _) && JsonOpt.Long(o, "pay_left") == 0) return "مهلت واریز تمام شد.";
        if (status == "pending") return "مبلغ دقیق فاکتور را به یکی از شماره‌های واریز زیر منتقل کنید.";
        return "";
    }

    static long BillRial(JsonElement o)
    {
        var rial = JsonOpt.Long(o, "rial");
        if (rial > 0) return rial;
        var amount = JsonOpt.Long(o, "amount");
        return amount > 0 ? amount * 10 : 0;
    }

    static string GroupCard(string raw)
    {
        var digits = new string(raw.Where(char.IsDigit).ToArray());
        if (digits.Length == 0) digits = raw.Trim();
        var parts = new List<string>();
        for (var i = 0; i < digits.Length; i += 4)
            parts.Add(digits.Substring(i, Math.Min(4, digits.Length - i)));
        return string.Join(" ", parts);
    }

    UIElement BillSteps(int step)
    {
        var row = new Grid { Margin = new Thickness(0, 0, 0, 4) };
        var labels = new[] { "صدور", "واریز", "بررسی", "تکمیل" };
        for (var i = 0; i < labels.Length; i++)
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        for (var i = 0; i < labels.Length; i++)
        {
            var on = i <= step;
            var col = new StackPanel { Margin = new Thickness(3, 0, 3, 0) };
            col.Children.Add(new Border
            {
                Height = 5,
                CornerRadius = new CornerRadius(99),
                Background = on ? UiKit.Teal : UiKit.IdleSoft
            });
            var label = UiKit.Text(labels[i], 12, i == step, on ? UiKit.Teal : UiKit.Muted);
            label.TextAlignment = TextAlignment.Center;
            label.Margin = new Thickness(0, 6, 0, 0);
            col.Children.Add(label);
            Grid.SetColumn(col, i);
            row.Children.Add(col);
        }
        return row;
    }

    string _receiptNote = "";

    async void PickReceipt()
    {
        var dialog = new Microsoft.Win32.OpenFileDialog { Filter = "Images|*.jpg;*.jpeg;*.png;*.webp" };
        if (dialog.ShowDialog() != true) return;
        var id = _settings.OrderId ?? 0;
        var tok = _settings.OrderToken ?? "";
        _receiptNote = "در حال ارسال رسید…";
        try
        {
            if (new System.IO.FileInfo(dialog.FileName).Length > 4_000_000)
                throw new ApiException("حداکثر حجم عکس رسید ۴ مگابایت است.");
            var bytes = await System.IO.File.ReadAllBytesAsync(dialog.FileName);
            using var api = new ApiClient(_config.BackendUrl);
            await api.SendReceiptAsync(id, tok, bytes);
            _receiptNote = "رسید ارسال شد و به مدیر اطلاع داده می‌شود.";
        }
        catch (Exception ex) { _receiptNote = ex.Message; }
        MessageBox.Show(this, _receiptNote);
    }

    void AddPayTimer(StackPanel box, JsonElement o)
    {
        var watch = System.Diagnostics.Stopwatch.StartNew();
        var pay = JsonOpt.Long(o, "pay_left");
        var total = pay + JsonOpt.Long(o, "grace_left");
        var label = UiKit.Text("", 14, true, UiKit.Ink);
        label.TextAlignment = TextAlignment.Center;
        label.Margin = new Thickness(0, 12, 0, 0);
        var clock = UiKit.Text("", 30, true, UiKit.Teal);
        clock.TextAlignment = TextAlignment.Center;
        box.Children.Add(label);
        box.Children.Add(clock);
        void Tick()
        {
            var passed = (long)watch.Elapsed.TotalSeconds;
            var grace = passed >= pay;
            var left = Math.Max(0, (grace ? total : pay) - passed);
            label.Text = grace
                ? "اگر واریز انجام داده‌اید، رسید را بفرستید تا به مدیر اطلاع داده شود"
                : "زمان باقیمانده برای واریز و تکمیل سفارش";
            clock.Text = Fmt.Fa($"{left / 60:00}:{left % 60:00}");
            if (grace) clock.Foreground = UiKit.Amber;
        }
        Tick();
        var timer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(1) };
        timer.Tick += (_, _) => Tick();
        clock.Unloaded += (_, _) => timer.Stop();
        timer.Start();
    }

    void PaintBill(StackPanel host, JsonElement o)
    {
        var status = JsonOpt.Str(o, "status");
        var box = new StackPanel();
        box.Children.Add(BillSteps(BillStep(status)));
        var lead = BillLead(o);
        if (lead.Length > 0)
        {
            var line = UiKit.Text(lead, 15, true, status == "done" ? UiKit.Teal : UiKit.Ink);
            line.Margin = new Thickness(0, 12, 0, 0);
            box.Children.Add(line);
        }
        var head = new Grid { Margin = new Thickness(0, 12, 0, 0) };
        head.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        head.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        var title = UiKit.Text((JsonOpt.Str(o, "kind") == Shop.Renew ? "تمدید " : "خرید ") + JsonOpt.Str(o, "plan"), 16, true, UiKit.Ink);
        title.VerticalAlignment = VerticalAlignment.Center;
        head.Children.Add(title);
        Brush pillFg = UiKit.Muted, pillBg = UiKit.IdleSoft;
        if (status == "done") { pillFg = UiKit.Teal; pillBg = UiKit.TealSoft; }
        else if (status is "processing" or "review" or "paid") { pillFg = UiKit.Amber; pillBg = UiKit.AmberSoft; }
        var pill = new Border
        {
            Background = pillBg,
            CornerRadius = new CornerRadius(99),
            Padding = new Thickness(10, 4, 10, 4),
            VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(8, 0, 0, 0),
            Child = UiKit.Text(BillStatus(o), 12, true, pillFg)
        };
        Grid.SetColumn(pill, 1);
        head.Children.Add(pill);
        box.Children.Add(head);

        var discount = JsonOpt.Long(o, "discount_toman");
        if (discount > 0)
        {
            var baseAmount = JsonOpt.Long(o, "base_amount");
            if (baseAmount <= 0) baseAmount = JsonOpt.Long(o, "amount") + discount;
            var code = JsonOpt.Str(o, "coupon_code").Trim();
            var extra = code.Length > 0 ? " (" + code + ")" : "";
            var disc = UiKit.Text("مبلغ پایه: " + Fmt.Money(baseAmount) + " تومان · تخفیف: " + Fmt.Money(discount) + " تومان" + extra, 13, false, UiKit.Muted);
            disc.Margin = new Thickness(0, 8, 0, 0);
            box.Children.Add(disc);
        }

        var rial = BillRial(o);
        if (rial > 0)
        {
            var sum = new StackPanel();
            var row = new Grid();
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var cap = UiKit.Text("مبلغ قابل واریز", 13, false, UiKit.Muted);
            cap.VerticalAlignment = VerticalAlignment.Center;
            row.Children.Add(cap);
            Button copy = null!;
            var digits = rial.ToString(System.Globalization.CultureInfo.InvariantCulture);
            copy = UiKit.Link("کپی مبلغ", () => CopyWithFeedback(copy, digits, "مبلغ کپی شد"), UiKit.Teal, 13);
            copy.HorizontalAlignment = HorizontalAlignment.Left;
            copy.MinHeight = 0;
            copy.Padding = new Thickness(8, 0, 0, 0);
            Grid.SetColumn(copy, 1);
            row.Children.Add(copy);
            sum.Children.Add(row);
            var amount = UiKit.Text(Fmt.Money(rial) + " ریال", 22, true, UiKit.Teal);
            amount.Margin = new Thickness(0, 4, 0, 0);
            sum.Children.Add(amount);
            box.Children.Add(new Border
            {
                Background = UiKit.IdleSoft,
                CornerRadius = new CornerRadius(16),
                Padding = new Thickness(14, 12, 14, 12),
                Margin = new Thickness(0, 12, 0, 0),
                Child = sum
            });
            var baseRial = JsonOpt.Long(o, "amount") * 10;
            var unique = JsonOpt.Bool(o, "unique_amount") || (baseRial > 0 && rial != baseRial);
            if (unique && status == "pending")
            {
                var note = UiKit.Text("لطفاً مبلغ را دقیق واریز نمایید", 13.5, true, UiKit.Amber);
                note.Margin = new Thickness(0, 8, 0, 0);
                box.Children.Add(note);
            }
        }

        var hasTimer = o.TryGetProperty("pay_left", out _);
        var payOver = hasTimer && JsonOpt.Long(o, "pay_left") == 0;
        var showCard = status is "pending" or "processing" or "review" && !payOver;
        var number = JsonOpt.Str(o, "card");
        if (showCard && number.Trim().Length > 0)
        {
            var pay = new StackPanel();
            var tag = UiKit.Text("کارت ویراکارت", 13, false, Brushes.White);
            tag.Opacity = 0.85;
            pay.Children.Add(tag);
            var grouped = UiKit.Ltr(Fmt.Fa(GroupCard(number)), 20, true, Brushes.White);
            grouped.Margin = new Thickness(0, 6, 0, 8);
            pay.Children.Add(grouped);
            var cardDigits = new string(number.Where(char.IsDigit).ToArray());
            if (cardDigits.Length == 0) cardDigits = number.Trim();
            Button copyCard = null!;
            copyCard = UiKit.Secondary("کپی شماره کارت", () => CopyWithFeedback(copyCard, cardDigits, "شماره کارت کپی شد"), Brushes.White, 14, 40);
            copyCard.Background = new SolidColorBrush(Color.FromArgb(0x29, 0xFF, 0xFF, 0xFF));
            copyCard.BorderBrush = Brushes.Transparent;
            var who = string.Join(" — ", new[] { JsonOpt.Str(o, "bank"), JsonOpt.Str(o, "holder") }.Where(s => s.Trim().Length > 0));
            if (who.Length > 0)
            {
                var whoLine = UiKit.Text(who, 14, true, Brushes.White);
                whoLine.Margin = new Thickness(0, 0, 0, 10);
                pay.Children.Add(whoLine);
            }
            pay.Children.Add(copyCard);
            foreach (var (label, value) in new[] {
                ("شماره حساب", JsonOpt.Str(o, "account_number")), ("شماره شبا", JsonOpt.Str(o, "iban"))
            })
            {
                if (string.IsNullOrWhiteSpace(value)) continue;
                var detailLabel = UiKit.Text(label, 13, false, Brushes.White);
                detailLabel.Opacity = 0.85;
                detailLabel.Margin = new Thickness(0, 12, 0, 0);
                pay.Children.Add(detailLabel);
                var detail = UiKit.Ltr(value, 16, true, Brushes.White);
                detail.TextWrapping = TextWrapping.Wrap;
                detail.TextTrimming = TextTrimming.None;
                detail.Margin = new Thickness(0, 6, 0, 8);
                pay.Children.Add(detail);
                Button copyDetail = null!;
                copyDetail = UiKit.Secondary("کپی " + label, () => CopyWithFeedback(copyDetail, value, label + " کپی شد"),
                    Brushes.White, 14, 40);
                copyDetail.Background = new SolidColorBrush(Color.FromArgb(0x29, 0xFF, 0xFF, 0xFF));
                copyDetail.BorderBrush = Brushes.Transparent;
                pay.Children.Add(copyDetail);
            }
            box.Children.Add(new Border
            {
                CornerRadius = new CornerRadius(18),
                Padding = new Thickness(16, 14, 16, 14),
                Margin = new Thickness(0, 12, 0, 0),
                Background = new LinearGradientBrush(
                    Color.FromRgb(0x0F, 0x3A, 0x5E),
                    Color.FromRgb(0x1A, 0x82, 0xAC),
                    new Point(0, 0),
                    new Point(1, 1)),
                Child = pay
            });
        }
        else if (status == "pending" && !payOver)
        {
            var missing = UiKit.Text("شماره کارت این فاکتور دیگر فعال نیست. برای واریز با پشتیبانی تماس بگیرید.", 14, false, UiKit.Muted);
            missing.Margin = new Thickness(0, 10, 0, 0);
            box.Children.Add(missing);
        }

        if (hasTimer) AddPayTimer(box, o);
        if (status == "pending" && !JsonOpt.Bool(o, "receipt"))
        {
            box.Children.Add(UiKit.Gap(12));
            box.Children.Add(UiKit.Primary("ارسال عکس رسید", PickReceipt));
            if (_receiptNote.Length > 0) box.Children.Add(UiKit.Text(_receiptNote, 13, false, UiKit.Muted));
            box.Children.Add(UiKit.Gap(8));
            box.Children.Add(UiKit.Secondary("لغو سفارش", CancelOrder, UiKit.Danger));
        }

        if (status == "done")
        {
            RememberRenewed(o);
            var hasPassword = o.TryGetProperty("password", out var pv) && pv.ValueKind == JsonValueKind.String && (pv.GetString() ?? "").Length > 0;
            var newUser = JsonOpt.Str(o, "username");
            var newPass = hasPassword ? pv.GetString() ?? "" : "";
            var exp = JsonOpt.Str(o, "expire_at_jalali").Trim();
            var rows = new List<(string, string)>();
            if (newUser.Trim().Length > 0) rows.Add(("نام کاربری", newUser));
            if (newPass.Length > 0) rows.Add(("رمز عبور", newPass));
            if (exp.Length > 0) rows.Add(("انقضا", Fmt.JalaliDate(exp)));
            if (rows.Count > 0) box.Children.Add(UiKit.Gap(12));
            foreach (var (label, value) in rows)
            {
                var line = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 2, 0, 2) };
                var name = UiKit.Text(label, 13, false, UiKit.Muted);
                name.VerticalAlignment = VerticalAlignment.Center;
                line.Children.Add(name);
                var valueText = label == "انقضا" ? UiKit.Text(value, 15, true, UiKit.Ink) : UiKit.Ltr(value, 15, true, UiKit.Ink);
                valueText.Margin = new Thickness(8, 0, 0, 0);
                valueText.VerticalAlignment = VerticalAlignment.Center;
                line.Children.Add(valueText);
                box.Children.Add(line);
            }
            box.Children.Add(UiKit.Gap(12));
            box.Children.Add(UiKit.Primary("ورود به حساب", () =>
            {
                if (hasPassword) SignInWith(newUser, newPass);
                else if (_user != null) { ShowHome(); _ = RecheckAsync(); }
                else ShowLogin(null);
            }));
            _settings.OrderId = null;
            _settings.OrderToken = null;
            if (!_preview) _settings.Save();
        }
        else
        {
            var user = JsonOpt.Str(o, "username").Trim();
            if (user.Length > 0)
            {
                var note = UiKit.Text("نام کاربری: " + user, 14, false, UiKit.Muted);
                note.Margin = new Thickness(0, 8, 0, 0);
                box.Children.Add(note);
            }
        }
        host.Children.Add(UiKit.CardBox(box, 20, 18));
    }

    /// <summary>Keep the invoice expiry until login returns the same date, so a stale memory cannot paint the old day count.</summary>
    void RememberRenewed(JsonElement o)
    {
        var exp = JsonOpt.Str(o, "expire_at_jalali").Trim();
        if (exp.Length == 0) return;
        _renewExpire = exp;
        if (string.IsNullOrWhiteSpace(_account)) return;
        _account = OverlayExpire(_account, exp);
        _settings.SessionAccount = _account;
        if (!_preview) _settings.Save();
    }

    static int? DaysUntilJalali(string raw)
    {
        if (string.IsNullOrWhiteSpace(raw)) return null;
        var ascii = raw.Trim();
        ascii = ascii.Replace('۰','0').Replace('۱','1').Replace('۲','2').Replace('۳','3').Replace('۴','4')
            .Replace('۵','5').Replace('۶','6').Replace('۷','7').Replace('۸','8').Replace('۹','9');
        var m = System.Text.RegularExpressions.Regex.Match(ascii, @"(\d{4})\D+(\d{1,2})\D+(\d{1,2})");
        if (!m.Success) return null;
        int y = int.Parse(m.Groups[1].Value), mo = int.Parse(m.Groups[2].Value), d = int.Parse(m.Groups[3].Value);
        DateTime end;
        if (y is >= 1300 and <= 1499)
        {
            int jy = y - 979, jm = mo - 1, jd = d - 1;
            int jdn = 365 * jy + jy / 33 * 8 + ((jy % 33) + 3) / 4;
            for (int i = 0; i < jm; i++) jdn += i < 6 ? 31 : 30;
            jdn += jd;
            int g = jdn + 79;
            int gy = 1600 + 400 * (g / 146097); g %= 146097;
            bool leap = true;
            if (g >= 36525) { g--; gy += 100 * (g / 36524); g %= 36524; if (g >= 365) g++; else leap = false; }
            gy += 4 * (g / 1461); g %= 1461;
            if (g >= 366) { leap = false; g--; gy += g / 365; g %= 365; }
            int gd = g + 1;
            int[] md = { 0, 31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31 };
            int gm = 1;
            while (gm <= 12 && gd > md[gm]) { gd -= md[gm]; gm++; }
            end = new DateTime(gy, gm, gd);
        }
        else end = new DateTime(y, mo, d);
        DateTime today;
        try
        {
            var tz = TimeZoneInfo.FindSystemTimeZoneById("Iran Standard Time");
            today = TimeZoneInfo.ConvertTime(DateTimeOffset.UtcNow, tz).Date;
        }
        catch (TimeZoneNotFoundException)
        {
            today = DateTime.Now.Date;
        }
        return (end.Date - today).Days;
    }

    static string OverlayExpire(string json, string exp)
    {
        try
        {
            if (JsonNode.Parse(json) is not JsonObject node) return json;
            var got = node["expire_at_jalali"] is JsonValue v && v.TryGetValue<string>(out var s) ? (s ?? "").Trim() : "";
            if (got == exp) return json;
            node["expire_at_jalali"] = exp;
            var days = DaysUntilJalali(exp);
            if (days is int n) node["remaining_days"] = n;
            else node.Remove("remaining_days");
            return node.ToJsonString();
        }
        catch (JsonException) { return json; }
    }

    /// <summary>Signs in with the credentials of a finished purchase (Android remember + refresh).</summary>
    async void SignInWith(string user, string pass)
    {
        var outcome = await Task.Run(() => LoginLogic.Attempt(user, pass, _config.HasBackend, (u, p) =>
        {
            using var api = new ApiClient(_config.BackendUrl);
            return api.LoginAsync(u, p).GetAwaiter().GetResult();
        }));
        if (outcome is LoginLogic.Outcome.Ok ok)
        {
            var json = ok.AccountJson;
            if (!string.IsNullOrEmpty(_renewExpire))
            {
                json = OverlayExpire(json, _renewExpire);
                _renewExpire = null;
            }
            Accept(user, pass, json);
            return;
        }
        _settings.SessionUser = LoginLogic.NormalizeUser(user);
        _settings.Save();
        ShowLogin(((LoginLogic.Outcome.Rejected)outcome).Message);
    }

    /// <summary>A confirmed login: keep the session (password under DPAPI) and open the dashboard.</summary>
    void Accept(string typedUser, string typedPass, string accountJson)
    {
        _user = LoginLogic.NormalizeUser(typedUser);
        _pass = LoginLogic.NormalizePass(typedPass);
        _account = accountJson;
        _rejected = null;
        _settings.SessionUser = _user;
        _settings.SaveSecret(_pass);
        _settings.SessionAccount = _account;
        _settings.SessionCredKey = LoginLogic.CredKey(typedUser, typedPass);
        _settings.SessionGroup = GroupOf(_account);
        _settings.Save();
        ShowHome();
        AfterFirstPaint(() => _ = CheckUpdateAsync(false));
    }

    const string PreviewShopConfig = """{"plans":[{"id":11,"title":"یکماهه نامحدود، تک کاربره","price_toman":500000,"renew_toman":400000,"kind":"both","product_id":"11"},{"id":12,"title":"سه ماهه نامحدود، تک کاربره","price_toman":1350000,"kind":"new","product_id":"12"}],"methods":{"card":true,"bale":false,"bank":false},"cards":[{"number":"6037000000000000","holder":"نمونه","bank":"نمونه"}],"support_text":"پشتیبانی روزانه از ساعت ۸ تا ۲۰"}""";
    const string PreviewOrder = """{"status":"pending","status_fa":"در انتظار واریز","amount":500137,"method":"card"}""";

    void ShowLogin(string? error)
    {
        var u = UiKit.Layout.For(PaneHeight() - _layoutSqueeze);
        var root = new StackPanel { Background = UiKit.Paper, UseLayoutRounding = true, SnapsToDevicePixels = true };

        var hero = new Border
        {
            Background = new LinearGradientBrush(
                new GradientStopCollection
                {
                    new GradientStop(UiKit.NavyDeep.Color, 0),
                    new GradientStop(UiKit.Navy.Color, 0.55),
                    new GradientStop(Color.FromRgb(0x12, 0x4E, 0x5A), 1)
                }, new Point(0, 0), new Point(1, 1)),
            Padding = new Thickness(16, 8, 16, u.LoginHeroBottom)
        };
        var heroCol = new StackPanel();
        var top = new Grid();
        var info = UiKit.IconButton(UiKit.Icons.Info, UiKit.Alpha(210, Colors.White), "درباره و به‌روزرسانی", ShowAbout);
        info.HorizontalAlignment = HorizontalAlignment.Right;
        top.Children.Add(info);
        heroCol.Children.Add(top);
        var mark = UiKit.Mark(u.LoginMark);
        mark.HorizontalAlignment = HorizontalAlignment.Center;
        heroCol.Children.Add(mark);
        heroCol.Children.Add(UiKit.Gap(14));
        var brand = UiKit.Text("viranet", u.LoginBrand, true, Brushes.White);
        brand.TextAlignment = TextAlignment.Center;
        heroCol.Children.Add(brand);
        var tag = UiKit.Text("اتصال امن، ساده و پایدار", 14.5, false, UiKit.Alpha(215, Colors.White));
        tag.TextAlignment = TextAlignment.Center;
        heroCol.Children.Add(tag);
        hero.Child = heroCol;
        root.Children.Add(hero);

        var card = new StackPanel();
        card.Children.Add(UiKit.Text("ورود به حساب", 21, true, UiKit.Ink));
        var sub = UiKit.Text("نام کاربری و رمز عبور سرویس خود را وارد کنید.", 14, false, UiKit.Muted);
        sub.Margin = new Thickness(0, 2, 0, 0);
        card.Children.Add(sub);
        card.Children.Add(UiKit.Gap(20));

        var userLabel = UiKit.Text("نام کاربری", 13.5, true, UiKit.Navy);
        userLabel.Margin = new Thickness(2, 0, 2, 6);
        card.Children.Add(userLabel);
        var user = new TextBox { Text = _settings.SessionUser ?? "" };
        System.Windows.Automation.AutomationProperties.SetName(user, "نام کاربری");
        card.Children.Add(UiKit.FieldBox(UiKit.Icons.User, user, null, u.FieldH, u.Icon));
        card.Children.Add(UiKit.Gap(14));

        var passLabel = UiKit.Text("رمز عبور", 13.5, true, UiKit.Navy);
        passLabel.Margin = new Thickness(2, 0, 2, 6);
        card.Children.Add(passLabel);
        var pass = new PasswordBox();
        var shown = new TextBox { Visibility = Visibility.Collapsed };
        System.Windows.Automation.AutomationProperties.SetName(pass, "رمز عبور");
        var passHost = new Grid();
        Button? eye = null;
        eye = UiKit.IconButton(UiKit.Icons.Eye, UiKit.Muted, "نمایش رمز", () =>
        {
            var hidden = shown.Visibility != Visibility.Visible;
            if (hidden) { shown.Text = pass.Password; shown.Visibility = Visibility.Visible; pass.Visibility = Visibility.Collapsed; shown.Focus(); shown.CaretIndex = shown.Text.Length; }
            else { pass.Password = shown.Text; pass.Visibility = Visibility.Visible; shown.Visibility = Visibility.Collapsed; pass.Focus(); }
            eye!.Content = UiKit.Icon(hidden ? UiKit.Icons.EyeOff : UiKit.Icons.Eye, UiKit.Muted, 22);
            eye.ToolTip = hidden ? "پنهان کردن رمز" : "نمایش رمز";
        });
        var passBox = UiKit.FieldBox(UiKit.Icons.Lock, pass, eye, u.FieldH, u.Icon);
        // The plain-text twin shares the same cell and styling as the password box.
        foreach (var c in new Control[] { shown })
        {
            c.BorderThickness = new Thickness(0); c.Background = Brushes.Transparent; c.FontSize = 16; c.Foreground = UiKit.Ink;
            c.Padding = new Thickness(8, 10, 8, 10); c.VerticalContentAlignment = VerticalAlignment.Center; c.FlowDirection = FlowDirection.LeftToRight;
        }
        if (passBox.Child is Grid pg)
        {
            // FieldBox styled the password box inside its own grid; move it next to its plain-text twin.
            pg.Children.Remove(pass);
            passHost.Children.Add(pass);
            passHost.Children.Add(shown);
            Grid.SetColumn(passHost, 1);
            pg.Children.Add(passHost);
        }
        string Secret() => shown.Visibility == Visibility.Visible ? shown.Text : pass.Password;
        card.Children.Add(passBox);

        var err = UiKit.Text(error ?? "", 14, false, UiKit.Danger);
        var errRow = new Border
        {
            Background = UiKit.DangerSoft,
            CornerRadius = new CornerRadius(12),
            Padding = new Thickness(12, 10, 12, 10),
            Margin = new Thickness(0, 12, 0, 0),
            Visibility = string.IsNullOrWhiteSpace(error) && _config.HasBackend ? Visibility.Collapsed : Visibility.Visible
        };
        if (string.IsNullOrWhiteSpace(error) && !_config.HasBackend) err.Text = LoginLogic.MsgNoBackend;
        var errGrid = new Grid();
        errGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        errGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        var alert = UiKit.Icon(UiKit.Icons.Alert, UiKit.Danger, 20);
        alert.VerticalAlignment = VerticalAlignment.Top;
        alert.Margin = new Thickness(0, 2, 0, 0);
        errGrid.Children.Add(alert);
        err.Margin = new Thickness(8, 0, 0, 0);
        Grid.SetColumn(err, 1);
        errGrid.Children.Add(err);
        errRow.Child = errGrid;
        card.Children.Add(errRow);
        card.Children.Add(UiKit.Gap(12));

        var checking = UiKit.Text(LoginLogic.MsgCheckingHint, 13, false, UiKit.Muted);
        checking.TextAlignment = TextAlignment.Center;
        checking.Margin = new Thickness(0, 8, 0, 0);
        checking.Visibility = Visibility.Collapsed;
        Button go = null!;
        async void Submit()
        {
            if (!go.IsEnabled) return;
            go.IsEnabled = false;
            go.Content = LoginLogic.MsgChecking;
            errRow.Visibility = Visibility.Collapsed;
            checking.Visibility = Visibility.Visible;
            var typedUser = user.Text;
            var typedPass = Secret();
            var outcome = await Task.Run(() => LoginLogic.Attempt(typedUser, typedPass, _config.HasBackend, (u, p) =>
            {
                using var api = new ApiClient(_config.BackendUrl);
                return api.LoginAsync(u, p).GetAwaiter().GetResult();
            }));
            if (outcome is LoginLogic.Outcome.Rejected rejected)
            {
                err.Text = rejected.Message;
                errRow.Visibility = Visibility.Visible;
                checking.Visibility = Visibility.Collapsed;
                go.IsEnabled = true;
                go.Content = "ورود";
                return;
            }
            Accept(typedUser, typedPass, ((LoginLogic.Outcome.Ok)outcome).AccountJson);
        }
        go = UiKit.Primary("ورود", Submit, null, u.ButtonFont + 1, u.ButtonH + 4);
        go.IsDefault = true;
        card.Children.Add(go);
        card.Children.Add(checking);

        var cardBox = UiKit.CardBox(card, 22, u.LoginCardPad);
        cardBox.Margin = new Thickness(18, -44, 18, 0);
        root.Children.Add(cardBox);

        if (_config.HasBackend)
        {
            var buy = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0, 14, 0, 0) };
            var q = UiKit.Text("حساب ندارید؟", 14, false, UiKit.Muted);
            q.VerticalAlignment = VerticalAlignment.Center;
            buy.Children.Add(q);
            buy.Children.Add(UiKit.Link("خرید اشتراک", () => ShowBuy(Shop.New)));
            root.Children.Add(buy);
        }
        var ver = UiKit.Text(VersionLabel(), 12, false, UiKit.Faint);
        ver.TextAlignment = TextAlignment.Center;
        ver.Margin = new Thickness(0, 22, 0, 4);
        root.Children.Add(ver);
        root.Children.Add(CopyrightLine());

        if (NeedsSqueeze(root)) { ShowLogin(error); return; }
        SetScreen(PageHost(root));
        _refit = () => ShowLogin(err.Text.Length > 0 && errRow.Visibility == Visibility.Visible ? err.Text : null);
        _refitHeight = PaneHeight();
        if (!_preview)
            Dispatcher.BeginInvoke(DispatcherPriority.Input, new Action(() => { if (string.IsNullOrEmpty(user.Text)) user.Focus(); else pass.Focus(); }));
    }

    (string Text, Brush Fg, Brush Bg) StatusChip() => _phase switch
    {
        "connected" => ("متصل", UiKit.Teal, UiKit.TealSoft),
        "connecting" => ("در حال اتصال", UiKit.Amber, UiKit.AmberSoft),
        "stopping" => ("در حال قطع", UiKit.Muted, UiKit.IdleSoft),
        "failed" => ("اتصال ناموفق", UiKit.Danger, UiKit.DangerSoft),
        _ => ("قطع", UiKit.Muted, UiKit.IdleSoft)
    };

    /// <summary>Compact failure card: headline, one-line reason, one-line technical detail, two links.</summary>
    Border FailCard(UiKit.Layout u, JsonElement? acc)
    {
        var box = new StackPanel();
        var head = new Grid();
        head.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        head.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        head.Children.Add(UiKit.Head(UiKit.Icons.Alert, UiKit.Danger, ConnectText.Headline(_fail!.Value), u.Title, UiKit.Danger));
        box.Children.Add(head);
        var whyText = _fail == FailKind.WrongVersion && acc != null
            ? ConnectText.WrongVersion(JsonOpt.Str(acc.Value, "group"), _config.ServerGroup)
            : ConnectText.Failure(_fail.Value);
        var why = BidiText(whyText, u.Body, UiKit.Ink);
        why.Margin = new Thickness(0, 4, 0, 0);
        why.MaxHeight = Math.Ceiling(u.Body * 1.75 * 2);
        why.TextTrimming = TextTrimming.CharacterEllipsis;
        box.Children.Add(why);
        // One row: technical detail (one line, full text in the tooltip and on the log page) + links.
        var links = new Grid { Margin = new Thickness(0, 4, 0, 0) };
        links.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        links.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        links.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        var detail = LoginLogic.Redact(_detail ?? "", _pass ?? "").Trim();
        if (detail.Length > 0)
        {
            var first = detail.Split('\n')[0].Trim();
            var dt = BidiText(first, u.Small, UiKit.Muted);
            dt.TextWrapping = TextWrapping.NoWrap;
            dt.TextTrimming = TextTrimming.CharacterEllipsis;
            dt.VerticalAlignment = VerticalAlignment.Center;
            dt.Margin = new Thickness(0, 0, 8, 0);
            dt.ToolTip = ConnectText.Clip(detail);
            links.Children.Add(dt);
        }
        var more = UiKit.Link("جزئیات", ShowLog, UiKit.Danger, u.Small + 0.5);
        more.VerticalAlignment = VerticalAlignment.Center;
        more.MinHeight = 30;
        Grid.SetColumn(more, 1);
        links.Children.Add(more);
        if (ConnectText.SuggestsOtherServer(_fail.Value))
        {
            var other = UiKit.Link("سرور دیگر", () => { if (_serverMenu != null) { _serverMenu.Focus(); _serverMenu.IsDropDownOpen = true; } }, UiKit.Teal, u.Small + 0.5);
            other.VerticalAlignment = VerticalAlignment.Center;
            other.MinHeight = 30;
            Grid.SetColumn(other, 2);
            links.Children.Add(other);
        }
        box.Children.Add(links);
        return new Border
        {
            Background = UiKit.DangerSoft,
            BorderBrush = UiKit.DangerLine,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(u.CardRadius),
            Padding = new Thickness(u.CardPad, u.CardPad - 2, u.CardPad, u.CardPad - 2),
            Child = box,
            UseLayoutRounding = true,
            SnapsToDevicePixels = true
        };
    }

    /// <summary>Text that contains Persian/Arabic letters is laid out right-to-left (so a Latin word such as
    /// ViraNet stays in its place in the sentence); pure Latin text (OpenVPN messages) left-to-right.</summary>
    static TextBlock BidiText(string text, double size, Brush color)
    {
        var rtl = Bidi.HasRtl(text);
        var block = UiKit.Text(text, size, false, color);
        block.FlowDirection = rtl ? FlowDirection.RightToLeft : FlowDirection.LeftToRight;
        block.TextAlignment = TextAlignment.Left; // = start edge for the chosen direction
        if (!rtl) block.FontFamily = new FontFamily("Consolas");
        return block;
    }

    string DetailText() => _phase switch
    {
        "connected" => "ترافیک رایانه از تونل امن viranet عبور می‌کند.",
        "connecting" => ConnectText.Progress(null),
        "stopping" => "در حال بستن تونل…",
        "failed" => "برای تلاش دوباره، دکمه را بزنید.",
        _ => "برای اتصال، دکمه را بزنید."
    };

    void ShowHome()
    {
        var rows = CurrentRows();
        JsonDocument? doc = null;
        JsonElement? acc = null;
        if (!string.IsNullOrEmpty(_account))
        {
            try { doc = JsonDocument.Parse(_account); acc = doc.RootElement; } catch (JsonException) { }
        }
        try
        {
            var extra = string.IsNullOrWhiteSpace(_rejected) ? 0 : 1;
            var u = UiKit.Layout.For(PaneHeight() - _layoutSqueeze, extra);
            var col = UiKit.Column(u.PadH, u.PadTop, u.PadBottom);

            // Top bar: brand + about
            var bar = new Grid { MinHeight = u.Bar };
            bar.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            bar.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            bar.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var brandRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            brandRow.Children.Add(UiKit.Mark(u.Mark));
            var brand = UiKit.Text(_config.AppName, u.Brand, true, UiKit.Navy);
            brand.VerticalAlignment = VerticalAlignment.Center;
            brand.Margin = new Thickness(10, 0, 10, 0);
            brandRow.Children.Add(brand);
            bar.Children.Add(brandRow);
            var info = UiKit.IconButton(UiKit.Icons.Info, UiKit.Muted, "درباره و به‌روزرسانی", ShowAbout, u.Icon, u.Bar);
            Grid.SetColumn(info, 2);
            bar.Children.Add(info);
            col.Children.Add(bar);

            // Background check said «wrong password / not allowed»: explain and offer «ورود دوباره».
            if (!string.IsNullOrWhiteSpace(_rejected))
            {
                var warn = new StackPanel();
                warn.Children.Add(UiKit.Head(UiKit.Icons.Alert, UiKit.Danger, LoginLogic.MsgRejectedTitle, 15.5, UiKit.Danger));
                var why = UiKit.Text(_rejected, 14, false, UiKit.Ink);
                why.Margin = new Thickness(0, 6, 0, 10);
                warn.Children.Add(why);
                warn.Children.Add(UiKit.Primary(LoginLogic.Relogin, Relogin, UiKit.Danger, u.ButtonFont, u.ButtonH));
                var warnBox = UiKit.CardBox(warn, u.HeroRadius, u.CardPad);
                warnBox.Background = UiKit.DangerSoft;
                warnBox.Margin = new Thickness(0, 0, 0, 10);
                col.Children.Add(warnBox);
            }
            col.Children.Add(UiKit.Gap(Math.Max(0, u.Gap - 4)));

            // Status chip + big round button
            var chosen = rows.FirstOrDefault(r => r.Id == PreferredServer(rows));
            var ready = chosen != null && chosen.Connectable && AccountUsable(acc);
            var live = _phase is "connected" or "connecting";
            var hero = new StackPanel { HorizontalAlignment = HorizontalAlignment.Stretch };
            var (chipText, chipFg, chipBg) = StatusChip();
            var chipRow = new StackPanel { Orientation = Orientation.Horizontal };
            chipRow.Children.Add(UiKit.Dot(chipFg, 8));
            var chipLabel = UiKit.Text(chipText, u.ChipFont, true, chipFg);
            chipLabel.Margin = new Thickness(8, 0, 0, 0);
            chipLabel.VerticalAlignment = VerticalAlignment.Center;
            chipRow.Children.Add(chipLabel);
            hero.Children.Add(new Border
            {
                Background = chipBg,
                CornerRadius = new CornerRadius(50),
                Padding = new Thickness(14, 5, 14, 5),
                HorizontalAlignment = HorizontalAlignment.Center,
                Child = chipRow
            });
            hero.Children.Add(UiKit.Gap(u.Gap + 2));

            Brush ringColor = _phase switch { "connected" => UiKit.TealSoft, "connecting" => UiKit.AmberSoft, "failed" => UiKit.DangerSoft, _ => UiKit.IdleSoft };
            Brush coreColor = _phase switch { "connected" => UiKit.Teal, "connecting" => UiKit.Amber, "stopping" => UiKit.Faint, _ => UiKit.Navy };
            var frame = new Grid { Width = u.Frame, Height = u.Frame, HorizontalAlignment = HorizontalAlignment.Center };
            var ring = new System.Windows.Shapes.Ellipse { Width = u.Ring, Height = u.Ring, Fill = ringColor, RenderTransformOrigin = new Point(0.5, 0.5) };
            frame.Children.Add(ring);
            var coreContent = new StackPanel { HorizontalAlignment = HorizontalAlignment.Center };
            var power = UiKit.Icon(UiKit.Icons.Power, Brushes.White, u.Power);
            power.HorizontalAlignment = HorizontalAlignment.Center;
            coreContent.Children.Add(power);
            var coreLabel = UiKit.Text(ConnectLabel(), u.CoreLabel, true, Brushes.White);
            coreLabel.TextAlignment = TextAlignment.Center;
            coreLabel.Margin = new Thickness(0, 4, 0, 0);
            coreContent.Children.Add(coreLabel);
            var core = new Button
            {
                Width = u.Core,
                Height = u.Core,
                Background = coreColor,
                Content = coreContent,
                Cursor = System.Windows.Input.Cursors.Hand,
                Style = (Style)Application.Current.Resources["VnCircle"],
                IsEnabled = _phase != "stopping" && (live || ready),
                ToolTip = live ? "قطع اتصال" : "اتصال"
            };
            System.Windows.Automation.AutomationProperties.SetName(core, live ? "قطع اتصال" : "اتصال");
            core.Click += (_, _) =>
            {
                if (_phase is "connecting" or "connected") Disconnect();
                else if (_phase != "stopping") Connect();
            };
            frame.Children.Add(core);
            hero.Children.Add(frame);
            if (_phase == "connecting" && !_preview)
            {
                var scale = new ScaleTransform(1, 1);
                ring.RenderTransform = scale;
                var pulse = new DoubleAnimation(0.92, 1.04, TimeSpan.FromMilliseconds(900)) { AutoReverse = true, RepeatBehavior = RepeatBehavior.Forever };
                scale.BeginAnimation(ScaleTransform.ScaleXProperty, pulse);
                scale.BeginAnimation(ScaleTransform.ScaleYProperty, pulse);
            }
            hero.Children.Add(UiKit.Gap(u.Gap));
            var name = UiKit.Text(chosen == null ? "" : ServerName(chosen), u.NameFont, true, UiKit.Ink);
            name.TextAlignment = TextAlignment.Center;
            hero.Children.Add(name);
            _statusLine = UiKit.Text(DetailText(), u.StatusFont, false, UiKit.Muted);
            _statusLine.TextAlignment = TextAlignment.Center;
            _statusLine.Margin = new Thickness(0, 2, 0, 0);
            hero.Children.Add(_statusLine);
            if (chosen != null && !chosen.Connectable)
            {
                var np = UiKit.Text(ConnectText.Failure(FailKind.NoProfile), u.StatusFont, false, UiKit.Danger);
                np.TextAlignment = TextAlignment.Center;
                hero.Children.Add(np);
            }
            col.Children.Add(UiKit.CardBox(hero, u.HeroRadius, u.HeroPad));

            // While failed, a compact error card takes the traffic card's place (traffic is "—" anyway),
            // so the power button and fonts keep their size.
            col.Children.Add(UiKit.Gap(u.Section));
            if (_phase == "failed" && _fail != null)
            {
                _downValue = _upValue = _downUnit = _upUnit = _downTotal = _upTotal = _tunnelBlock = _exitBlock = null;
                col.Children.Add(FailCard(u, acc));
            }
            else
            {
                var stats = new StackPanel();
                var grid = new Grid();
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(10) });
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                var down = Tile(UiKit.Icons.Down, UiKit.Teal, "دریافت", u, out _downValue, out _downUnit, out _downTotal);
                var up = Tile(UiKit.Icons.Up, UiKit.Navy, "ارسال", u, out _upValue, out _upUnit, out _upTotal);
                grid.Children.Add(down);
                Grid.SetColumn(up, 2);
                grid.Children.Add(up);
                stats.Children.Add(grid);
                stats.Children.Add(UiKit.Gap(u.Gap));
                var ipRow = new Grid { Margin = new Thickness(4, 0, 4, 0) };
                ipRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                ipRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                ipRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                ipRow.Children.Add(UiKit.Icon(UiKit.Icons.Shield, UiKit.Teal, u.Icon - 2));
                var ipLabel = UiKit.Text("آی‌پی تونل", u.Body, false, UiKit.Muted);
                ipLabel.Margin = new Thickness(8, 0, 0, 0);
                ipLabel.VerticalAlignment = VerticalAlignment.Center;
                Grid.SetColumn(ipLabel, 1);
                ipRow.Children.Add(ipLabel);
                _tunnelBlock = UiKit.Ltr("—", u.NameFont, true, UiKit.Ink);
                _tunnelBlock.VerticalAlignment = VerticalAlignment.Center;
                Grid.SetColumn(_tunnelBlock, 2);
                ipRow.Children.Add(_tunnelBlock);
                stats.Children.Add(ipRow);
                _exitBlock = null;
                if (_phase == "connected")
                {
                    stats.Children.Add(UiKit.Gap(4));
                    _exitBlock = UiKit.Text(_exitLine ?? "در حال پیدا کردن شهر…", u.NameFont, _exitLine != null, UiKit.Ink);
                    _exitBlock.FlowDirection = FlowDirection.LeftToRight;
                    _exitBlock.Margin = new Thickness(6, 0, 4, 0);
                    _exitBlock.VerticalAlignment = VerticalAlignment.Center;
                    _exitFlag = new Image { Height = 16, Width = 24, Stretch = Stretch.Uniform, VerticalAlignment = VerticalAlignment.Center };
                    RenderOptions.SetBitmapScalingMode(_exitFlag, BitmapScalingMode.HighQuality);
                    ShowFlag();
                    var exitRow = new StackPanel { Orientation = Orientation.Horizontal, FlowDirection = FlowDirection.LeftToRight, HorizontalAlignment = HorizontalAlignment.Right };
                    exitRow.Children.Add(_exitFlag);
                    exitRow.Children.Add(_exitBlock);
                    stats.Children.Add(exitRow);
                }
                col.Children.Add(UiKit.CardBox(stats, u.CardRadius, u.CardPad));
            }

            // One compact server menu
            col.Children.Add(UiKit.Gap(u.Section));
            var sv = new StackPanel();
            _serverMenu = null;
            var wireGuard = acc != null && Servers.IsWireGuard(acc.Value);
            var unknownGroup = acc != null && _config.Unified && Servers.GroupForAccount(acc.Value, _settings.SessionGroup) == null;
            if (wireGuard || unknownGroup)
            {
                sv.Children.Add(UiKit.Text(wireGuard ? "سرویس WireGuard" : "نوع سرویس مشخص نیست", 15, true, UiKit.Danger));
                var msg = UiKit.Text(wireGuard ? LoginLogic.MsgWireGuard : LoginLogic.MsgUnknownGroup, 14, false, UiKit.Ink);
                msg.Margin = new Thickness(0, 4, 0, 10);
                sv.Children.Add(msg);
                sv.Children.Add(UiKit.Primary(LoginLogic.Relogin, Relogin, UiKit.Danger));
            }
            else if (rows.Count == 0)
            {
                sv.Children.Add(UiKit.Text("سرورها", 15, true, UiKit.Ink));
                sv.Children.Add(UiKit.Text("سروری برای این نسخه ثبت نشده است.", 14, false, UiKit.Danger));
            }
            else
            {
                var row = new Grid();
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                var l = UiKit.Text("سرورها", u.Body, true, UiKit.Navy);
                l.VerticalAlignment = VerticalAlignment.Center;
                l.Margin = new Thickness(0, 0, 10, 0);
                row.Children.Add(l);
                var combo = new ComboBox();
                System.Windows.Automation.AutomationProperties.SetName(combo, "انتخاب سرور");
                var prefer = PreferredServer(rows);
                foreach (var r in rows)
                {
                    var item = new ComboBoxItem { Content = ServerName(r), Tag = r.Id };
                    combo.Items.Add(item);
                    if (r.Id == prefer) combo.SelectedItem = item;
                }
                if (combo.SelectedIndex < 0 && combo.Items.Count > 0) combo.SelectedIndex = 0;
                if (combo.SelectedItem is ComboBoxItem selected && selected.Tag is int sid) _serverId = sid;
                combo.SelectionChanged += (_, _) =>
                {
                    if (combo.SelectedItem is not ComboBoxItem item || item.Tag is not int id || id == _serverId) return;
                    _serverId = id;
                    if (!_preview) { _settings.LastServerId = id; _settings.Save(); }
                    // Same as Android: a live tunnel moves to the new server right away.
                    if (_phase is "connected" or "connecting") { Disconnect(); Connect(); }
                    else
                    {
                        if (_phase == "failed") { _phase = "idle"; _fail = null; _detail = null; }
                        ShowHome();
                    }
                };
                _serverMenu = combo;
                Grid.SetColumn(combo, 1);
                row.Children.Add(combo);
                sv.Children.Add(row);
            }
            col.Children.Add(UiKit.CardBox(sv, u.CardRadius - 2, u.CardPadSm));

            // Tunnel apps card
            col.Children.Add(UiKit.Gap(u.Section));
            col.Children.Add(TunnelAppsCard(u));

            // Account
            col.Children.Add(UiKit.Gap(u.Section));
            var accBox = new StackPanel();
            var who = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                VerticalAlignment = VerticalAlignment.Center,
                // Left is the start edge once the window's right-to-left flow mirrors it, so the pair sits on the right.
                HorizontalAlignment = HorizontalAlignment.Left,
                FlowDirection = FlowDirection.RightToLeft
            };
            var whoIcon = UiKit.Icon(UiKit.Icons.User, UiKit.Navy, u.Icon);
            whoIcon.VerticalAlignment = VerticalAlignment.Center;
            who.Children.Add(whoIcon);
            var whoName = UiKit.Ltr(_user ?? "", u.NameFont, true, UiKit.Ink);
            // The name is left-to-right, so the gap sits on its physical right, against the icon.
            whoName.Margin = new Thickness(0, 0, 10, 0);
            whoName.VerticalAlignment = VerticalAlignment.Center;
            who.Children.Add(whoName);
            accBox.Children.Add(who);
            if (acc != null)
            {
                var a = acc.Value;
                var offline = a.TryGetProperty("offline", out var off) && off.ValueKind == JsonValueKind.True;
                var status = JsonOpt.Str(a, "status");
                var expire = JsonOpt.Str(a, "expire_at_jalali");
                if (!offline && (status.Length > 0 || expire.Length > 0))
                {
                    var head = new List<string>();
                    if (status.Length > 0) head.Add("اشتراک: " + status);
                    if (a.TryGetProperty("status_badges", out var badges) && badges.ValueKind == JsonValueKind.Array)
                        foreach (var b in badges.EnumerateArray())
                        {
                            var s = b.ValueKind == JsonValueKind.String ? (b.GetString() ?? "").Trim() : "";
                            if (s.Length > 0 && s != status) head.Add(s);
                        }
                    var when = new List<string>();
                    if (expire.Length > 0) when.Add("انقضا: " + Fmt.JalaliDate(expire));
                    var days = JsonOpt.Str(a, "remaining_days");
                    if (days.Length > 0) when.Add(Fmt.Fa(days) + " روز مانده");
                    var color = status == "فعال" ? UiKit.Teal : UiKit.Muted;
                    if (head.Count > 0)
                    {
                        var line = UiKit.Text(string.Join("  ·  ", head), u.Body, false, color);
                        line.Margin = new Thickness(0, 6, 0, 0);
                        accBox.Children.Add(line);
                    }
                    if (when.Count > 0)
                    {
                        var line = UiKit.Text(string.Join("  ·  ", when), u.Body, false, color);
                        line.Margin = new Thickness(0, 2, 0, 0);
                        accBox.Children.Add(line);
                    }
                }
                var hints = LoginLogic.ReadHints(_account);
                if (hints.Expired || hints.Inactive)
                {
                    var h = UiKit.Text(ConnectText.Failure(hints.Expired ? FailKind.Expired : FailKind.Inactive), 13.5, true, UiKit.Danger);
                    h.Margin = new Thickness(0, 6, 0, 0);
                    accBox.Children.Add(h);
                }
                var backendGroup = JsonOpt.Str(a, "group");
                if (!offline && !_config.Unified && backendGroup.Length > 0 && !Servers.BackendMatches(backendGroup, _config.ServerGroup, false))
                {
                    var wv = UiKit.Text(ConnectText.WrongVersion(backendGroup, _config.ServerGroup), 13.5, true, UiKit.Danger);
                    wv.Margin = new Thickness(0, 6, 0, 0);
                    accBox.Children.Add(wv);
                }
            }
            accBox.Children.Add(UiKit.Gap(u.Gap));
            var actions = new Grid();
            actions.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            actions.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(10) });
            actions.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            var logout = UiKit.IconLabelButton(UiKit.Icons.Logout, LoginLogic.Logout, UiKit.Danger, ConfirmLogout, u.ButtonFont, u.ButtonH);
            if (_config.HasBackend)
            {
                actions.Children.Add(UiKit.Secondary("تمدید اشتراک", () => ShowBuy(Shop.Renew), null, u.ButtonFont, u.ButtonH));
                Grid.SetColumn(logout, 2);
            }
            else Grid.SetColumnSpan(logout, 3);
            actions.Children.Add(logout);
            accBox.Children.Add(actions);
            col.Children.Add(UiKit.CardBox(accBox, u.CardRadius, u.CardPad));

            // Version and the connection log. The home screen never scrolls, so this line must fit
            // inside the window with a gap above the bottom edge. The shared link is 40 DIP tall;
            // that extra height is what cut the words off.
            var foot = new StackPanel
            {
                HorizontalAlignment = HorizontalAlignment.Center,
                Margin = new Thickness(12, Math.Max(4, u.Gap - 2), 12, BottomInset)
            };
            var footRow = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Center
            };
            var ver = UiKit.Text(VersionLabel() + "  ·  ", u.Small, false, UiKit.Faint);
            ver.VerticalAlignment = VerticalAlignment.Center;
            ver.TextWrapping = TextWrapping.NoWrap;
            footRow.Children.Add(ver);
            var logLink = UiKit.Link("گزارش اتصال", ShowLog, UiKit.Muted, 12.5);
            logLink.MinHeight = 0;
            logLink.Padding = new Thickness(8, 2, 8, 2);
            logLink.VerticalAlignment = VerticalAlignment.Center;
            footRow.Children.Add(logLink);
            foot.Children.Add(footRow);
            foot.Children.Add(CopyrightLine());
            col.Children.Add(foot);

            if (NeedsSqueeze(col)) { ShowHome(); return; }
            SetScreen(PageHost(col));
            _refit = ShowHome;
            _refitHeight = PaneHeight();
            PaintRates();
        }
        finally { doc?.Dispose(); }
    }

    /// <summary>Client area width of the fixed-size window; pages are laid out for it and only shrink, never scroll.</summary>
    const double ContentWidth = 500;

    /// <summary>Everything OpenVPN and the tunnel service reported for the recent attempts (password removed).</summary>
    void ShowLog()
    {
        var col = SubPage("گزارش اتصال", () => { if (_user != null) ShowHome(); else ShowLogin(null); });
        string text;
        lock (_log) text = _log.Count == 0 ? "هنوز گزارشی نیست. یک بار «اتصال» را بزنید." : string.Join("\n", _log.Select(Bidi.EmbedRtl));
        text = LoginLogic.Redact(text, _pass ?? "");
        if (_config.KeyPassphrase.Length > 0) text = text.Replace(_config.KeyPassphrase, "***");
        var box = new TextBox
        {
            Text = text,
            IsReadOnly = true,
            BorderThickness = new Thickness(0),
            Background = Brushes.Transparent,
            FontFamily = new FontFamily("Consolas"),
            FontSize = 12,
            Foreground = UiKit.Ink,
            TextWrapping = TextWrapping.Wrap,
            FlowDirection = FlowDirection.LeftToRight,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
            AcceptsReturn = true
        };
        var page = new Grid { Background = UiKit.Paper, UseLayoutRounding = true, SnapsToDevicePixels = true };
        page.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        page.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        page.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        // `col` is only the back-arrow header; the log box fills the remaining height and scrolls inside itself.
        page.Children.Add(col);
        var logCard = UiKit.CardBox(box, 18, 12);
        logCard.Margin = new Thickness(16, 0, 16, 0);
        Grid.SetRow(logCard, 1);
        page.Children.Add(logCard);
        var copy = UiKit.Secondary("کپی گزارش برای پشتیبانی", CopyConnectionLog);
        copy.Margin = new Thickness(16, 10, 16, 0);
        var bottom = new StackPanel { Margin = new Thickness(0, 0, 0, 8) };
        bottom.Children.Add(copy);
        bottom.Children.Add(CopyrightLine());
        Grid.SetRow(bottom, 2);
        page.Children.Add(bottom);
        SetScreen(page);
        box.Loaded += (_, _) => box.ScrollToEnd();
    }

    bool AccountUsable(JsonElement? acc)
    {
        if (acc == null) return true;
        if (Servers.IsWireGuard(acc.Value)) return false;
        return !(_config.Unified && Servers.GroupForAccount(acc.Value, _settings.SessionGroup) == null);
    }

    int PreferredServer(IReadOnlyList<ServerRow> rows)
    {
        if (_serverId != 0 && rows.Any(r => r.Id == _serverId)) return _serverId;
        var last = _settings.LastServerId;
        if (last != null && rows.Any(r => r.Id == last.Value)) return last.Value;
        return rows.Count > 0 ? rows[0].Id : 0;
    }

    static string ServerName(ServerRow r) => string.IsNullOrEmpty(r.Name) ? "سرور " + Fmt.Fa(r.Id) : r.Name;

    static Border Tile(string icon, Brush tint, string title, UiKit.Layout u, out TextBlock value, out TextBlock unit, out TextBlock total)
    {
        var box = new StackPanel();
        var h = new StackPanel { Orientation = Orientation.Horizontal };
        var dot = new Grid { Width = u.Icon + 6, Height = u.Icon + 6 };
        dot.Children.Add(UiKit.Dot(Brushes.White, u.Icon + 6));
        var ic = UiKit.Icon(icon, tint, u.Icon - 2);
        ic.HorizontalAlignment = HorizontalAlignment.Center;
        dot.Children.Add(ic);
        h.Children.Add(dot);
        var t = UiKit.Text(title, u.Small + 0.5, true, UiKit.Muted);
        t.Margin = new Thickness(8, 0, 0, 0);
        t.VerticalAlignment = VerticalAlignment.Center;
        h.Children.Add(t);
        box.Children.Add(h);
        value = new TextBlock { Text = "—", FontSize = u.TileValue, FontWeight = FontWeights.Bold, Foreground = UiKit.Ink, UseLayoutRounding = true };
        unit = new TextBlock { Text = "", FontSize = u.Small, Foreground = UiKit.Muted, Margin = new Thickness(4, 0, 0, 0), VerticalAlignment = VerticalAlignment.Bottom };
        var valueRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, u.Gap, 0, 0) };
        valueRow.Children.Add(value);
        valueRow.Children.Add(unit);
        box.Children.Add(valueRow);
        total = UiKit.Text("مجموع: —", u.Small, false, UiKit.Muted);
        box.Children.Add(total);
        return new Border { Background = UiKit.Paper, CornerRadius = new CornerRadius(14), Padding = new Thickness(u.TilePad), Child = box, UseLayoutRounding = true, SnapsToDevicePixels = true };
    }

    UIElement TunnelAppsCard(UiKit.Layout u)
    {
        var sel = SafeSelection();
        var content = new StackPanel();
        content.Children.Add(UiKit.Head(UiKit.Icons.Apps, UiKit.Teal, SplitRules.Title, u.Title, UiKit.Ink));
        var sum = UiKit.Text(SplitRules.Summary(sel, _self), u.Body, false, UiKit.Muted);
        sum.Margin = new Thickness(0, 4, 0, 0);
        content.Children.Add(sum);
        var live = _phase is "connected" or "connecting";
        if (live && SplitRules.NeedsReconnect(_settings.AppliedFingerprint, sel, _self))
        {
            var hint = UiKit.Text(SplitRules.ReconnectHint, u.Body, false, UiKit.Amber);
            hint.Margin = new Thickness(0, 8, 0, 6);
            content.Children.Add(hint);
            content.Children.Add(UiKit.Secondary(SplitRules.ReconnectAction, ReconnectTunnel, UiKit.Amber, u.ButtonFont, u.ButtonH));
        }
        var card = new Button
        {
            Content = content,
            Background = UiKit.Card,
            Padding = new Thickness(u.CardPad + 2),
            Tag = new CornerRadius(u.CardRadius),
            Cursor = System.Windows.Input.Cursors.Hand,
            Style = (Style)Application.Current.Resources["VnCardButton"],
            UseLayoutRounding = true,
            SnapsToDevicePixels = true
        };
        System.Windows.Automation.AutomationProperties.SetName(card, SplitRules.Title);
        card.Click += (_, _) => ShowApps();
        return card;
    }

    SplitRules.Selection SafeSelection()
    {
        try { return _settings.Selection(); }
        catch (Exception) { return SplitRules.Selection.All; }
    }

    void ReconnectTunnel()
    {
        Disconnect();
        Connect();
    }

    void Relogin()
    {
        var name = _user;
        var why = _rejected;
        if (_phase is "connecting" or "connected") Disconnect();
        _user = _pass = _account = null;
        _rejected = null;
        _settings.ClearSession();
        _settings.SessionUser = name;
        _settings.Save();
        ShowLogin(why);
    }

    void AddLog(string line)
    {
        lock (_log)
        {
            _log.Add(DateTime.Now.ToString("HH:mm:ss") + " " + line);
            if (_log.Count > 60) _log.RemoveRange(0, _log.Count - 60);
        }
    }

    void CopyConnectionLog()
    {
        var sb = new System.Text.StringBuilder();
        sb.AppendLine("viranet windows " + AppVersion.Name + " (" + AppVersion.Code + ")");
        sb.AppendLine("OS: " + Environment.OSVersion.VersionString);
        sb.AppendLine("phase: " + _phase + (_fail != null ? " / " + _fail : ""));
        lock (_log)
            foreach (var l in _log) sb.AppendLine(l);
        var text = LoginLogic.Redact(sb.ToString(), _pass ?? "");
        if (_config.KeyPassphrase.Length > 0) text = text.Replace(_config.KeyPassphrase, "***");
        try
        {
            Clipboard.SetText(text);
            _tray.Balloon("viranet", "گزارش اتصال کپی شد. آن را برای پشتیبانی بفرستید.");
        }
        catch (Exception) { }
    }

    void ShowApps()
    {
        var selection = SafeSelection();
        var mode = selection.Mode;
        var picked = new HashSet<string>(selection.Exes, StringComparer.OrdinalIgnoreCase);
        var col = SubPage(SplitRules.Title, ShowHome);
        col.Children.Add(UiKit.Text("مشخص کنید کدام برنامه‌ها از تونل بروند و کدام مستقیم.", 14, false, UiKit.Muted));
        col.Children.Add(UiKit.Gap(12));
        var listHint = UiKit.Text(SplitRules.ListHint(mode), 13.5, true, UiKit.Teal);
        var count = UiKit.Text("", 12.5, false, UiKit.Faint);

        var banner = new Border { Background = UiKit.AmberSoft, CornerRadius = new CornerRadius(14), Padding = new Thickness(14, 12, 14, 12), Visibility = Visibility.Collapsed };
        var bannerCol = new StackPanel();
        bannerCol.Children.Add(UiKit.Text(SplitRules.ReconnectHint, 13.5, false, UiKit.Amber));
        var again = UiKit.Secondary(SplitRules.ReconnectAction, () => { ReconnectTunnel(); ShowHome(); }, UiKit.Amber);
        again.Margin = new Thickness(0, 8, 0, 0);
        bannerCol.Children.Add(again);
        banner.Child = bannerCol;
        SplitRules.Selection Current() => new(mode, new HashSet<string>(picked, StringComparer.OrdinalIgnoreCase));
        void UpdateBanner()
        {
            var live = _phase is "connected" or "connecting";
            banner.Visibility = live && SplitRules.NeedsReconnect(_settings.AppliedFingerprint, Current(), _self) ? Visibility.Visible : Visibility.Collapsed;
        }

        var chromes = new List<(SplitMode Mode, Button Row, System.Windows.Shapes.Ellipse Dot)>();
        var rows = new List<(SplitRules.AppEntry App, Border Root, CheckBox Box)>();
        var mute = false;
        void PaintModes()
        {
            foreach (var (m, row, dot) in chromes)
            {
                var on = m == mode;
                row.Background = on ? UiKit.TealSoft : UiKit.Card;
                row.BorderBrush = on ? UiKit.Teal : UiKit.Line;
                row.BorderThickness = new Thickness(on ? 2 : 1);
                dot.Fill = on ? UiKit.Teal : Brushes.Transparent;
                dot.Stroke = on ? UiKit.Teal : UiKit.Faint;
            }
            listHint.Text = SplitRules.ListHint(mode);
        }
        bool CheckedFor(SplitRules.AppEntry app) => app.Self ? mode != SplitMode.Except : picked.Contains(SplitRules.NormalizeExe(app.Path));
        void RepaintChecks()
        {
            mute = true;
            foreach (var r in rows) r.Box.IsChecked = CheckedFor(r.App);
            mute = false;
            foreach (var r in rows) r.Root.Background = !r.App.Self && picked.Contains(SplitRules.NormalizeExe(r.App.Path)) ? UiKit.TealSoft : Brushes.Transparent;
        }
        void Save()
        {
            if (!_preview) SaveSplit(mode, picked);
            UpdateBanner();
        }
        foreach (var (m, title) in new[] { (SplitMode.All, SplitRules.ModeAll), (SplitMode.Only, SplitRules.ModeOnly), (SplitMode.Except, SplitRules.ModeExcept) })
        {
            var g = new Grid();
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            var dot = new System.Windows.Shapes.Ellipse { Width = 18, Height = 18, StrokeThickness = 2, VerticalAlignment = VerticalAlignment.Center };
            g.Children.Add(dot);
            var tc = new StackPanel { Margin = new Thickness(10, 0, 0, 0) };
            tc.Children.Add(UiKit.Text(title, 15, true, UiKit.Ink));
            var d = UiKit.Text(SplitRules.ModeDetail(m), 13, false, UiKit.Muted);
            d.Margin = new Thickness(0, 2, 0, 0);
            tc.Children.Add(d);
            Grid.SetColumn(tc, 1);
            g.Children.Add(tc);
            var row = new Button
            {
                Content = g,
                Padding = new Thickness(12),
                Tag = new CornerRadius(14),
                Cursor = System.Windows.Input.Cursors.Hand,
                Style = (Style)Application.Current.Resources["VnCardButton"],
                Margin = new Thickness(0, 0, 0, 8)
            };
            System.Windows.Automation.AutomationProperties.SetName(row, title);
            var mm = m;
            row.Click += (_, _) =>
            {
                if (mode == mm) return;
                mode = mm;
                Save();
                PaintModes();
                RepaintChecks();
            };
            chromes.Add((m, row, dot));
            col.Children.Add(row);
        }
        PaintModes();
        col.Children.Add(banner);
        col.Children.Add(UiKit.Gap(8));
        col.Children.Add(UiKit.Text(SplitRules.SelfReason, 13, false, UiKit.Muted));
        var fresh = UiKit.Text("اتصال تازه همین انتخاب را به کار می‌برد.", 13, false, UiKit.Muted);
        fresh.Margin = new Thickness(0, 2, 0, 0);
        col.Children.Add(fresh);
        var lim = UiKit.Text(SplitRules.Limitation, 12.5, false, UiKit.Faint);
        lim.Margin = new Thickness(0, 4, 0, 0);
        col.Children.Add(lim);
        col.Children.Add(UiKit.Gap(12));

        var search = new TextBox { FlowDirection = FlowDirection.RightToLeft };
        System.Windows.Automation.AutomationProperties.SetName(search, "جستجوی نام برنامه");
        var placeholder = UiKit.Text("جستجوی نام برنامه", 15, false, UiKit.Faint);
        placeholder.IsHitTestVisible = false;
        placeholder.VerticalAlignment = VerticalAlignment.Center;
        placeholder.Margin = new Thickness(14, 0, 14, 0);
        var searchBorder = new Border { Background = UiKit.Card, BorderBrush = UiKit.FieldLine, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(14), MinHeight = 48 };
        var searchGrid = new Grid();
        search.BorderThickness = new Thickness(0);
        search.Background = Brushes.Transparent;
        search.FontSize = 15;
        search.Padding = new Thickness(12, 10, 12, 10);
        search.VerticalContentAlignment = VerticalAlignment.Center;
        searchGrid.Children.Add(placeholder);
        searchGrid.Children.Add(search);
        searchBorder.Child = searchGrid;
        search.GotKeyboardFocus += (_, _) => { searchBorder.BorderBrush = UiKit.Teal; searchBorder.BorderThickness = new Thickness(2); };
        search.LostKeyboardFocus += (_, _) => { searchBorder.BorderBrush = UiKit.FieldLine; searchBorder.BorderThickness = new Thickness(1); };
        col.Children.Add(searchBorder);
        col.Children.Add(UiKit.Gap(8));
        var system = new CheckBox { Content = SplitRules.ShowSystem, IsChecked = _settings.ShowSystem, Margin = new Thickness(0, 4, 0, 4) };
        col.Children.Add(system);
        col.Children.Add(listHint);
        col.Children.Add(count);
        var empty = UiKit.Text("", 14, false, UiKit.Muted);
        empty.TextAlignment = TextAlignment.Center;
        empty.Margin = new Thickness(0, 18, 0, 8);
        empty.Visibility = Visibility.Collapsed;
        var list = new StackPanel();
        var apps = _preview ? PreviewApps() : InstalledApps.Load(_self);
        void ApplyVisibility()
        {
            var n = 0;
            foreach (var r in rows)
            {
                var show = SplitRules.Shown(r.App, search.Text, system.IsChecked == true);
                r.Root.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
                if (show) n++;
            }
            empty.Visibility = n == 0 ? Visibility.Visible : Visibility.Collapsed;
            empty.Text = string.IsNullOrWhiteSpace(search.Text) ? SplitRules.EmptyList : SplitRules.EmptySearch;
            count.Text = Fmt.Fa(n) + " برنامه در فهرست  ·  " + Fmt.Fa(picked.Count) + " انتخاب‌شده";
            placeholder.Visibility = string.IsNullOrEmpty(search.Text) ? Visibility.Visible : Visibility.Collapsed;
        }
        foreach (var app in apps)
        {
            var g = new Grid { MinHeight = 52 };
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            g.Children.Add(AppIcon(app));
            var names = new StackPanel { Margin = new Thickness(10, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center };
            var title = UiKit.Text(app.Self ? app.Name + " (ویرا‌نت)" : app.Name, 15, true, UiKit.Ink);
            title.TextWrapping = TextWrapping.NoWrap;
            title.TextTrimming = TextTrimming.CharacterEllipsis;
            names.Children.Add(title);
            if (app.Self) names.Children.Add(UiKit.Text("همیشه از تونل", 12, false, UiKit.Faint));
            else
            {
                var path = UiKit.Ltr(app.Path, 12, false, UiKit.Faint);
                path.HorizontalAlignment = HorizontalAlignment.Left;
                path.TextAlignment = TextAlignment.Right;
                path.ToolTip = app.Path;
                names.Children.Add(path);
            }
            Grid.SetColumn(names, 1);
            g.Children.Add(names);
            var box = new CheckBox { IsChecked = CheckedFor(app), IsEnabled = !app.Self, VerticalAlignment = VerticalAlignment.Center };
            System.Windows.Automation.AutomationProperties.SetName(box, app.Self ? SplitRules.SelfReason : "انتخاب " + app.Name);
            Grid.SetColumn(box, 2);
            g.Children.Add(box);
            var rowBorder = new Border { CornerRadius = new CornerRadius(12), Padding = new Thickness(8), Margin = new Thickness(0, 4, 0, 0), Child = g, Background = Brushes.Transparent, Cursor = System.Windows.Input.Cursors.Hand };
            var entry = (app, rowBorder, box);
            rows.Add(entry);
            void Paint() => rowBorder.Background = !app.Self && picked.Contains(SplitRules.NormalizeExe(app.Path)) ? UiKit.TealSoft : Brushes.Transparent;
            box.Checked += (_, _) => { if (mute || app.Self) return; picked.Add(SplitRules.NormalizeExe(app.Path)); Paint(); Save(); ApplyVisibility(); };
            box.Unchecked += (_, _) => { if (mute || app.Self) return; picked.Remove(SplitRules.NormalizeExe(app.Path)); Paint(); Save(); ApplyVisibility(); };
            rowBorder.MouseLeftButtonUp += (_, e) => { if (app.Self || e.OriginalSource is CheckBox) return; box.IsChecked = box.IsChecked != true; };
            Paint();
            list.Children.Add(rowBorder);
        }
        search.TextChanged += (_, _) => ApplyVisibility();
        system.Checked += (_, _) => { if (!_preview) { _settings.ShowSystem = true; _settings.Save(); } ApplyVisibility(); };
        system.Unchecked += (_, _) => { if (!_preview) { _settings.ShowSystem = false; _settings.Save(); } ApplyVisibility(); };
        ApplyVisibility();
        UpdateBanner();
        col.Children.Add(empty);
        col.Children.Add(list);
        col.Children.Add(CopyrightLine());
        SetScreen(UiKit.Scroller(col));
    }

    static readonly Dictionary<string, ImageSource?> IconCache = new(StringComparer.OrdinalIgnoreCase);

    static FrameworkElement AppIcon(SplitRules.AppEntry app)
    {
        ImageSource? src = null;
        if (!IconCache.TryGetValue(app.Path, out src))
        {
            try
            {
                if (File.Exists(app.Path))
                {
                    using var icon = System.Drawing.Icon.ExtractAssociatedIcon(app.Path);
                    if (icon != null)
                    {
                        src = System.Windows.Interop.Imaging.CreateBitmapSourceFromHIcon(icon.Handle, Int32Rect.Empty,
                            System.Windows.Media.Imaging.BitmapSizeOptions.FromEmptyOptions());
                        src.Freeze();
                    }
                }
            }
            catch (Exception) { src = null; }
            IconCache[app.Path] = src;
        }
        if (app.Self) return UiKit.Mark(32);
        if (src != null) return new Image { Source = src, Width = 32, Height = 32, VerticalAlignment = VerticalAlignment.Center, FlowDirection = FlowDirection.LeftToRight };
        var fallback = UiKit.Icon(UiKit.Icons.Apps, UiKit.Muted, 28);
        fallback.Width = 32;
        return fallback;
    }

    void SaveSplit(SplitMode mode, IEnumerable<string> exes)
    {
        _settings.Remember(new SplitRules.Selection(mode, new HashSet<string>(exes, StringComparer.OrdinalIgnoreCase)));
        _settings.Save();
    }

    const string DefaultUserPanelUrl = "https://nvlshop.site/shop";
    const string DefaultSupportTelegram = "https://t.me/silentpingvpn";
    string _userPanelUrl = DefaultUserPanelUrl;
    string _supportUrl = DefaultSupportTelegram;

    static bool IsPanelUrl(string url) =>
        url.StartsWith("https://", StringComparison.OrdinalIgnoreCase) && url.Length <= 300 && !url.Any(char.IsWhiteSpace);

    void RememberClientLinks(JsonElement root)
    {
        var url = JsonOpt.Str(root, "user_panel_url").Trim();
        if (IsPanelUrl(url)) _userPanelUrl = url;
        var telegram = JsonOpt.Str(root, "support_telegram").Trim();
        if (IsPanelUrl(telegram)) _supportUrl = telegram;
    }

    void RefreshClientLinks()
    {
        if (_preview || !_config.HasBackend) return;
        _ = Task.Run(async () =>
        {
            try
            {
                using var api = new ApiClient(_config.BackendUrl);
                var json = await api.ConfigAsync().ConfigureAwait(false);
                using var doc = JsonDocument.Parse(json);
                var root = doc.RootElement.Clone();
                Dispatcher.BeginInvoke(() => RememberClientLinks(root));
            }
            catch (Exception) { }
        });
    }

    string UserPanelUrl() => string.IsNullOrWhiteSpace(_userPanelUrl) ? DefaultUserPanelUrl : _userPanelUrl;

    string SupportUrl() => string.IsNullOrWhiteSpace(_supportUrl) ? DefaultSupportTelegram : _supportUrl;

    void OpenExternalUrl(string url)
    {
        if (string.IsNullOrWhiteSpace(url)) return;
        try { System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(url) { UseShellExecute = true }); }
        catch { }
    }

    void ShowAbout()
    {
        DismissUpdateOffer();
        var col = SubPage("درباره و به‌روزرسانی", () => { if (_user != null) ShowHome(); else ShowLogin(null); });
        var head = new StackPanel { HorizontalAlignment = HorizontalAlignment.Stretch };
        var mark = UiKit.Mark(64);
        mark.HorizontalAlignment = HorizontalAlignment.Center;
        head.Children.Add(mark);
        head.Children.Add(UiKit.Gap(10));
        var brand = UiKit.Text("viranet", 22, true, UiKit.Navy);
        brand.TextAlignment = TextAlignment.Center;
        head.Children.Add(brand);
        var ver = UiKit.Text(VersionLabel() + " · کد " + Fmt.Fa(AppVersion.Code) + " · ویندوز", 14, false, UiKit.Muted);
        ver.TextAlignment = TextAlignment.Center;
        head.Children.Add(ver);
        col.Children.Add(UiKit.CardBox(head, 20, 20));
        col.Children.Add(UiKit.Gap(12));
        _aboutButton = null;
        _aboutStatus = UiKit.Text("", 14.5);
        StopAboutPulse();
        _aboutFraction = -1;
        _aboutDoneCol = new ColumnDefinition { Width = new GridLength(0, GridUnitType.Star) };
        _aboutRestCol = new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) };
        var meter = new Grid { FlowDirection = FlowDirection.LeftToRight, SnapsToDevicePixels = true };
        meter.ColumnDefinitions.Add(_aboutDoneCol);
        meter.ColumnDefinitions.Add(_aboutRestCol);
        var fill = new Border { Background = UiKit.Teal };
        Grid.SetColumn(fill, 0);
        meter.Children.Add(fill);
        _aboutTrack = new Border
        {
            Height = 8,
            Margin = new Thickness(0, 12, 0, 0),
            HorizontalAlignment = HorizontalAlignment.Stretch,
            Background = UiKit.Line,
            CornerRadius = new CornerRadius(4),
            Visibility = Visibility.Collapsed,
            ClipToBounds = true,
            SnapsToDevicePixels = true,
            Child = meter
        };
        var box = new StackPanel();
        box.Children.Add(_aboutStatus);
        box.Children.Add(_aboutTrack);
        if (_config.HasBackend)
        {
            box.Children.Add(UiKit.Gap(12));
            _aboutButton = UiKit.Primary("بررسی به‌روزرسانی", OnAboutUpdateClick);
            box.Children.Add(_aboutButton);
        }
        col.Children.Add(UiKit.CardBox(box, 20, 18));
        var notes = new StackPanel();
        notes.Children.Add(UiKit.Text("توضیحات", 15, true, UiKit.Navy));
        notes.Children.Add(UiKit.Gap(6));
        _aboutNotesBody = UiKit.Text("", 14.5, false, UiKit.Ink);
        notes.Children.Add(_aboutNotesBody);
        _aboutNotesWrap = UiKit.CardBox(notes, 20, 18);
        _aboutNotesWrap.Visibility = Visibility.Collapsed;
        _aboutNotesWrap.Margin = new Thickness(0, 12, 0, 0);
        col.Children.Add(_aboutNotesWrap);
        col.Children.Add(UiKit.Gap(12));
        var actions = new StackPanel();
        actions.Children.Add(UiKit.Primary("پشتیبانی", () => OpenExternalUrl(SupportUrl())));
        actions.Children.Add(UiKit.Gap(10));
        actions.Children.Add(UiKit.Secondary("صفحه کاربری", () => OpenExternalUrl(UserPanelUrl()), UiKit.Navy));
        col.Children.Add(UiKit.CardBox(actions, 20, 18));
        col.Children.Add(CopyrightLine());
        var scroller = UiKit.Scroller(col);
        if (scroller.Content is UIElement page)
        {
            scroller.Content = null;
            var wrap = new Grid();
            wrap.SetBinding(FrameworkElement.WidthProperty, new System.Windows.Data.Binding(nameof(ScrollViewer.ViewportWidth)) { Source = scroller });
            wrap.Children.Add(page);
            scroller.Content = wrap;
        }
        SetScreen(scroller);
        _aboutOpen = true;
        PaintAboutUpdate();
        RefreshClientLinks();
        LoadAboutNotes();
    }

    void ShowReleaseNotes(string notes)
    {
        var card = _aboutNotesWrap;
        var body = _aboutNotesBody;
        if (card == null || body == null) return;
        var text = (notes ?? "").Trim();
        if (text.Length == 0)
        {
            body.Text = "";
            card.Visibility = Visibility.Collapsed;
            return;
        }
        body.Text = text;
        card.Visibility = Visibility.Visible;
    }

    void LoadAboutNotes()
    {
        if (_preview || !_config.HasBackend) return;
        _ = Task.Run(async () =>
        {
            try
            {
                using var api = new ApiClient(_config.BackendUrl);
                var json = await api.VersionAsync(background: true).ConfigureAwait(false);
                var notes = UpdateLogic.ReleaseNotes(json);
                Dispatcher.BeginInvoke(() => ShowReleaseNotes(notes));
            }
            catch (Exception) { }
        });
    }

    void ConfirmLogout()
    {
        // In-window dialog like the Android one: title, body, red «خروج» and «انصراف».
        var overlay = new Grid { Background = UiKit.Alpha(110, UiKit.NavyDeep.Color) };
        var box = new StackPanel();
        box.Children.Add(UiKit.Text(LoginLogic.LogoutTitle, 18, true, UiKit.Ink));
        box.Children.Add(UiKit.Gap(8));
        box.Children.Add(UiKit.Text(LoginLogic.LogoutBody, 14.5, false, UiKit.Muted));
        box.Children.Add(UiKit.Gap(18));
        var row = new Grid();
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(10) });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        var yes = UiKit.Primary(LoginLogic.Logout, () =>
        {
            Root.Children.Remove(overlay);
            Disconnect();
            _user = _pass = _account = null;
            _rejected = null;
            _settings.ClearSession();
            _settings.Save();
            ShowLogin(null);
        }, UiKit.Danger);
        var no = UiKit.Secondary("انصراف", () => Root.Children.Remove(overlay), UiKit.Navy);
        no.IsCancel = true;
        row.Children.Add(yes);
        Grid.SetColumn(no, 2);
        row.Children.Add(no);
        box.Children.Add(row);
        var card = UiKit.CardBox(box, 22, 20);
        card.Margin = new Thickness(26);
        card.VerticalAlignment = VerticalAlignment.Center;
        overlay.Children.Add(card);
        overlay.MouseLeftButtonUp += (_, e) => { if (e.OriginalSource == overlay) Root.Children.Remove(overlay); };
        Root.Children.Add(overlay);
        no.Focus();
    }

    void PaintRates()
    {
        var now = DateTime.UtcNow;
        if (!_preview)
        {
            if (_prevIn >= 0)
            {
                var dt = (now - _prevAt).TotalSeconds;
                if (dt > 0)
                {
                    _rateIn = Math.Max(0, (_bytesIn - _prevIn) / dt);
                    _rateOut = Math.Max(0, (_bytesOut - _prevOut) / dt);
                }
            }
            _prevIn = _bytesIn;
            _prevOut = _bytesOut;
            _prevAt = now;
        }
        if (_downValue == null || _upValue == null) return;
        var on = _phase == "connected";
        var down = Fmt.Rate(on ? _rateIn : -1);
        var up = Fmt.Rate(on ? _rateOut : -1);
        _downValue.Text = down.Value;
        _upValue.Text = up.Value;
        if (_downUnit != null) _downUnit.Text = down.Unit;
        if (_upUnit != null) _upUnit.Text = up.Unit;
        if (_downTotal != null) _downTotal.Text = "مجموع: " + (on ? Fmt.Total(_bytesIn) : "—");
        if (_upTotal != null) _upTotal.Text = "مجموع: " + (on ? Fmt.Total(_bytesOut) : "—");
        if (_tunnelBlock != null) _tunnelBlock.Text = on && !string.IsNullOrEmpty(_tunnelIp) ? _tunnelIp : "—";
    }

    string UpdateFilePath() => Path.Combine(AppPaths.LocalData, "updates", "update.bin");

    void OnAboutUpdateClick()
    {
        if (_updateBusy) return;
        if (_installReady) { InstallUpdate(); return; }
        if (_update != null) { _ = DownloadUpdateAsync(); return; }
        _ = CheckUpdateAsync(true);
    }

    /// <summary>Writes the current update state onto the about page. No-op when that page is not open.</summary>
    void PaintAboutUpdate()
    {
        if (_aboutStatus == null && _aboutButton == null) return;
        if (_aboutPhase == "check")
        {
            if (_aboutStatus != null) { _aboutStatus.Foreground = UiKit.Ink; _aboutStatus.Text = "در حال بررسی نسخهٔ جدید…"; }
            if (_aboutButton != null) { _aboutButton.IsEnabled = false; _aboutButton.Content = "در حال بررسی…"; }
            return;
        }
        if (_aboutPhase == "download")
        {
            if (_aboutButton != null) { _aboutButton.IsEnabled = false; _aboutButton.Content = "در حال دریافت…"; }
            if (_aboutTrack != null) _aboutTrack.Visibility = Visibility.Visible;
            return;
        }
        if (_installReady && _update != null)
        {
            if (_aboutStatus != null)
            {
                _aboutStatus.Foreground = UiKit.Ink;
                _aboutStatus.Text = "نسخه جدید ورژن " + Fmt.Fa(_update.Name) + " آماده است.";
            }
            HideAboutProgress();
            if (_aboutButton != null) { _aboutButton.IsEnabled = true; _aboutButton.Content = "نصب"; }
            return;
        }
        if (_update != null)
        {
            var partial = UpdateLogic.HasPartial(UpdateFilePath(), _update);
            if (_aboutStatus != null)
            {
                _aboutStatus.Foreground = UiKit.Ink;
                _aboutStatus.Text = partial
                    ? "دریافت قطع شد. ادامه از همان نقطه انجام می‌شود."
                    : "نسخه جدید ورژن " + Fmt.Fa(_update.Name) + " آماده است.";
            }
            HideAboutProgress();
            if (_aboutButton != null)
            {
                _aboutButton.IsEnabled = true;
                _aboutButton.Content = partial ? "ادامه دانلود" : "دانلود";
            }
            return;
        }
        HideAboutProgress();
        if (_aboutStatus != null)
        {
            _aboutStatus.Foreground = UiKit.Ink;
            _aboutStatus.Text = !_config.HasBackend
                ? "بررسی خودکار نسخهٔ جدید در این نسخه فعال نیست. نسخه‌های تازه را از پشتیبانی viranet دریافت کنید."
                : (_aboutChecked ? "شما آخرین نسخه را دارید." : "برای دیدن نسخهٔ جدید، بررسی را بزنید.");
        }
        if (_aboutButton != null) { _aboutButton.IsEnabled = true; _aboutButton.Content = "بررسی به‌روزرسانی"; }
    }

    /// <summary>In-app offer. Shown on every launch while a newer build exists; «بعداً» hides it only until the next open.</summary>
    void MaybeUpdateOffer()
    {
        if (_update == null || _preview || _updateOfferDismissed || _updateOffer != null || _aboutOpen) return;
        var name = _update.Name;
        var overlay = new Grid { Background = UiKit.Alpha(110, UiKit.NavyDeep.Color) };
        var box = new StackPanel();
        box.Children.Add(UiKit.Text("به‌روزرسانی", 18, true, UiKit.Ink));
        box.Children.Add(UiKit.Gap(8));
        box.Children.Add(UiKit.Text("نسخه جدید ورژن " + Fmt.Fa(name) + " آماده است.", 14.5, false, UiKit.Ink));
        box.Children.Add(UiKit.Gap(18));
        var row = new Grid();
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(10) });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        var yes = UiKit.Primary(_installReady ? "نصب" : UpdateLogic.HasPartial(UpdateFilePath(), _update) ? "ادامه دانلود" : "دانلود", () =>
        {
            _updateOfferDismissed = true;
            DismissUpdateOffer();
            ShowAbout();
            if (_installReady) InstallUpdate();
            else _ = DownloadUpdateAsync();
        });
        var no = UiKit.Secondary("بعداً", () =>
        {
            _updateOfferDismissed = true;
            DismissUpdateOffer();
        }, UiKit.Navy);
        no.IsCancel = true;
        row.Children.Add(yes);
        Grid.SetColumn(no, 2);
        row.Children.Add(no);
        box.Children.Add(row);
        var card = UiKit.CardBox(box, 22, 20);
        card.Margin = new Thickness(26);
        card.VerticalAlignment = VerticalAlignment.Center;
        overlay.Children.Add(card);
        overlay.MouseLeftButtonUp += (_, e) =>
        {
            if (e.OriginalSource != overlay) return;
            _updateOfferDismissed = true;
            DismissUpdateOffer();
        };
        _updateOffer = overlay;
        Root.Children.Add(overlay);
        no.Focus();
    }

    void DismissUpdateOffer()
    {
        if (_updateOffer == null) return;
        Root.Children.Remove(_updateOffer);
        _updateOffer = null;
    }

    async Task CheckUpdateAsync(bool force)
    {
        if (!_config.HasBackend || _updateBusy) return;
        _updateBusy = true;
        _aboutPhase = "check";
        PaintAboutUpdate();
        try
        {
            var json = await Task.Run(async () =>
            {
                using var api = new ApiClient(_config.BackendUrl);
                return await api.VersionAsync(background: true).ConfigureAwait(false);
            });
            Dispatcher.BeginInvoke(() => ShowReleaseNotes(UpdateLogic.ReleaseNotes(json)));
            _update = UpdateLogic.ParseNewer(json, AppVersion.Code);
            _installReady = false;
            _aboutChecked = true;
            if (_update == null)
            {
                _aboutPhase = "";
                PaintAboutUpdate();
                return;
            }
            if (UpdateLogic.IsReady(UpdateFilePath(), _update)) _installReady = true;
            _aboutPhase = "";
            if (!force) MaybeUpdateOffer();
            PaintAboutUpdate();
        }
        catch (Exception ex)
        {
            _aboutPhase = "";
            var text = ex is ApiException { Code: 404 } ? UpdateLogic.MsgNotPublished : ex.Message;
            if (_aboutStatus != null) { _aboutStatus.Text = text; _aboutStatus.Foreground = UiKit.Danger; }
            if (_aboutButton != null) { _aboutButton.IsEnabled = true; _aboutButton.Content = "بررسی به‌روزرسانی"; }
        }
        finally
        {
            _updateBusy = false;
            if (_aboutPhase == "check") _aboutPhase = "";
        }
    }

    void StopAboutPulse()
    {
        _aboutPulse?.Stop();
        _aboutPulse = null;
    }

    void ApplyAboutFraction()
    {
        if (_aboutTrack == null || _aboutDoneCol == null || _aboutRestCol == null) return;
        if (_aboutFraction < 0)
        {
            _aboutTrack.Visibility = Visibility.Collapsed;
            return;
        }
        _aboutTrack.Visibility = Visibility.Visible;
        var done = Math.Clamp(_aboutFraction, 0, 1);
        _aboutDoneCol.Width = new GridLength(Math.Max(done, 0.0001), GridUnitType.Star);
        _aboutRestCol.Width = new GridLength(Math.Max(1 - done, 0.0001), GridUnitType.Star);
    }

    void HideAboutProgress()
    {
        StopAboutPulse();
        _aboutFraction = -1;
        if (_aboutDoneCol != null) _aboutDoneCol.Width = new GridLength(0, GridUnitType.Star);
        if (_aboutRestCol != null) _aboutRestCol.Width = new GridLength(1, GridUnitType.Star);
        if (_aboutTrack != null) _aboutTrack.Visibility = Visibility.Collapsed;
    }

    void ShowDownloadProgress(long done, long total)
    {
        if (_aboutTrack == null) return;
        if (total > 0)
        {
            StopAboutPulse();
            _aboutFraction = Math.Clamp(done / (double)total, 0, 1);
            ApplyAboutFraction();
            if (_aboutStatus == null) return;
            _aboutStatus.Foreground = UiKit.Ink;
            _aboutStatus.Text = "در حال دریافت… " + Fmt.Fa((int)Math.Round(_aboutFraction * 100)) + "٪";
            return;
        }
        if (_aboutPulse == null)
        {
            var step = 1;
            _aboutFraction = 0.08;
            _aboutPulse = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(50) };
            _aboutPulse.Tick += (_, _) =>
            {
                if (_aboutTrack == null) { StopAboutPulse(); return; }
                _aboutFraction += 0.02 * step;
                if (_aboutFraction >= 0.92) step = -1;
                if (_aboutFraction <= 0.08) step = 1;
                ApplyAboutFraction();
            };
            _aboutPulse.Start();
        }
        ApplyAboutFraction();
        if (_aboutStatus == null) return;
        _aboutStatus.Foreground = UiKit.Ink;
        _aboutStatus.Text = done > 0 ? "در حال دریافت… " + Fmt.Total(done) : "در حال دریافت…";
    }

    async Task DownloadUpdateAsync()
    {
        if (_update == null || _aboutPhase == "download") return;
        _updateBusy = true;
        _aboutPhase = "download";
        if (_aboutButton != null) { _aboutButton.IsEnabled = false; _aboutButton.Content = "در حال دریافت…"; }
        ShowDownloadProgress(0, -1);
        var dest = UpdateFilePath();
        Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
        var handler = new HttpClientHandler { AllowAutoRedirect = false };
        var progress = new Progress<UpdateProgress>(p => ShowDownloadProgress(p.Done, p.Total));
        try
        {
            await UpdateLogic.DownloadAsync(handler, new Uri(_config.BackendUrl.TrimEnd('/') + "/"), _update, dest, progress, CancellationToken.None);
            _installReady = true;
            _aboutPhase = "";
            PaintAboutUpdate();
            InstallUpdate();
        }
        catch (Exception ex)
        {
            _aboutPhase = "";
            var partial = _update != null && UpdateLogic.HasPartial(dest, _update);
            HideAboutProgress();
            if (_aboutStatus != null)
            {
                _aboutStatus.Foreground = UiKit.Danger;
                _aboutStatus.Text = partial ? "دریافت قطع شد. ادامه از همان نقطه انجام می‌شود." : ex.Message;
            }
            if (_aboutButton != null)
            {
                _aboutButton.IsEnabled = true;
                _aboutButton.Content = partial ? "ادامه دانلود" : "دانلود";
            }
        }
        finally { _updateBusy = false; }
    }

    void InstallUpdate()
    {
        var dest = Path.Combine(AppPaths.LocalData, "updates", "update.bin");
        if (!File.Exists(dest) || _update == null) return;
        var head = new byte[2];
        using (var fs = File.OpenRead(dest)) fs.Read(head, 0, 2);
        if (head[0] == (byte)'P' && head[1] == (byte)'K')
        {
            var unpacked = Path.Combine(AppPaths.LocalData, "updates", "unpacked");
            if (Directory.Exists(unpacked)) Directory.Delete(unpacked, true);
            System.IO.Compression.ZipFile.ExtractToDirectory(dest, unpacked);
            var script = Path.Combine(AppPaths.LocalData, "updates", "apply.cmd");
            var dst = AppPaths.ExeDir;
            var installed = Path.Combine(dst, "ViraNet.exe");
            // Stage the new exe first. Replace it only after this process has exited,
            // because Windows can rename a running image while the single-instance mutex is still held.
            var staged = installed + ".new";
            var backup = installed + ".old";
            File.WriteAllText(script,
                "@echo off\r\n" +
                "setlocal EnableDelayedExpansion\r\n" +
                "copy /y \"" + Path.Combine(unpacked, "ViraNet.exe") + "\" \"" + staged + "\" >nul\r\n" +
                "if errorlevel 1 exit /b 1\r\n" +
                "set /a n=0\r\n" +
                ":wait\r\n" +
                "tasklist /FI \"IMAGENAME eq ViraNet.exe\" /NH | find /I \"ViraNet.exe\" >nul\r\n" +
                "if not errorlevel 1 (\r\n" +
                "  set /a n+=1\r\n" +
                "  if !n! GEQ 40 (\r\n" +
                "    del \"" + staged + "\" >nul 2>&1\r\n" +
                "    exit /b 1\r\n" +
                "  )\r\n" +
                "  timeout /t 1 /nobreak >nul\r\n" +
                "  goto wait\r\n" +
                ")\r\n" +
                "move /y \"" + installed + "\" \"" + backup + "\" >nul\r\n" +
                "if errorlevel 1 (\r\n" +
                "  del \"" + staged + "\" >nul 2>&1\r\n" +
                "  exit /b 1\r\n" +
                ")\r\n" +
                "move /y \"" + staged + "\" \"" + installed + "\" >nul\r\n" +
                "if errorlevel 1 (\r\n" +
                "  move /y \"" + backup + "\" \"" + installed + "\" >nul\r\n" +
                "  exit /b 1\r\n" +
                ")\r\n" +
                "robocopy \"" + unpacked + "\" \"" + dst + "\" /E /XF ViraNet.exe config.json /XD servers >nul\r\n" +
                "if not exist \"" + installed + "\" (\r\n" +
                "  move /y \"" + backup + "\" \"" + installed + "\" >nul\r\n" +
                "  exit /b 1\r\n" +
                ")\r\n" +
                "del \"" + backup + "\" >nul 2>&1\r\n" +
                "start \"\" \"" + installed + "\"\r\n");
            System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("cmd.exe", "/c \"" + script + "\"")
            {
                UseShellExecute = true,
                WindowStyle = System.Diagnostics.ProcessWindowStyle.Hidden,
                WorkingDirectory = dst
            });
            ExitApp();
            return;
        }
        var setup = Path.Combine(AppPaths.LocalData, "updates", "viranet-setup.exe");
        File.Copy(dest, setup, true);
        try
        {
            System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(setup) { UseShellExecute = true });
        }
        catch (System.ComponentModel.Win32Exception)
        {
            // The user declined the administrator prompt.
            if (_aboutStatus != null) _aboutStatus.Text = "نصب لغو شد. برای نصب نسخهٔ جدید، اجازهٔ مدیر لازم است.";
            return;
        }
        // The installer replaces files in the program folder, so this window closes and releases its lock.
        // The last page of the installer starts the new version.
        ExitApp();
    }

    void Connect()
    {
        if (_user == null || _pass == null) { ShowLogin(null); return; }
        if (_account == null) return;
        using var doc = JsonDocument.Parse(_account);
        if (Servers.IsWireGuard(doc.RootElement) || (_config.Unified && Servers.GroupForAccount(doc.RootElement, _settings.SessionGroup) == null))
        {
            ShowHome();
            return;
        }
        var rows = CurrentRows();
        var row = rows.FirstOrDefault(r => r.Id == _serverId) ?? rows.FirstOrDefault();
        if (row == null || !row.Connectable)
        {
            Fail(FailKind.NoProfile, null);
            return;
        }
        var merged = OvpnMerge.Merge(row.Profiles) ?? row.Profiles[0];
        SplitRules.Selection split;
        try { split = _settings.Selection(); }
        catch { split = SplitRules.Selection.All; }
        ProfileBuilder.Built built;
        try
        {
            built = ProfileBuilder.Build(merged, split.Mode);
            ProfileBuilder.EnsureSecretsAbsent(built.Text, _pass, _config.KeyPassphrase);
            if (built.NeedsKeyPassphrase && _config.KeyPassphrase.Length == 0)
                throw new ProfileException(FailKind.Key);
        }
        catch (ProfileException ex)
        {
            Fail(ex.Kind, ex.Message);
            return;
        }
        var remote = built.Remotes.FirstOrDefault() ?? "";
        var host = remote.Split(':')[0];
        var port = 0;
        var portText = remote.Contains(':') ? remote.Split(':')[1].Split('/')[0] : "";
        int.TryParse(portText, out port);
        _phase = "connecting";
        _userStop = false;
        var generation = ++_generation;
        _fail = null;
        _detail = null;
        EndExit();
        if (!_retryChain) { _firstTry = DateTime.UtcNow; _tries = 0; _retryNote = null; }
        _retryChain = false;
        _bytesIn = _bytesOut = 0;
        _prevIn = -1;
        _settings.LastServerId = row.Id;
        _settings.AppliedFingerprint = SplitRules.Fingerprint(split, _self);
        _settings.Save();
        ShowHome();
        _tray.Status("در حال اتصال");
        var cmd = new TunnelCommand
        {
            Cmd = "connect",
            Profile = built.Text,
            User = _user,
            Pass = _pass,
            KeyPass = _config.KeyPassphrase,
            Mode = SplitRules.ModeName(split.Mode),
            Exes = split.Normalized().Exes.ToList(),
            ServerHost = host,
            ServerPort = port,
            SelfExe = _self
        };
        cmd.Seq = generation;
        _connectStarted = DateTime.UtcNow;
        AddLog("connect " + ServerName(row) + " (" + string.Join(", ", built.Remotes) + ")");
        Post(cmd);
    }

    /// <summary>Commands go to the service one after another, in order, off the UI thread.</summary>
    void Post(TunnelCommand cmd)
    {
        _sendChain = _sendChain.ContinueWith(_ =>
        {
            try { _service.Send(cmd); }
            catch (Exception ex)
            {
                var kind = ex is ProfileException pe ? pe.Kind : FailKind.Service;
                Dispatcher.BeginInvoke(() =>
                {
                    AddLog(ex.Message);
                    if (cmd.Cmd == "connect" && cmd.Seq == _generation && _phase == "connecting") Fail(kind, ex.Message);
                });
            }
        }, TaskScheduler.Default);
    }

    void OnTunnel(TunnelEvent ev)
    {
        // Events of a tunnel that was already replaced (server switch) carry an older number.
        if (ev.Seq != 0 && ev.Seq != _generation) return;
        var started = _connectStarted;
        if (ev.Ev == "bytes")
        {
            _bytesIn = ev.In;
            _bytesOut = ev.Out;
            return;
        }
        // Status notes from the service (answers sent, prompts seen). Shown in the log, never classified as an error.
        if (ev.Ev == "note")
        {
            if (!string.IsNullOrWhiteSpace(ev.Line)) AddLog(ev.Line);
            return;
        }
        if (ev.Ev == "log" && !string.IsNullOrWhiteSpace(ev.Line))
        {
            AddLog(ev.Line);
            _detail = ev.Line;
            var kind = ConnectText.Classify(ev.Line);
            if (kind != null && _phase == "connecting" && !_userStop)
            {
                var hints = LoginLogic.ReadHints(_account);
                var refined = ConnectText.RefineAuth(kind.Value, true, hints.Expired, hints.Inactive);
                if (Reconnect.ShouldRetry(refined, _lastSessionEnd, _firstTry, DateTime.UtcNow))
                {
                    StartRetry();
                    return;
                }
                DropTunnel();
                Fail(refined, ev.Line);
            }
            return;
        }
        if (ev.Ev == "online")
        {
            if (_phase == "connected") BeginExit(true);
            return;
        }
        if (ev.Ev == "closed")
        {
            if (!_userStop && _phase is "connecting" or "connected")
            {
                _userStop = true;
                Fail(_fail ?? FailKind.Exited, _detail);
            }
            return;
        }
        if (ev.Ev == "error")
        {
            if (_userStop) return;
            var kind = Enum.TryParse<FailKind>(ev.Kind, out var parsed) ? parsed : FailKind.Service;
            DropTunnel();
            Fail(kind, ev.Message);
            return;
        }
        if (ev.Ev == "state")
        {
            if (_statusLine != null && _phase == "connecting") _statusLine.Text = _retryNote ?? ConnectText.Progress(ev.State);
            var ip = Fmt.TunnelFromState(ev.State, ev.Detail);
            if (ip != null) _tunnelIp = ip;
            if (ev.State.Equals("CONNECTED", StringComparison.OrdinalIgnoreCase))
            {
                _phase = "connected";
                _retryNote = null;
                _tries = 0;
                _tray.Status("متصل");
                _tray.Balloon("viranet", "متصل");
                ShowHome();
                // The tunnel's routes are installed right after CONNECTED. The service says "online" when they are in;
                // if that message never comes, the lookup starts after a few seconds anyway.
                BeginExit(false);
            }
            else if (ev.State.Equals("EXITING", StringComparison.OrdinalIgnoreCase) && !_userStop && _phase is "connecting" or "connected")
            {
                var detail = string.IsNullOrEmpty(_detail) ? ev.Detail : _detail;
                DropTunnel();
                Fail(_fail ?? FailKind.Exited, detail);
            }
            else if (DateTime.UtcNow - started > TimeSpan.FromSeconds(60) && _phase == "connecting")
            {
                DropTunnel();
                Fail(FailKind.Timeout, _detail);
            }
        }
    }

    /// <summary>Starts the exit lookup of the current connection (once). <paramref name="routesUp"/>: skip the grace wait.</summary>
    void BeginExit(bool routesUp)
    {
        if (_exitCts != null)
        {
            if (routesUp) _exitGo?.TrySetResult();
            return;
        }
        var cts = _exitCts = new CancellationTokenSource();
        var go = _exitGo = new TaskCompletionSource();
        if (routesUp) go.TrySetResult();
        var generation = _generation;
        bool Wanted() => generation == _generation && _phase == "connected" && !cts.IsCancellationRequested;
        _ = Task.Run(async () =>
        {
            try
            {
                _ = Task.Delay(25000, cts.Token).ContinueWith(t => Dispatcher.BeginInvoke(() =>
                {
                    if (!t.IsCanceled && Wanted() && _exitLine == null && _exitBlock != null)
                        _exitBlock.Text = "مکان مشخص نشد؛ تلاش ادامه دارد…";
                }));
                await Task.WhenAny(go.Task, Task.Delay(6000, cts.Token));
                var place = await ExitLookup.FindAsync(Wanted,
                    text => Dispatcher.BeginInvoke(() => { if (Wanted()) AddLog(text); }), cts.Token);
                Dispatcher.BeginInvoke(() =>
                {
                    if (!Wanted()) return;
                    if (place is { } p)
                    {
                        _exitCc = p.Country;
                        _exitLine = string.Join("  ·  ", new[] { string.IsNullOrWhiteSpace(p.City) ? null : p.City, p.Ip }.Where(x => !string.IsNullOrEmpty(x)));
                    }
                    ShowExit();
                });
            }
            catch (OperationCanceledException) { }
            catch (Exception ex) { Dispatcher.BeginInvoke(() => AddLog("exit lookup: " + ex.GetType().Name + ": " + ex.Message)); }
        });
    }

    void EndExit()
    {
        _exitCts?.Cancel();
        _exitCts = null;
        _exitGo = null;
        _exitLine = null;
        _exitCc = null;
    }

    void ShowExit()
    {
        if (_exitBlock != null)
        {
            _exitBlock.Text = _exitLine ?? "مکان مشخص نشد";
            _exitBlock.FontWeight = FontWeights.Bold;
        }
        ShowFlag();
    }

    void ShowFlag()
    {
        if (_exitFlag == null) return;
        _exitFlag.Source = null;
        _exitFlag.Visibility = Visibility.Collapsed;
        if (string.IsNullOrEmpty(_exitCc) || _exitCc.Length != 2) return;
        try
        {
            var img = new System.Windows.Media.Imaging.BitmapImage(new Uri("pack://application:,,,/Assets/Flags/" + _exitCc.ToLowerInvariant() + ".png", UriKind.Absolute));
            _exitFlag.Source = img;
            _exitFlag.Visibility = Visibility.Visible;
        }
        catch (Exception)
        {
            // No picture for this code: show the two letters instead.
            if (_exitBlock != null && _exitLine != null && !_exitLine.StartsWith(_exitCc, StringComparison.OrdinalIgnoreCase))
                _exitBlock.Text = _exitCc.ToUpperInvariant() + "  " + _exitLine;
        }
    }

    /// <summary>The server still counts the session we just closed: wait a little and connect again by ourselves.</summary>
    void StartRetry()
    {
        DropTunnel();
        _tries++;
        _retryNote = Reconnect.Note(_tries, DateTime.UtcNow - _firstTry);
        AddLog(_retryNote);
        if (_statusLine != null) _statusLine.Text = _retryNote;
        var generation = _generation;
        var timer = new DispatcherTimer { Interval = Reconnect.Pause };
        timer.Tick += (_, _) =>
        {
            timer.Stop();
            if (_phase != "connecting" || generation != _generation) return;
            _retryChain = true;
            Connect();
        };
        timer.Start();
    }

    void DropTunnel()
    {
        _lastSessionEnd = DateTime.UtcNow;
        EndExit();
        _userStop = true;
        Post(new TunnelCommand { Cmd = "disconnect", Seq = _generation });
    }

    void Disconnect()
    {
        _phase = "stopping";
        DropTunnel();
        _phase = "idle";
        _retryNote = null;
        _retryChain = false;
        _tunnelIp = null;
        _tray.Status("قطع");
        if (_user != null) ShowHome();
    }

    void Fail(FailKind kind, string? detail)
    {
        EndExit();
        _retryNote = null;
        _phase = "failed";
        _fail = kind;
        _detail = detail;
        _tray.Status(ConnectText.Headline(kind));
        _tray.Balloon(ConnectText.Headline(kind), ConnectText.Failure(kind));
        if (_user != null) ShowHome();
    }


    IReadOnlyList<ServerRow> CurrentRows()
    {
        JsonElement? account = null;
        JsonDocument? doc = null;
        if (!string.IsNullOrEmpty(_account))
        {
            doc = JsonDocument.Parse(_account);
            account = doc.RootElement;
        }
        var rows = Servers.RowsFor(_config, account, _settings.SessionGroup, _packs);
        doc?.Dispose();
        return rows;
    }

    static string? GroupOf(string json)
    {
        using var doc = JsonDocument.Parse(json);
        return Servers.GroupForAccount(doc.RootElement, null);
    }

    string ConnectLabel() => _phase switch
    {
        "connected" => "قطع اتصال",
        "connecting" => "لغو",
        "stopping" => "صبر کنید",
        _ => "اتصال"
    };

    string StatusText() => _phase switch
    {
        "connected" => "متصل",
        "connecting" => _retryNote ?? "در حال اتصال…",
        "stopping" => "در حال بستن تونل…",
        "failed" => "اتصال ناموفق",
        _ => "برای اتصال، دکمه را بزنید."
    };

    // ---------------------------------------------------------------- CI screenshots
    // `ViraNet.exe --preview <folder>` renders the screens with sample data to PNG files and exits.
    // It never reads saved settings, never opens the network and never starts a tunnel.

    static List<SplitRules.AppEntry> PreviewApps() => new()
    {
        new("viranet", @"C:\Program Files\ViraNet\ViraNet.exe", false, true),
        new("Google Chrome", @"C:\Program Files\Google\Chrome\Application\chrome.exe", false, false),
        new("Telegram Desktop", @"C:\Users\user\AppData\Roaming\Telegram Desktop\Telegram.exe", false, false),
        new("Microsoft Edge", @"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", false, false),
        new("Spotify", @"C:\Users\user\AppData\Roaming\Spotify\Spotify.exe", false, false)
    };

    void PreviewHeight(double windowHeight)
    {
        Height = windowHeight;
        _paneOverride = windowHeight - Chrome;
        Root.UpdateLayout();
    }

    public void RenderPreviews(string folder)
    {
        Directory.CreateDirectory(folder);
        var rows = CurrentRows();
        _settings.Remember(new SplitRules.Selection(SplitMode.Only, new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            @"C:\Program Files\Google\Chrome\Application\chrome.exe",
            @"C:\Users\user\AppData\Roaming\Telegram Desktop\Telegram.exe"
        }));
        PreviewHeight(860);
        ShowLogin(null);
        Snap(Path.Combine(folder, "1-login.png"));
        _user = "ali";
        _pass = "preview";
        _account = """{"ok":true,"username":"ali","status":"فعال","expire_at_jalali":"1405/10/12","remaining_days":"24","account_group":"s1s7","group":"s1s7"}""";
        _phase = "idle";
        ShowHome();
        Snap(Path.Combine(folder, "2-home.png"));
        _phase = "connected";
        _tunnelIp = "10.8.0.6";
        _exitCc = "DE";
        _exitLine = "Frankfurt am Main  ·  185.0.0.10";
        _bytesIn = 48L * 1024 * 1024 + 300_000;
        _bytesOut = 6L * 1024 * 1024;
        _rateIn = 1.6 * 1024 * 1024;
        _rateOut = 220 * 1024;
        ShowHome();
        Snap(Path.Combine(folder, "3-connected.png"));
        // Default window on common screens, at real pixel size (scale 1): idle and failed.
        // Window heights follow FitToWorkArea: min(860, work area − 16).
        var screens = new (string Tag, double Height, double Dpi)[]
        {
            ("100pct-1080p", 860, 96), ("100pct-1366x768", 712, 96),
            ("125pct-1080p", 808, 120), ("150pct-1080p", 664, 144)
        };
        void Both(string tag, double height, double dpi, double scale)
        {
            PreviewHeight(height);
            _phase = "idle"; _fail = null; _detail = null;
            ShowHome();
            Snap(Path.Combine(folder, "idle-" + tag + ".png"), dpi, scale);
            _phase = "failed";
            _fail = FailKind.Service;
            _detail = ServiceClient.MsgImpostor + "\nidentity check pid-match: pipe pid 4120 != ViraNetTunnel pid 3880";
            ShowHome();
            Snap(Path.Combine(folder, "failed-" + tag + ".png"), dpi, scale);
        }
        foreach (var s in screens) Both(s.Tag, s.Height, s.Dpi, 1);
        PreviewHeight(860);
        _phase = "failed";
        _fail = FailKind.Timeout;
        _detail = "TLS Error: TLS key negotiation failed to occur within 60 seconds";
        ShowHome();
        Snap(Path.Combine(folder, "4-failed.png"));
        _phase = "failed";
        _fail = FailKind.Service;
        _detail = ServiceClient.MsgImpostor + "\nidentity check pid-match: pipe pid 4120 != ViraNetTunnel pid 3880";
        ShowHome();
        Snap(Path.Combine(folder, "4-failed-service.png"));
        _phase = "idle";
        _fail = null;
        ShowApps();
        Snap(Path.Combine(folder, "5-apps.png"));
        ShowAbout();
        Snap(Path.Combine(folder, "6-about.png"));
        ShowHome();
        ConfirmLogout();
        Snap(Path.Combine(folder, "7-logout.png"));
        ShowBuy(Shop.Renew);
        Snap(Path.Combine(folder, "8-renew.png"));
        ShowOrder();
        Snap(Path.Combine(folder, "9-order.png"));
        AddLog("connect سرور ۱ (s1.example:1370/tcp)");
        AddLog("OpenVPN 2.6.23 [git:v2.6.23] Windows [SSL (OpenSSL)] [LZO] [LZ4] [PKCS11] [AEAD] [DCO]");
        AddLog("Wintun adapter ViraNet created");
        AddLog("TCP connection established with [AF_INET]203.0.113.10:1370");
        AddLog("TLS: Initial packet from [AF_INET]203.0.113.10:1370");
        AddLog("TLS Error: TLS key negotiation failed to occur within 60 seconds (check your network connectivity)");
        AddLog(ServiceClient.MsgImpostor);
        ShowLog();
        Snap(Path.Combine(folder, "10-log.png"));
        _ = rows;
    }

    /// <summary>fit: client height used for pages that never scroll (729 ≈ the 760 window; 650 ≈ 1080p at 150 %).</summary>
    void Snap(string file, double dpi = 96, double scale = 2)
    {
        const double width = ContentWidth;
        var kids = Root.Children.Cast<UIElement>().ToList();
        Root.Children.Clear();
        var page = new Grid { FlowDirection = FlowDirection.RightToLeft, Background = UiKit.Paper, UseLayoutRounding = true, SnapsToDevicePixels = true };
        foreach (var k in kids) page.Children.Add(k);
        var host = new Border { FlowDirection = FlowDirection.LeftToRight, Child = page, Width = width, UseLayoutRounding = true, SnapsToDevicePixels = true };
        try
        {
            var height = _paneOverride ?? (Root.ActualHeight > 1 ? Root.ActualHeight : Math.Max(480, Height - Chrome));
            host.Height = height;
            host.Measure(new Size(width, height));
            host.Arrange(new Rect(0, 0, width, height));
            host.UpdateLayout();
            Dispatcher.Invoke(() => { }, DispatcherPriority.Render);
            var pxW = Math.Max(1, (int)Math.Ceiling(width * (dpi / 96.0) * scale));
            var pxH = Math.Max(1, (int)Math.Ceiling(height * (dpi / 96.0) * scale));
            var rtb = new System.Windows.Media.Imaging.RenderTargetBitmap(pxW, pxH, dpi * scale, dpi * scale, PixelFormats.Pbgra32);
            rtb.Render(host);
            var enc = new System.Windows.Media.Imaging.PngBitmapEncoder();
            enc.Frames.Add(System.Windows.Media.Imaging.BitmapFrame.Create(rtb));
            using var fs = File.Create(file);
            enc.Save(fs);
        }
        finally
        {
            host.Child = null;
            page.Children.Clear();
            foreach (var k in kids) Root.Children.Add(k);
        }
    }
}
