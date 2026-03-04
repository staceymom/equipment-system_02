param(
    [string]$Host = "localhost",
    [string]$Port = "5432",
    [string]$DbName = "equip",
    [string]$User = "app",
    [string]$OutDir = ".\backups"
)

if (-not (Test-Path $OutDir)) {
    New-Item -ItemType Directory -Path $OutDir | Out-Null
}

$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$outfile = Join-Path $OutDir "$DbName`_$timestamp.dump"

Write-Host "Backing up database to $outfile ..."
pg_dump -h $Host -p $Port -U $User -Fc $DbName -f $outfile

if ($LASTEXITCODE -ne 0) {
    Write-Error "Backup failed."
    exit 1
}

Write-Host "Backup completed successfully."
