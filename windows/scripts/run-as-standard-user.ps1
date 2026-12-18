<#
  CI only (Windows PowerShell 5.1, run by the elevated runner). Runs the installed ViraNet.exe the way a normal
  user's PC does: a local account that is only in Users (no Administrators, medium integrity), interactive logon
  (INTERACTIVE SID, same desktop session) via CreateProcessWithLogonW (.NET ProcessStartInfo with credentials).

  -Mode whoami    : writes `whoami /groups` of that account
  -Mode probe     : ViraNet.exe --identity-probe <report>
  -Mode selftest  : ViraNet.exe --selftest <report> <credsFile>  (account from VIRANET_TEST_USER/PASS)

  The local account password is random per call, masked in the log, and never written to disk.
#>
param(
  [Parameter(Mandatory = $true)][ValidateSet('whoami', 'probe', 'selftest')][string]$Mode,
  [Parameter(Mandatory = $true)][string]$Report,
  [int]$TimeoutSec = 600
)
$ErrorActionPreference = 'Stop'
$name = 'vnstd'

$bytes = New-Object byte[] 18
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$plain = 'Vn!' + ([Convert]::ToBase64String($bytes) -replace '[+/=]', 'x') + '7q'
if ($env:GITHUB_ACTIONS) { Write-Host "::add-mask::$plain" }
$secure = ConvertTo-SecureString $plain -AsPlainText -Force

if (Get-LocalUser -Name $name -ErrorAction SilentlyContinue) {
  Set-LocalUser -Name $name -Password $secure
} else {
  New-LocalUser -Name $name -Password $secure -PasswordNeverExpires -AccountNeverExpires -Description 'ViraNet CI standard user' | Out-Null
}
$usersGroup = (Get-LocalGroup -SID 'S-1-5-32-545').Name
$adminsGroup = (Get-LocalGroup -SID 'S-1-5-32-544').Name
if (-not (Get-LocalGroupMember -Group $usersGroup | Where-Object { $_.Name -match "\\$name$" })) {
  Add-LocalGroupMember -Group $usersGroup -Member $name
}
if (Get-LocalGroupMember -Group $adminsGroup | Where-Object { $_.Name -match "\\$name$" }) {
  throw "$name must not be an administrator"
}

$dir = Split-Path -Parent $Report
New-Item -ItemType Directory -Force -Path $dir | Out-Null
& icacls $dir /grant "${name}:(OI)(CI)M" | Out-Null
if (Test-Path $Report) { Remove-Item $Report -Force }

$exe = Join-Path $env:ProgramFiles 'ViraNet\ViraNet.exe'
$psi = New-Object Diagnostics.ProcessStartInfo
$psi.UseShellExecute = $false
$psi.UserName = $name
$psi.Domain = $env:COMPUTERNAME
$psi.Password = $secure
$psi.LoadUserProfile = $true
$psi.WorkingDirectory = Split-Path -Parent $exe
$creds = $null
switch ($Mode) {
  'whoami' {
    $psi.FileName = "$env:SystemRoot\System32\cmd.exe"
    $psi.Arguments = "/c whoami /user /groups > `"$Report`" 2>&1"
  }
  'probe' {
    $psi.FileName = $exe
    $psi.Arguments = "--identity-probe `"$Report`""
  }
  'selftest' {
    if (-not $env:VIRANET_TEST_USER -or -not $env:VIRANET_TEST_PASS) { throw 'no test account in the environment' }
    $creds = Join-Path $dir 'creds.txt'
    Set-Content -Path $creds -Value @($env:VIRANET_TEST_USER, $env:VIRANET_TEST_PASS) -Encoding UTF8
    & icacls $creds /inheritance:r /grant "${name}:(R,D)" /grant '*S-1-5-32-544:F' | Out-Null
    $psi.FileName = $exe
    $psi.Arguments = "--selftest `"$Report`" `"$creds`""
  }
}
try {
  $p = [Diagnostics.Process]::Start($psi)
  if (-not $p.WaitForExit($TimeoutSec * 1000)) { $p.Kill(); throw "$Mode timed out" }
  $code = $p.ExitCode
} finally {
  if ($creds -and (Test-Path $creds)) { Remove-Item $creds -Force }
}
Write-Host "$Mode as $name exit $code"
if (Test-Path $Report) { Get-Content $Report | ForEach-Object { Write-Host $_ } } else { Write-Host "(no report written)" }
exit $code
