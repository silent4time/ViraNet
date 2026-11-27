# Places config.json and servers/*.json next to the published exe.
# The template has an empty backend URL and an empty key passphrase.
# Pass -Release only on a private machine. The passphrase is read from the environment and never printed.
param(
    [Parameter(Mandatory = $true)][string]$Dest,
    [switch]$Release
)
$ErrorActionPreference = "Stop"
$repo = Resolve-Path (Join-Path $PSScriptRoot "..\..")
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
$serverOut = Join-Path $Dest "servers"
New-Item -ItemType Directory -Force -Path $serverOut | Out-Null
$template = Get-Content -Raw -Encoding UTF8 (Join-Path $repo "windows\config\config.template.json") | ConvertFrom-Json
if ($Release) {
    $url = $env:VIRANET_BACKEND_URL
    if ([string]::IsNullOrWhiteSpace($url)) { $url = $env:VIRA_BACKEND_URL }
    $pass = $env:VIRANET_OVPN_KEY_PASSPHRASE
    if ([string]::IsNullOrWhiteSpace($url) -or [string]::IsNullOrWhiteSpace($pass)) {
        throw "Release config needs VIRANET_BACKEND_URL and VIRANET_OVPN_KEY_PASSPHRASE in the environment."
    }
    $template.backend_url = $url.Trim().TrimEnd("/")
    $template.key_passphrase = $pass.TrimEnd("`r", "`n")
    $template.server_group = "auto"
    Write-Host "Release config: backend host set, key passphrase set (value not printed)"
}
else {
    Write-Host "Template config: empty backend URL, empty key passphrase"
}
$template | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $Dest "config.json")

function Fa([int]$n) {
    $digits = "۰۱۲۳۴۵۶۷۸۹".ToCharArray()
    $chars = foreach ($ch in $n.ToString().ToCharArray()) { $digits[[int]$ch - [int][char]'0'] }
    return -join $chars
}
function Read-Ovpn([string]$name) {
    $path = Join-Path $repo "backend\seed\$name.ovpn"
    if (-not (Test-Path $path)) { return $null }
    return Get-Content -Raw -Encoding UTF8 $path
}
function Write-Pack([string]$group, $rows) {
    $servers = @()
    foreach ($row in $rows) {
        $ovpns = @()
        $ok = $true
        foreach ($file in $row.Files) {
            $text = Read-Ovpn $file
            if (-not $text) { $ok = $false; break }
            $ovpns += $text
        }
        if (-not $ok) { return $false }
        $servers += [ordered]@{ id = $row.Id; name = ("سرور " + (Fa $row.Id)); country = ""; ovpns = $ovpns }
    }
    $doc = [ordered]@{ format = "viranet-servers-v1"; group = $group; servers = $servers }
    $doc | ConvertTo-Json -Depth 8 | Set-Content -Encoding UTF8 (Join-Path $serverOut "$group.json")
    return $true
}
$mr = @(
    [pscustomobject]@{ Id = 1; Files = @("new-1") },
    [pscustomobject]@{ Id = 2; Files = @("new-2") }
)
$old = @()
1..6 | ForEach-Object { $old += [pscustomobject]@{ Id = $_; Files = @("old-$_") } }
$old += [pscustomobject]@{ Id = 7; Files = @("old-7", "old-8") }
$baked = (Write-Pack "mr" $mr) -and (Write-Pack "s1s7" $old)
if (-not $baked) {
    Copy-Item (Join-Path $repo "windows\config\servers\*") $serverOut -Force
    Write-Host "Seed profiles were not both present; wrote empty server packs"
}
else {
    Write-Host "Baked server packs from backend/seed (encrypted keys, no passphrase in config unless -Release)"
}
