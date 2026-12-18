# Downloads official OpenVPN 2.6 and WinDivert 2.2 x64 binaries into -Dest.
# Nothing here is a secret. The script prints URLs and file names only.
param([Parameter(Mandatory = $true)][string]$Dest)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
$work = Join-Path $env:TEMP ("viranet-vpn-" + [guid]::NewGuid().ToString("n"))
New-Item -ItemType Directory -Force -Path $work | Out-Null
try {
    $msiUrl = "https://swupdate.openvpn.org/community/releases/OpenVPN-2.6.23-I002-amd64.msi"
    $msi = Join-Path $work "OpenVPN.msi"
    Write-Host "OpenVPN $msiUrl"
    Invoke-WebRequest -Uri $msiUrl -OutFile $msi
    $extracted = Join-Path $work "extracted"
    New-Item -ItemType Directory -Force -Path $extracted | Out-Null
    $target = $extracted.TrimEnd('\') + '\'
    $proc = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -ArgumentList @("/a", $msi, "/qn", "TARGETDIR=$target") -Wait -PassThru
    if ($proc.ExitCode -ne 0) { throw "msiexec exited $($proc.ExitCode)" }
    $ovpn = Get-ChildItem -Path $extracted -Recurse -Filter openvpn.exe | Select-Object -First 1
    if (-not $ovpn) { throw "openvpn.exe was not inside the installer" }
    Copy-Item -Force $ovpn.FullName (Join-Path $Dest "openvpn.exe")
    # openvpnservmsg.dll only holds event-log strings for openvpnserv.exe, which viranet does not use (and it is unsigned).
    Get-ChildItem $ovpn.DirectoryName -Filter *.dll | Where-Object { $_.Name -ne "openvpnservmsg.dll" } | ForEach-Object { Copy-Item -Force $_.FullName $Dest }
    # The tunnel service calls WintunCreateAdapter itself, so it needs the 0.14 API: always the official 0.14.1 build.
    $wintunZip = Join-Path $work "wintun.zip"
    Write-Host "Wintun https://www.wintun.net/builds/wintun-0.14.1.zip"
    Invoke-WebRequest -Uri "https://www.wintun.net/builds/wintun-0.14.1.zip" -OutFile $wintunZip
    $wintunHash = (Get-FileHash -Algorithm SHA256 $wintunZip).Hash.ToLowerInvariant()
    if ($wintunHash -ne "07c256185d6ee3652e09fa55c0b673e2624b565e02c4b9091c79ca7d2f24ef51") { throw "wintun zip hash mismatch: $wintunHash" }
    Expand-Archive -Path $wintunZip -DestinationPath (Join-Path $work "wintun") -Force
    $wintun = Get-ChildItem (Join-Path $work "wintun") -Recurse -Filter wintun.dll |
        Where-Object { $_.FullName -match '\\amd64\\' } | Select-Object -First 1
    if (-not $wintun) { throw "wintun.dll (amd64) was not in the official wintun zip" }
    Copy-Item -Force $wintun.FullName (Join-Path $Dest "wintun.dll")

    $zipUrl = "https://github.com/basil00/WinDivert/releases/download/v2.2.2/WinDivert-2.2.2-A.zip"
    $zip = Join-Path $work "WinDivert.zip"
    Write-Host "WinDivert $zipUrl"
    Invoke-WebRequest -Uri $zipUrl -OutFile $zip
    Expand-Archive -Path $zip -DestinationPath (Join-Path $work "wd") -Force
    $dll = Get-ChildItem (Join-Path $work "wd") -Recurse -Filter WinDivert.dll | Where-Object { $_.FullName -match '\\x64\\' } | Select-Object -First 1
    $sys = Get-ChildItem (Join-Path $work "wd") -Recurse -Filter WinDivert64.sys | Select-Object -First 1
    if (-not $dll -or -not $sys) { throw "WinDivert x64 binaries were not in the zip" }
    Copy-Item -Force $dll.FullName (Join-Path $Dest "WinDivert.dll")
    Copy-Item -Force $sys.FullName (Join-Path $Dest "WinDivert64.sys")
    Write-Host "Ready: openvpn.exe, wintun.dll, WinDivert.dll, WinDivert64.sys"
}
finally {
    if (Test-Path $work) { Remove-Item -Recurse -Force $work }
}
