#Requires -Version 7.4
# Copy new encrypted backups from the home server into Google Drive; existing files are never overwritten.
param(
    [string]$Server = 'piglet@100.115.170.42',
    [string]$Key = "$HOME\.ssh\macalla_backup",
    [string]$RemoteDir = '/mnt/backup/macalla-backup',
    [string]$Dest = 'G:\My Drive\macalla-server-backup',
    [int]$Keep = 30
)
$ErrorActionPreference = 'Stop'
$sshOpts = @('-i', $Key, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15')

if (-not (Test-Path 'G:\My Drive')) { throw 'Google Drive is not available (G:\My Drive)' }
New-Item -ItemType Directory -Force -Path $Dest | Out-Null

# Name and size of every copy on the server.
$remote = ssh @sshOpts $Server "cd $RemoteDir && stat -c '%n %s' macalla-*.dump.age"
if ($LASTEXITCODE -ne 0 -or -not $remote) { throw 'Could not list backups on the server' }

$copied = 0
foreach ($line in $remote) {
    $name, $size = $line -split ' '
    $target = Join-Path $Dest $name
    if ((Test-Path $target) -and ((Get-Item $target).Length -eq [long]$size)) { continue }
    $part = "$target.part"
    scp @sshOpts "${Server}:$RemoteDir/$name" $part
    if ($LASTEXITCODE -ne 0) { throw "Copy failed: $name" }
    if ((Get-Item $part).Length -ne [long]$size) { Remove-Item $part; throw "Size mismatch: $name" }
    Move-Item $part $target -Force
    $copied++
    Write-Host "Copied: $name"
}
Write-Host "Done. New copies: $copied"

# Keep only the newest $Keep copies.
Get-ChildItem $Dest -Filter 'macalla-*.dump.age' | Sort-Object Name -Descending | Select-Object -Skip $Keep | Remove-Item