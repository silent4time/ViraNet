using System.Windows;

namespace ViraNet.Desktop;

public partial class App : Application
{
    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        if (e.Args.Length >= 2 && e.Args[0] == "--helper")
        {
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            var args = e.Args;
            Task.Run(() =>
            {
                var code = HelperServer.Run(args);
                Dispatcher.Invoke(() => Shutdown(code));
            });
            return;
        }

        var window = new MainWindow();
        MainWindow = window;
        window.Show();
    }
}
