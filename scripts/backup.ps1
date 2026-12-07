#Requires -Version 7.4
# Dump the database, encrypt it for the given age public key and keep the newest copies in the target folder.
param(
    [Parameter(Mandatory)] [string]$Target,
    [Parameter(Mandatory)] [string]$Recipient,
    [int]$Keep = 7
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-Location (Split-Path $PSScriptRoot)

if (-not (Test-Path $Target)) { throw "Target folder not found: $Target" }
$name = "macalla-$(Get-Date -Format yyyy-MM-dd_HHmmss).dump"
$plain = Join-Path ([IO.Path]::GetTempPath()) $name
try {
    docker compose -f docker-compose.yml up -d --no-recreate --wait postgres
    # Copies of an emptied database would push out every good one.
    $videos = docker compose -f docker-compose.yml exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select count(*) from videos"'
    if ([int]$videos -eq 0) { throw 'The database holds no videos: no copy made, the old ones are kept' }
    docker compose -f docker-compose.yml exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/backup.dump'
    docker compose -f docker-compose.yml cp postgres:/tmp/backup.dump $plain
    # Written under a temporary name, so that a failed run never looks like a good copy.
    age -r $Recipient -o (Join-Path $Target "$name.part") $plain
    Move-Item (Join-Path $Target "$name.part") (Join-Path $Target "$name.age")
}
finally {
    $PSNativeCommandUseErrorActionPreference = $false
    docker compose -f docker-compose.yml exec -T postgres rm -f /tmp/backup.dump 2>$null
    # The unencrypted dump holds notes and questions of the users.
    if (Test-Path $plain) { Remove-Item $plain }
    Remove-Item (Join-Path $Target "$name.part") -ErrorAction Ignore
}
Get-ChildItem $Target -Filter 'macalla-*.dump.age' | Sort-Object Name -Descending | Select-Object -Skip $Keep | Remove-Item
Write-Output "Saved $name.age"
