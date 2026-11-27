namespace ViraNet.Desktop;

public static class AppPaths
{
    public static string ExeDir =>
        Path.GetDirectoryName(Environment.ProcessPath) ?? AppContext.BaseDirectory;

    public static string ProgramData =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "ViraNet");

    public static string LocalData =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ViraNet");

    public static string MachineConfig => Path.Combine(ProgramData, "config.json");
    public static string BesideConfig => Path.Combine(ExeDir, "config.json");
    public static string SettingsFile => Path.Combine(LocalData, "settings.json");
    public static string VpnDir => Path.Combine(ExeDir, "vpn");
    public static string OpenVpnExe => Path.Combine(VpnDir, "openvpn.exe");

    public static string ServerDir()
    {
        var machine = Path.Combine(ProgramData, "servers");
        if (File.Exists(Path.Combine(machine, "mr.json")) || File.Exists(Path.Combine(machine, "s1s7.json")))
            return machine;
        return Path.Combine(ExeDir, "servers");
    }

    public static void EnsureLocal() => Directory.CreateDirectory(LocalData);
}
