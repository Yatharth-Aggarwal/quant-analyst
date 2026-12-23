<#
.SYNOPSIS
  Dump the Quant Analyst database to data\backups\db\ and, with -CopyTo, copy the dump and the
  data\ folder to another drive or a synced folder.

.EXAMPLE
  .\scripts\backup.ps1
  .\scripts\backup.ps1 -CopyTo "E:\quant-backups"
#>
param(
    [string]$CopyTo = "",
    [int]$KeepDumps = 8
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$stamp = Get-Date -Format "yyyy-MM-dd"
$dir = Join-Path $root "data\backups\db"
New-Item -ItemType Directory -Force $dir | Out-Null
$file = Join-Path $dir "quant-$stamp.dump"

# Dump inside the container and copy the file out: PowerShell 5.1 '>' would corrupt binary output.
docker compose exec -T db pg_dump -U quant -Fc -f /tmp/quant.dump quant
if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }
docker compose cp db:/tmp/quant.dump $file
if ($LASTEXITCODE -ne 0) { throw "copying the dump out of the container failed" }
docker compose exec -T db rm -f /tmp/quant.dump | Out-Null
Write-Host ("dump: {0} ({1:N0} MB)" -f $file, ((Get-Item $file).Length / 1MB))

# Keep the newest $KeepDumps dumps.
Get-ChildItem $dir -Filter "quant-*.dump" | Sort-Object Name -Descending |
    Select-Object -Skip $KeepDumps | Remove-Item -Confirm:$false

if ($CopyTo) {
    New-Item -ItemType Directory -Force $CopyTo | Out-Null
    # /MIR mirrors data\ (deletions too) into the target's data\ folder only.
    robocopy (Join-Path $root "data") (Join-Path $CopyTo "data") /MIR /R:2 /W:5 /NFL /NDL /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy failed with code $LASTEXITCODE" }
    Write-Host "copied data\ to $CopyTo\data"
}
