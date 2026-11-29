using System.Windows;

namespace ViraNet.Desktop;

public partial class App : Application
{
    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        StartupClock.Mark("OnStartup");
        if (e.Args.Length >= 2 && e.Args[0] == "--startup-time") StartupClock.ReportFile = e.Args[1];
        if (e.Args.Length >= 1 && e.Args[0] == "--service")
        {
            // Started by the service control manager (LocalSystem). No window.
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            Task.Run(() =>
            {
                System.ServiceProcess.ServiceBase.Run(new TunnelService());
                Dispatcher.Invoke(() => Shutdown(0));
            });
            return;
        }

        if (e.Args.Length >= 2 && e.Args[0] == "--selftest")
        {
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            var report = e.Args[1];
            var creds = e.Args.Length >= 3 ? e.Args[2] : null;
            Task.Run(() =>
            {
                var code = SelfTest.Run(report, creds);
                Dispatcher.Invoke(() => Shutdown(code));
            });
            return;
        }

        if (e.Args.Length >= 2 && e.Args[0] == "--identity-probe")
        {
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            var report = e.Args[1];
            Task.Run(() =>
            {
                var code = SelfTest.Probe(report);
                Dispatcher.Invoke(() => Shutdown(code));
            });
            return;
        }

        if (e.Args.Length >= 2 && e.Args[0] == "--preview")
        {
            // Screenshots for CI. Sample data only; nothing is saved and nothing is sent.
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            var folder = e.Args[1];
            var code = 0;
            try
            {
                var preview = new MainWindow(true)
                {
                    WindowStartupLocation = WindowStartupLocation.Manual,
                    Left = -32000,
                    Top = 0,
                    ShowInTaskbar = false,
                    ShowActivated = false
                };
                MainWindow = preview;
                preview.Show();
                preview.RenderPreviews(folder);
                preview.Close();
            }
            catch (Exception ex)
            {
                code = 1;
                try
                {
                    System.IO.Directory.CreateDirectory(folder);
                    System.IO.File.WriteAllText(System.IO.Path.Combine(folder, "preview-error.txt"), ex.ToString());
                }
                catch (Exception) { }
            }
            Shutdown(code);
            return;
        }

        var window = new MainWindow();
        MainWindow = window;
        // "--minimized" comes from the optional sign-in start entry written by the installer.
        if (e.Args.Contains("--minimized")) window.WindowState = WindowState.Minimized;
        window.Show();
    }
}
