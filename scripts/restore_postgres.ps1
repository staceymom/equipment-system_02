param(
    [Parameter(Mandatory = $true)][string]$DumpFile,
    [string]$Host = "localhost",
    [string]$Port = "5432",
    [string]$DbName = "equip",
    [string]$User = "app"
)

if (-not (Test-Path $DumpFile)) {
    Write-Error "Dump file not found: $DumpFile"
    exit 1
}

Write-Host "Restoring database from $DumpFile ..."
pg_restore -h $Host -p $Port -U $User -d $DbName --clean --if-exists $DumpFile

if ($LASTEXITCODE -ne 0) {
    Write-Error "Restore failed."
    exit 1
}

Write-Host "Restore completed successfully."
