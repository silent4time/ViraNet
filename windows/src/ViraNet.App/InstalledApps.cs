using System.Globalization;
using Microsoft.Win32;

namespace ViraNet.Desktop;

public static class InstalledApps
{
    public static List<SplitRules.AppEntry> Load(string selfExe)
    {
        var map = new Dictionary<string, SplitRules.AppEntry>(StringComparer.OrdinalIgnoreCase);
        void Add(string? name, string? path, bool system)
        {
            var exe = SplitRules.NormalizeExe(path);
            if (exe.Length < 4 || !exe.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)) return;
            var self = SplitRules.PathEquals(exe, selfExe);
            var label = string.IsNullOrWhiteSpace(name) ? Path.GetFileNameWithoutExtension(exe) : name.Trim();
            map[exe] = new SplitRules.AppEntry(label, exe, system || SplitRules.IsSystemPath(exe), self);
        }
        foreach (var root in new[] { Registry.LocalMachine, Registry.CurrentUser })
        {
            foreach (var sub in new[] { @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", @"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall" })
            {
                using var key = root.OpenSubKey(sub);
                if (key == null) continue;
                foreach (var childName in key.GetSubKeyNames())
                {
                    using var child = key.OpenSubKey(childName);
                    if (child == null) continue;
                    var display = child.GetValue("DisplayName") as string;
                    var icon = child.GetValue("DisplayIcon") as string;
                    var loc = child.GetValue("InstallLocation") as string;
                    var path = icon;
                    if (!string.IsNullOrEmpty(path))
                    {
                        var comma = path.LastIndexOf(',');
                        if (comma > 0 && path[(comma + 1)..].Trim().All(char.IsDigit)) path = path[..comma];
                        path = path.Trim().Trim('"');
                    }
                    if (string.IsNullOrEmpty(path) || !path.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
                    {
                        if (!string.IsNullOrEmpty(loc))
                        {
                            try
                            {
                                var found = Directory.Exists(loc)
                                    ? Directory.EnumerateFiles(loc, "*.exe", SearchOption.TopDirectoryOnly).FirstOrDefault()
                                    : null;
                                path = found;
                            }
                            catch (IOException) { path = null; }
                            catch (UnauthorizedAccessException) { path = null; }
                        }
                    }
                    Add(display, path, false);
                }
            }
        }
        try
        {
            foreach (var process in System.Diagnostics.Process.GetProcesses())
            {
                try
                {
                    var path = process.MainModule?.FileName;
                    Add(process.ProcessName, path, SplitRules.IsSystemPath(path ?? ""));
                }
                catch { }
                finally { process.Dispose(); }
            }
        }
        catch { }
        Add("viranet", selfExe, false);
        var fa = StringComparer.Create(CultureInfo.GetCultureInfo("fa-IR"), true);
        return map.Values.OrderBy(a => a.Self ? 0 : 1).ThenBy(a => a.Name, fa).ToList();
    }
}
