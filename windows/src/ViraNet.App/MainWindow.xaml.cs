using System.Net.Http;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
using System.Windows.Threading;

namespace ViraNet.Desktop;

public partial class MainWindow : Window
{
    readonly Mutex _mutex;
    readonly bool _mutexOwned;
    readonly AppConfig _config;
    readonly SettingsStore _settings;
    readonly IReadOnlyDictionary<string, IReadOnlyList<ServerRow>> _packs;
    readonly TrayHost _tray;
    readonly DispatcherTimer _timer;
    readonly string _self;
    HelperClient? _helper;
    string? _user;
    string? _pass;
    string? _account;
    string _phase = "idle";
    FailKind? _fail;
    string? _detail;
    string? _tunnelIp;
    string? _exitLine;
    long _bytesIn, _bytesOut, _prevIn = -1, _prevOut = -1;
    DateTime _prevAt;
    double _rateIn, _rateOut;
    int _serverId;
    bool _reallyExit;
    bool _userStop;
    int _generation;
    bool _updateBusy;
    bool _installReady;
    UpdateInfo? _update;
    TextBlock? _downValue, _upValue, _downUnit, _upUnit, _statusLine, _exitBlock, _aboutStatus;
    ProgressBar? _aboutBar;
    Button? _aboutButton;

    public MainWindow()
    {
        _mutex = new Mutex(true, @"Local\viranet-ui", out _mutexOwned);
        if (!_mutexOwned)
        {
            MessageBox.Show("viranet در حال اجراست.", "viranet", MessageBoxButton.OK, MessageBoxImage.Information);
            _reallyExit = true;
            Loaded += (_, _) => Close();
        }
        InitializeComponent();
        try
        {
            FontFamily = new FontFamily(new Uri("pack://application:,,,/"), "./Assets/Fonts/#Vazirmatn");
        }
        catch (Exception) { }
        _self = Environment.ProcessPath ?? "";
        _config = AppConfig.Load(AppPaths.MachineConfig, AppPaths.BesideConfig);
        _settings = SettingsStore.Load();
        _packs = Servers.LoadPacks(AppPaths.ServerDir());
        _tray = new TrayHost();
        _tray.OpenRequested += () => Dispatcher.Invoke(ShowFromTray);
        _tray.ConnectRequested += () => Dispatcher.Invoke(() => { if (_user != null) Connect(); });
        _tray.DisconnectRequested += () => Dispatcher.Invoke(Disconnect);
        _tray.ExitRequested += () => Dispatcher.Invoke(ExitApp);
        _timer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(1) };
        _timer.Tick += (_, _) => PaintRates();
        _timer.Start();
        Title = _config.AppName;
        Loaded += (_, _) => { if (_mutexOwned) Boot(); };
        Closing += OnClosing;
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
            _ = RecheckAsync();
            _ = CheckUpdateAsync(false);
            return;
        }
        if (!string.IsNullOrEmpty(_settings.SessionSecret) && saved == null)
            ShowLogin(LoginLogic.MsgStoreBroken);
        else
            ShowLogin(null);
    }

    async Task RecheckAsync()
    {
        if (!_config.HasBackend || _user == null || _pass == null) return;
        try
        {
            using var api = new ApiClient(_config.BackendUrl);
            var json = await api.LoginAsync(LoginLogic.NormalizeUser(_user), LoginLogic.NormalizePass(_pass));
            _account = json;
            _settings.SessionAccount = json;
            _settings.SessionGroup = GroupOf(json);
            _settings.Save();
            if (_phase == "idle") ShowHome();
        }
        catch (ApiException ex) when (LoginLogic.DefiniteReject(ex))
        {
            _account = null;
            ShowHome();
            MessageBox.Show(LoginLogic.MsgWrong, LoginLogic.MsgRejectedTitle, MessageBoxButton.OK, MessageBoxImage.Warning);
            ShowLogin(null);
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
        if (_reallyExit)
        {
            _helper?.Disconnect();
            _tray.Dispose();
            if (_mutexOwned)
            {
                try { _mutex.ReleaseMutex(); } catch (ApplicationException) { }
            }
            return;
        }
        e.Cancel = true;
        Hide();
        if (!_settings.TrayHintShown)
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

    void ShowLogin(string? error)
    {
        var page = UiKit.Page();
        page.Children.Add(UiKit.Logo(72) ?? UiKit.Text("viranet", 28, true, UiKit.Navy));
        page.Children.Add(UiKit.Text("اتصال امن، ساده و پایدار", 15, false, UiKit.Muted));
        if (!_config.HasBackend)
            page.Children.Add(Note(LoginLogic.MsgNoBackend, true));
        if (!string.IsNullOrEmpty(error))
            page.Children.Add(Note(error, true));
        page.Children.Add(UiKit.Text("نام کاربری", 13, true, UiKit.Navy));
        var user = UiKit.Field();
        user.Text = _settings.SessionUser ?? "";
        page.Children.Add(user);
        page.Children.Add(UiKit.Text("رمز عبور", 13, true, UiKit.Navy));
        var pass = new PasswordBox { FontSize = 16, Padding = new Thickness(12, 10, 12, 10), FlowDirection = FlowDirection.LeftToRight };
        page.Children.Add(pass);
        var hint = UiKit.Text("", 13, false, UiKit.Muted);
        var button = UiKit.Primary("ورود", () => { });
        button.Click += async (_, _) =>
        {
            button.IsEnabled = false;
            button.Content = LoginLogic.MsgChecking;
            hint.Text = LoginLogic.MsgCheckingHint;
            var outcome = await Task.Run(() => LoginLogic.Attempt(user.Text, pass.Password, _config.HasBackend, (u, p) =>
            {
                using var api = new ApiClient(_config.BackendUrl);
                return api.LoginAsync(u, p).GetAwaiter().GetResult();
            }));
            if (outcome is LoginLogic.Outcome.Rejected rejected)
            {
                hint.Text = rejected.Message;
                hint.Foreground = UiKit.Danger;
                button.IsEnabled = true;
                button.Content = "ورود";
                return;
            }
            var ok = (LoginLogic.Outcome.Ok)outcome;
            _user = LoginLogic.NormalizeUser(user.Text);
            _pass = LoginLogic.NormalizePass(pass.Password);
            _account = ok.AccountJson;
            _settings.SessionUser = _user;
            _settings.SaveSecret(_pass);
            _settings.SessionAccount = _account;
            _settings.SessionCredKey = LoginLogic.CredKey(user.Text, pass.Password);
            _settings.SessionGroup = GroupOf(_account);
            _settings.Save();
            ShowHome();
            _ = CheckUpdateAsync(false);
        };
        page.Children.Add(button);
        page.Children.Add(hint);
        Root.Children.Clear();
        Root.Children.Add(new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
    }

    void ShowHome()
    {
        var rows = CurrentRows();
        var page = UiKit.Page();
        var bar = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 8) };
        bar.Children.Add(UiKit.Text(_config.AppName, 20, true, UiKit.Navy));
        bar.Children.Add(UiKit.Quiet("برنامه‌ها", ShowApps));
        bar.Children.Add(UiKit.Quiet("درباره", ShowAbout));
        bar.Children.Add(UiKit.Quiet("خروج", ConfirmLogout));
        page.Children.Add(bar);
        if (_account != null)
        {
            var hints = LoginLogic.ReadHints(_account);
            using var doc = JsonDocument.Parse(_account);
            var days = JsonOpt.Str(doc.RootElement, "remaining_days");
            var when = JsonOpt.Str(doc.RootElement, "expire_at_jalali");
            var line = _user + (string.IsNullOrEmpty(when) ? "" : "  ·  " + Fmt.JalaliDate(when));
            if (!string.IsNullOrEmpty(days)) line += "  ·  " + Fmt.Fa(days) + " روز";
            page.Children.Add(UiKit.Text(line, 13, false, UiKit.Muted));
            if (hints.Expired) page.Children.Add(Note(ConnectText.Failure(FailKind.Expired), true));
            if (hints.Inactive) page.Children.Add(Note(ConnectText.Failure(FailKind.Inactive), true));
            if (Servers.IsWireGuard(doc.RootElement)) page.Children.Add(Note(LoginLogic.MsgWireGuard, true));
            else if (_config.Unified && Servers.GroupForAccount(doc.RootElement, _settings.SessionGroup) == null)
                page.Children.Add(Note(LoginLogic.MsgUnknownGroup, true));
            else if (!_config.Unified && !Servers.BackendMatches(JsonOpt.Str(doc.RootElement, "account_group").Length > 0
                         ? JsonOpt.Str(doc.RootElement, "account_group") : JsonOpt.Str(doc.RootElement, "group"),
                         _config.ServerGroup, false))
                page.Children.Add(Note(ConnectText.WrongVersion(JsonOpt.Str(doc.RootElement, "group"), _config.ServerGroup), true));
        }
        var connect = new Button
        {
            Width = 132, Height = 132, Content = ConnectLabel(),
            Background = _phase == "connected" ? UiKit.Teal : _phase == "failed" ? UiKit.Danger : UiKit.Navy,
            Foreground = Brushes.White, FontWeight = FontWeights.Bold, FontSize = 16,
            BorderThickness = new Thickness(0), HorizontalAlignment = HorizontalAlignment.Center,
            Margin = new Thickness(0, 12, 0, 8)
        };
        connect.Click += (_, _) =>
        {
            if (_phase is "connecting" or "connected" or "stopping") Disconnect();
            else Connect();
        };
        page.Children.Add(connect);
        _statusLine = UiKit.Text(StatusText(), 15, true, _phase == "failed" ? UiKit.Danger : UiKit.Ink);
        _statusLine.TextAlignment = TextAlignment.Center;
        page.Children.Add(_statusLine);
        if (_phase == "failed" && _fail != null)
        {
            page.Children.Add(Note(ConnectText.Headline(_fail.Value) + "\n" + ConnectText.Failure(_fail.Value), true));
            if (!string.IsNullOrEmpty(_detail))
                page.Children.Add(UiKit.Text("جزئیات فنی: " + ConnectText.Clip(LoginLogic.Redact(_detail, _pass ?? "")), 12, false, UiKit.Muted));
        }
        if (SplitRules.NeedsReconnect(_settings.AppliedFingerprint, _settings.Selection(), _self) && _phase == "connected")
        {
            page.Children.Add(Note(SplitRules.ReconnectHint, false));
            page.Children.Add(UiKit.Primary(SplitRules.ReconnectAction, () => { Disconnect(); Connect(); }));
        }
        var stats = new StackPanel();
        var grid = new UniformGrid { Columns = 2 };
        grid.Children.Add(Stat("دریافت", out var downValue, out var downUnit));
        grid.Children.Add(Stat("ارسال", out var upValue, out var upUnit));
        _downValue = downValue;
        _upValue = upValue;
        _downUnit = downUnit;
        _upUnit = upUnit;
        stats.Children.Add(grid);
        _exitBlock = UiKit.Text(_phase == "connected" ? (_exitLine ?? "در حال پیدا کردن شهر…") : "", 14, false, UiKit.Ink);
        _exitBlock.FlowDirection = FlowDirection.LeftToRight;
        stats.Children.Add(_exitBlock);
        if (!string.IsNullOrEmpty(_tunnelIp))
            stats.Children.Add(UiKit.Text("آی‌پی تونل  " + _tunnelIp, 13, false, UiKit.Muted));
        page.Children.Add(UiKit.CardBox(stats));
        page.Children.Add(UiKit.Text("سرور", 13, true, UiKit.Navy));
        var combo = new ComboBox { Margin = new Thickness(0, 4, 0, 8), FlowDirection = FlowDirection.RightToLeft };
        foreach (var row in rows)
            combo.Items.Add(new ComboBoxItem { Content = string.IsNullOrEmpty(row.Name) ? "سرور " + Fmt.Fa(row.Id) : row.Name, Tag = row.Id });
        if (combo.Items.Count == 0) combo.Items.Add("سروری برای این نسخه ثبت نشده است.");
        var prefer = _settings.LastServerId ?? (rows.Count > 0 ? rows[0].Id : 0);
        for (var i = 0; i < combo.Items.Count; i++)
            if (combo.Items[i] is ComboBoxItem item && item.Tag is int id && id == prefer) combo.SelectedIndex = i;
        if (combo.SelectedIndex < 0 && combo.Items.Count > 0) combo.SelectedIndex = 0;
        combo.SelectionChanged += (_, _) =>
        {
            if (combo.SelectedItem is ComboBoxItem item && item.Tag is int id) _serverId = id;
        };
        if (combo.SelectedItem is ComboBoxItem selected && selected.Tag is int sid) _serverId = sid;
        page.Children.Add(combo);
        page.Children.Add(UiKit.Text(SplitRules.Summary(_settings.Selection(), _self), 13, false, UiKit.Muted));
        Root.Children.Clear();
        Root.Children.Add(new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
        PaintRates();
    }

    void ShowApps()
    {
        var selection = _settings.Selection();
        var mode = selection.Mode;
        var picked = new HashSet<string>(selection.Exes, StringComparer.OrdinalIgnoreCase);
        var page = UiKit.Page();
        page.Children.Add(UiKit.Text(SplitRules.Title, 20, true, UiKit.Navy));
        page.Children.Add(UiKit.Text("مشخص کنید کدام برنامه‌ها از تونل بروند و کدام مستقیم.", 14, false, UiKit.Muted));
        var hint = UiKit.Text(SplitRules.ListHint(mode), 13, true, UiKit.Teal);
        var radios = new StackPanel();
        void AddMode(SplitMode m, string title)
        {
            var radio = new RadioButton { Content = title, IsChecked = mode == m, Margin = new Thickness(0, 4, 0, 0), GroupName = "split" };
            radio.Checked += (_, _) =>
            {
                mode = m;
                hint.Text = SplitRules.ListHint(m);
                SaveSplit(mode, picked);
            };
            radios.Children.Add(radio);
            radios.Children.Add(UiKit.Text(SplitRules.ModeDetail(m), 12, false, UiKit.Faint));
        }
        AddMode(SplitMode.All, SplitRules.ModeAll);
        AddMode(SplitMode.Only, SplitRules.ModeOnly);
        AddMode(SplitMode.Except, SplitRules.ModeExcept);
        page.Children.Add(radios);
        page.Children.Add(hint);
        page.Children.Add(Note(SplitRules.SelfReason + "\n" + SplitRules.Limitation, false));
        var search = UiKit.Field();
        search.ToolTip = "جستجوی برنامه";
        page.Children.Add(search);
        var system = new CheckBox { Content = SplitRules.ShowSystem, IsChecked = _settings.ShowSystem, Margin = new Thickness(0, 0, 0, 8) };
        page.Children.Add(system);
        var list = new StackPanel();
        var apps = InstalledApps.Load(_self);
        void Rebuild()
        {
            list.Children.Clear();
            var shown = apps.Where(a => SplitRules.Shown(a, search.Text, system.IsChecked == true)).ToList();
            if (shown.Count == 0)
                list.Children.Add(UiKit.Text(string.IsNullOrWhiteSpace(search.Text) ? SplitRules.EmptyList : SplitRules.EmptySearch, 14, false, UiKit.Muted));
            foreach (var app in shown)
            {
                var box = new CheckBox
                {
                    Content = app.Name + (app.Self ? "  (همیشه داخل تونل)" : ""),
                    IsChecked = app.Self || picked.Contains(SplitRules.NormalizeExe(app.Path)),
                    IsEnabled = !app.Self,
                    Margin = new Thickness(0, 2, 0, 2),
                    ToolTip = app.Path
                };
                box.Checked += (_, _) => { picked.Add(app.Path); SaveSplit(mode, picked); };
                box.Unchecked += (_, _) => { picked.Remove(app.Path); SaveSplit(mode, picked); };
                list.Children.Add(box);
            }
        }
        search.TextChanged += (_, _) => Rebuild();
        system.Checked += (_, _) => { _settings.ShowSystem = true; _settings.Save(); Rebuild(); };
        system.Unchecked += (_, _) => { _settings.ShowSystem = false; _settings.Save(); Rebuild(); };
        Rebuild();
        page.Children.Add(list);
        if (_phase == "connected")
            page.Children.Add(UiKit.Primary(SplitRules.ReconnectAction, () => { Disconnect(); Connect(); ShowHome(); }));
        page.Children.Add(UiKit.Quiet("بازگشت", ShowHome));
        Root.Children.Clear();
        Root.Children.Add(new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
    }

    void SaveSplit(SplitMode mode, IEnumerable<string> exes)
    {
        _settings.Remember(new SplitRules.Selection(mode, new HashSet<string>(exes, StringComparer.OrdinalIgnoreCase)));
        _settings.Save();
    }

    void ShowAbout()
    {
        var page = UiKit.Page();
        page.Children.Add(UiKit.Logo(64) ?? UiKit.Text("viranet", 22, true, UiKit.Navy));
        page.Children.Add(UiKit.Text("نسخهٔ " + Fmt.Fa(AppVersion.Name) + "  ·  کد " + Fmt.Fa(AppVersion.Code), 14, false, UiKit.Muted));
        page.Children.Add(UiKit.CardBox(UiKit.Text(
            "موتور تونل OpenVPN ۲.۶ است، از همان خانوادهٔ ics-openvpn که برنامهٔ اندروید روی آن ساخته شده (پروانهٔ GPLv2).\n" +
            "تقسیم برنامه‌ها با WinDivert ۲.۲ (LGPL-3.0) و اجازهٔ مدیر انجام می‌شود.\n" +
            "فونت وزیرمتن (OFL). نام محصول viranet است. شناسهٔ اندروید ir.viravpn.app فقط برای به‌روزرسانی نصب‌های قبلی است.",
            13, false, UiKit.Ink)));
        _aboutStatus = UiKit.Text(_config.HasBackend ? "برای دیدن نسخهٔ جدید، بررسی را بزنید." : "بررسی خودکار نسخهٔ جدید در این نسخه فعال نیست.", 14);
        _aboutBar = new ProgressBar { Height = 8, Maximum = 1000, Visibility = Visibility.Collapsed, Margin = new Thickness(0, 8, 0, 0) };
        var box = new StackPanel();
        box.Children.Add(_aboutStatus);
        box.Children.Add(_aboutBar);
        page.Children.Add(UiKit.CardBox(box));
        if (_config.HasBackend)
        {
            _aboutButton = UiKit.Primary("بررسی به‌روزرسانی", () =>
            {
                if (_installReady) InstallUpdate();
                else _ = CheckUpdateAsync(true);
            });
            page.Children.Add(_aboutButton);
        }
        page.Children.Add(UiKit.Quiet("بازگشت", () => { if (_user != null) ShowHome(); else ShowLogin(null); }));
        Root.Children.Clear();
        Root.Children.Add(new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
    }

    async Task CheckUpdateAsync(bool force)
    {
        if (!_config.HasBackend || _updateBusy) return;
        _updateBusy = true;
        if (_aboutButton != null) { _aboutButton.IsEnabled = false; _aboutButton.Content = "در حال بررسی…"; }
        if (_aboutStatus != null) _aboutStatus.Text = "در حال بررسی نسخهٔ جدید…";
        try
        {
            using var api = new ApiClient(_config.BackendUrl);
            var json = await api.VersionAsync();
            _update = UpdateLogic.ParseNewer(json, AppVersion.Code);
            if (_update == null)
            {
                if (_aboutStatus != null) _aboutStatus.Text = "شما آخرین نسخه را دارید.";
                if (_aboutButton != null) { _aboutButton.IsEnabled = true; _aboutButton.Content = "بررسی به‌روزرسانی"; }
                return;
            }
            var now = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
            if (!force && UpdateLogic.Snoozed(now, _update.Code, _settings.UpdateSnoozeCode, _settings.UpdateSnoozeUntil))
            {
                _updateBusy = false;
                return;
            }
            _settings.UpdateSnoozeCode = _update.Code;
            _settings.UpdateSnoozeUntil = now + UpdateLogic.SnoozeMs;
            _settings.Save();
            _tray.Balloon("نسخه جدید " + _update.Name, "برای به‌روزرسانی برنامه را باز کنید.");
            if (_aboutStatus != null && !string.IsNullOrWhiteSpace(_update.Notes))
                _aboutStatus.Text = _update.Notes;
            await DownloadUpdateAsync();
        }
        catch (Exception ex)
        {
            if (_aboutStatus != null) { _aboutStatus.Text = ex.Message; _aboutStatus.Foreground = UiKit.Danger; }
            if (_aboutButton != null) { _aboutButton.IsEnabled = true; _aboutButton.Content = "بررسی به‌روزرسانی"; }
        }
        finally { _updateBusy = false; }
    }

    async Task DownloadUpdateAsync()
    {
        if (_update == null) return;
        var dest = Path.Combine(AppPaths.LocalData, "updates", "update.bin");
        Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
        if (_aboutButton != null) _aboutButton.Content = "در حال دریافت…";
        if (_aboutBar != null) _aboutBar.Visibility = Visibility.Visible;
        var handler = new HttpClientHandler { AllowAutoRedirect = false };
        var progress = new Progress<UpdateProgress>(p =>
        {
            if (_aboutBar == null || _aboutStatus == null) return;
            if (p.Total > 0)
            {
                var pct = (int)Math.Clamp(p.Done * 1000L / p.Total, 0, 1000);
                _aboutBar.IsIndeterminate = false;
                _aboutBar.Value = pct;
                _aboutStatus.Text = "در حال دریافت… " + Fmt.Fa(pct / 10) + "٪";
            }
            else _aboutStatus.Text = "در حال دریافت… " + Fmt.Total(p.Done);
        });
        try
        {
            await UpdateLogic.DownloadAsync(handler, new Uri(_config.BackendUrl.TrimEnd('/') + "/"), _update, dest, progress, CancellationToken.None);
            _installReady = true;
            if (_aboutStatus != null) _aboutStatus.Text = "فایل نسخهٔ " + Fmt.Fa(_update.Name) + " آماده است. نصب را تأیید کنید.";
            if (_aboutButton != null)
            {
                _aboutButton.IsEnabled = true;
                _aboutButton.Content = "نصب";
            }
        }
        catch (Exception ex)
        {
            if (_aboutStatus != null) { _aboutStatus.Text = ex.Message; _aboutStatus.Foreground = UiKit.Danger; }
            if (_aboutButton != null) { _aboutButton.IsEnabled = true; _aboutButton.Content = "به‌روزرسانی"; }
        }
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
        System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(setup) { UseShellExecute = true });
        if (_aboutStatus != null) _aboutStatus.Text = "نصب‌کننده باز شد. بعد از پایان، برنامه را دوباره اجرا کنید.";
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
        _exitLine = null;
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
        _helper?.Dispose();
        _helper = new HelperClient();
        var started = DateTime.UtcNow;
        _helper.Event += ev => Dispatcher.BeginInvoke(() => OnTunnel(ev, started, generation));
        var helper = _helper;
        _ = Task.Run(() =>
        {
            try { helper.Start(cmd); }
            catch (ProfileException ex) { Dispatcher.BeginInvoke(() => { if (generation == _generation) Fail(ex.Kind, ex.Message); }); }
            catch (Exception ex) { Dispatcher.BeginInvoke(() => { if (generation == _generation) Fail(FailKind.Service, ex.Message); }); }
        });
    }

    void OnTunnel(TunnelEvent ev, DateTime started, int generation)
    {
        if (generation != _generation) return;
        if (ev.Ev == "bytes")
        {
            _bytesIn = ev.In;
            _bytesOut = ev.Out;
            return;
        }
        if (ev.Ev == "log" && !string.IsNullOrWhiteSpace(ev.Line))
        {
            _detail = ev.Line;
            var kind = ConnectText.Classify(ev.Line);
            if (kind != null && _phase == "connecting")
            {
                var hints = LoginLogic.ReadHints(_account);
                var refined = ConnectText.RefineAuth(kind.Value, true, hints.Expired, hints.Inactive);
                DropTunnel();
                Fail(refined, ev.Line);
            }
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
            if (_statusLine != null && _phase == "connecting") _statusLine.Text = ConnectText.Progress(ev.State);
            var ip = Fmt.TunnelFromState(ev.State, ev.Detail);
            if (ip != null) _tunnelIp = ip;
            if (ev.State.Equals("CONNECTED", StringComparison.OrdinalIgnoreCase))
            {
                _phase = "connected";
                _tray.Status("متصل");
                _tray.Balloon("viranet", "متصل");
                ShowHome();
                _ = LoadExitAsync();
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

    async Task LoadExitAsync()
    {
        try
        {
            using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(8) };
            http.DefaultRequestHeaders.TryAddWithoutValidation("User-Agent", "viranet");
            var json = await http.GetStringAsync("https://ipwho.is/");
            _exitLine = ExitPlace.Line(json);
        }
        catch
        {
            try
            {
                using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(8) };
                var json = await http.GetStringAsync("https://ipapi.co/json/");
                _exitLine = ExitPlace.Line(json);
            }
            catch { _exitLine = "مکان مشخص نشد"; }
        }
        if (_phase == "connected" && _exitBlock != null) _exitBlock.Text = _exitLine;
    }

    void DropTunnel()
    {
        _userStop = true;
        try { _helper?.Disconnect(); } catch (Exception) { }
        _helper = null;
    }

    void Disconnect()
    {
        _phase = "stopping";
        DropTunnel();
        _phase = "idle";
        _tunnelIp = null;
        _exitLine = null;
        _tray.Status("قطع");
        if (_user != null) ShowHome();
    }

    void Fail(FailKind kind, string? detail)
    {
        _phase = "failed";
        _fail = kind;
        _detail = detail;
        _tray.Status(ConnectText.Headline(kind));
        _tray.Balloon(ConnectText.Headline(kind), ConnectText.Failure(kind));
        if (_user != null) ShowHome();
    }

    void ConfirmLogout()
    {
        if (MessageBox.Show(LoginLogic.LogoutBody, LoginLogic.LogoutTitle, MessageBoxButton.OKCancel, MessageBoxImage.Question) != MessageBoxResult.OK)
            return;
        Disconnect();
        _user = _pass = _account = null;
        _settings.ClearSession();
        _settings.Save();
        ShowLogin(null);
    }

    void PaintRates()
    {
        var now = DateTime.UtcNow;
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
        if (_downValue == null) return;
        var down = Fmt.Rate(_phase == "connected" ? _rateIn : -1);
        var up = Fmt.Rate(_phase == "connected" ? _rateOut : -1);
        _downValue.Text = down.Value;
        _upValue.Text = up.Value;
        if (_downUnit != null) _downUnit.Text = down.Unit;
        if (_upUnit != null) _upUnit.Text = up.Unit;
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
        "connecting" => "در حال اتصال…",
        "stopping" => "در حال بستن تونل…",
        "failed" => "اتصال ناموفق",
        _ => "برای اتصال، دکمه را بزنید."
    };

    static Border Note(string text, bool danger) => new()
    {
        Background = danger ? UiKit.DangerSoft : UiKit.Paper,
        BorderBrush = danger ? UiKit.Danger : UiKit.Line,
        BorderThickness = new Thickness(1),
        CornerRadius = new CornerRadius(14),
        Padding = new Thickness(12),
        Margin = new Thickness(0, 8, 0, 8),
        Child = UiKit.Text(text, 13, false, UiKit.Ink)
    };

    static Border Stat(string title, out TextBlock value, out TextBlock unit)
    {
        value = UiKit.Text("—", 22, true);
        unit = UiKit.Text("", 12, false, UiKit.Muted);
        var box = new StackPanel();
        box.Children.Add(UiKit.Text(title, 13, true, UiKit.Muted));
        box.Children.Add(value);
        box.Children.Add(unit);
        return new Border { Child = box, Padding = new Thickness(8), Background = UiKit.Paper, CornerRadius = new CornerRadius(12), Margin = new Thickness(4) };
    }
}
