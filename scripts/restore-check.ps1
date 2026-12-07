#Requires -Version 7.4
# Restore an encrypted copy into a throwaway database and count its rows; the working database is not touched.
param(
    [Parameter(Mandatory)] [string]$Backup,
    [Parameter(Mandatory)] [string]$KeyFile
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$box = 'macalla-restore-check'
$plain = Join-Path ([IO.Path]::GetTempPath()) 'macalla-restore-check.dump'
try {
    age -d -i $KeyFile -o $plain $Backup
    docker run -d --rm --name $box -e POSTGRES_USER=macalla -e POSTGRES_PASSWORD=throwaway -e POSTGRES_DB=macalla pgvector/pgvector:pg17 | Out-Null
    # A TCP check, because the setup server of the image answers on the socket before the real one starts.
    foreach ($i in 1..60) {
        $PSNativeCommandUseErrorActionPreference = $false
        docker exec $box pg_isready -h 127.0.0.1 -U macalla | Out-Null
        $ready = $LASTEXITCODE -eq 0
        $PSNativeCommandUseErrorActionPreference = $true
        if ($ready) { break }
        Start-Sleep 1
    }
    if (-not $ready) { throw 'The throwaway database did not start' }
    docker cp $plain "${box}:/tmp/backup.dump"
    docker exec $box pg_restore -U macalla -d macalla --exit-on-error /tmp/backup.dump
    docker exec $box psql -U macalla -d macalla -c 'select (select count(*) from users) as users, (select count(*) from videos) as videos, (select count(*) from questions) as questions, (select version_num from alembic_version) as schema'
}
finally {
    if (Test-Path $plain) { Remove-Item $plain }
    $PSNativeCommandUseErrorActionPreference = $false
    docker rm -f -v $box 2>$null | Out-Null
}
