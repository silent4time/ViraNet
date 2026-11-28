using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.ServiceProcess;

namespace ViraNet.Desktop;

/// <summary>
/// "ViraNetTunnel" Windows service, installed once by the setup and running as LocalSystem. It owns openvpn.exe,
/// the Wintun adapter and WinDivert, so the app itself never needs administrator rights (no UAC prompt per
/// connect or server switch). Wintun ring registration needs SYSTEM, not just an elevated administrator.
/// </summary>
public sealed class TunnelService : ServiceBase
{
    public const string Name = "ViraNetTunnel";
    Thread? _thread;
    volatile bool _stopping;
    NamedPipeServerStream? _pipe;

    public TunnelService()
    {
        ServiceName = Name;
        CanStop = true;
        CanShutdown = true;
        AutoLog = false;
    }

    protected override void OnStart(string[] args)
    {
        _thread = new Thread(Loop) { IsBackground = true, Name = "viranet-service" };
        _thread.Start();
    }

    protected override void OnStop() => Halt();
    protected override void OnShutdown() => Halt();

    void Halt()
    {
        _stopping = true;
        try { _pipe?.Dispose(); } catch (Exception) { }
        _thread?.Join(8000);
        Wintun.Close();
    }

    static PipeSecurity Acl()
    {
        var sec = new PipeSecurity();
        // LocalSystem's default owner is Administrators, which made the client's "owner is SYSTEM"
        // check fail even for our own service. Set the owner explicitly.
        var system = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
        sec.SetOwner(system);
        sec.AddAccessRule(new PipeAccessRule(system, PipeAccessRights.FullControl, AccessControlType.Allow));
        sec.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null), PipeAccessRights.ReadWrite, AccessControlType.Allow));
        // The signed-in desktop user (INTERACTIVE). Remote and network logons get no access.
        sec.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.InteractiveSid, null), PipeAccessRights.ReadWrite, AccessControlType.Allow));
        return sec;
    }

    void Loop()
    {
        var first = true;
        while (!_stopping)
        {
            try
            {
                // FirstPipeInstance on start: if another process already owns the name, fail instead of sharing it.
                var options = PipeOptions.Asynchronous | (first ? PipeOptions.FirstPipeInstance : PipeOptions.None);
                first = false;
                using var pipe = NamedPipeServerStreamAcl.Create(PipePeer.PipeName, PipeDirection.InOut, 1,
                    PipeTransmissionMode.Byte, options, 4096, 4096, Acl());
                _pipe = pipe;
                pipe.WaitForConnection();
                if (_stopping) break;
                if (!PipePeer.ClientIsOurApp(pipe))
                {
                    Trace("refused a pipe client that is not ViraNet.exe from the install folder");
                    continue;
                }
                TunnelHost.Serve(pipe, Trace);
            }
            catch (Exception ex) when (!_stopping)
            {
                Trace(ex.GetType().Name + ": " + ex.Message);
                Thread.Sleep(500);
            }
            catch (Exception) { }
        }
    }

    static void Trace(string message)
    {
        try
        {
            var dir = Path.Combine(AppPaths.ProgramData, "logs");
            Directory.CreateDirectory(dir);
            var file = Path.Combine(dir, "service.log");
            if (File.Exists(file) && new FileInfo(file).Length > 512 * 1024) File.Delete(file);
            File.AppendAllText(file, DateTime.Now.ToString("s") + " " + message + "\n");
        }
        catch (Exception) { }
    }
}
