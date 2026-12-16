# Runs the batch_l3 Django command in a one-off Docker container.
#
# batch_l3 copies the .dcm files into Mosamatic3 datasets, queues the
# default_body_composition pipeline per batch, waits for it and exports each batch's
# scores CSV. The pipeline runs in the pipeline-worker container, so start the stack
# first (run-dockerall.ps1 or run-dockerallfromdockerhub.ps1) with the same compose file.
#
# Edit the settings below, then run from any folder:
#   powershell -ExecutionPolicy Bypass -File .\run-batchl3.ps1
#
# The script mounts the folders you choose into the container for this run only, so
# docker-compose-dev.yml does not need editing. A host folder such as M:\data\L3
# appears inside the container as /mnt/host/M/data/L3.
#
# To resume an interrupted run, run the script again with the same settings.

# ============================== Settings ==============================

# Folder with the L3 .dcm files (subfolders are searched too). Mounted read-only.
$InputDir = "M:\data\mosamatic\extracted_from_L"

# Folder for the batch score CSVs and the batch manifest. Created if it does not exist.
$ExportDir = "M:\data\mosamatic\extracted_from_L_results"

# Existing Mosamatic3 user that will own the batch datasets and pipeline runs.
$Username = "admin"

# Number of images per batch. Keep it the same when resuming a run.
$BatchSize = 100

# How often, in seconds, to check whether a batch's pipeline run has finished.
$PollSeconds = 10

# $true: retry batches whose pipeline run failed or was canceled.
$RetryFailed = $false

# docker-compose-dev.yml uses the locally built image; docker-compose.yml uses the
# image from Docker Hub. Use the compose file the running stack was started with.
$ComposeFile = "docker-compose-dev.yml"

# $true: print the Docker command without running it.
$ShowCommandOnly = $false

# ======================================================================

$ErrorActionPreference = "Stop"
$ContainerHostRoot = "/mnt/host"
$OnWindows = ($PSVersionTable.PSEdition -eq "Desktop") -or $IsWindows

function Get-FullHostPath([string]$Path, [string]$BaseDir) {
    if (-not [System.IO.Path]::IsPathRooted($Path)) { $Path = Join-Path $BaseDir $Path }
    $full = [System.IO.Path]::GetFullPath($Path)
    if ($full.Length -gt 3) { $full = $full.TrimEnd('\', '/') }
    return $full
}

function ConvertTo-ContainerPath([string]$FullPath) {
    if ($FullPath -match '^([A-Za-z]):[\\/]?(.*)$') {
        $rest = $Matches[2] -replace '\\', '/'
        return ("$ContainerHostRoot/" + $Matches[1].ToUpper() + "/" + $rest).TrimEnd('/')
    }
    if ($FullPath -match '^\\\\(.*)$') {
        return "$ContainerHostRoot/unc/" + ($Matches[1] -replace '\\', '/')
    }
    return "$ContainerHostRoot$FullPath"
}

function Test-InsideFolder([string]$Path, [string]$Folder) {
    $comparison = if ($OnWindows) { [System.StringComparison]::OrdinalIgnoreCase } else { [System.StringComparison]::Ordinal }
    if ($Path.Equals($Folder, $comparison)) { return $true }
    $prefix = $Folder.TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
    return $Path.StartsWith($prefix, $comparison)
}

function Stop-WithError([string]$Message) {
    Write-Host "ERROR: $Message" -ForegroundColor Red
    exit 1
}

$scriptDir = $PSScriptRoot

# --- Check the settings ---
$inputFull = Get-FullHostPath $InputDir $scriptDir
$exportFull = Get-FullHostPath $ExportDir $scriptDir
if (-not (Test-Path -LiteralPath $inputFull -PathType Container)) { Stop-WithError "Input folder not found: $inputFull" }
if (Test-InsideFolder $exportFull $inputFull) { Stop-WithError "The export folder must not be inside the input folder (it is mounted read-only): $exportFull" }
if (-not $Username) { Stop-WithError "Set `$Username to an existing Mosamatic3 user" }
if ($BatchSize -lt 1 -or $PollSeconds -lt 1) { Stop-WithError "`$BatchSize and `$PollSeconds must be positive" }
if (-not (Test-Path -LiteralPath (Join-Path $scriptDir $ComposeFile))) { Stop-WithError "Compose file not found: $ComposeFile" }
$dcmCount = @(Get-ChildItem -LiteralPath $inputFull -Recurse -File -Filter "*.dcm" -ErrorAction SilentlyContinue).Count
if ($dcmCount -eq 0) { Stop-WithError "No .dcm files found in $inputFull" }

# --- Build the Docker command ---
$inputContainer = ConvertTo-ContainerPath $inputFull
$exportContainer = ConvertTo-ContainerPath $exportFull
$dockerArgs = @(
    "compose", "-f", $ComposeFile, "run", "--rm", "--no-deps",
    "-v", "${inputFull}:${inputContainer}:ro",
    "-v", "${exportFull}:${exportContainer}",
    "cli",
    "python", "manage.py", "batch_l3", $inputContainer,
    "--username", $Username,
    "--batch-size", "$BatchSize",
    "--export-dir", $exportContainer,
    "--poll-seconds", "$PollSeconds"
)
if ($RetryFailed) { $dockerArgs += "--retry-failed" }

Write-Host "Input folder : $inputFull -> $inputContainer ($dcmCount .dcm files)"
Write-Host "Export folder: $exportFull -> $exportContainer"
Write-Host ""
Write-Host ("docker " + (($dockerArgs | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join " "))
Write-Host ""

if ($ShowCommandOnly) { exit 0 }

Push-Location $scriptDir
try {
    # The pipeline runs in the stack's worker containers, so they must be running.
    $running = @(docker compose -f $ComposeFile ps --services --status running)
    if ($LASTEXITCODE -ne 0) { Stop-WithError "Cannot reach Docker. Is Docker Desktop running?" }
    foreach ($service in "redis", "pipeline-worker", "task-worker") {
        if ($running -notcontains $service) {
            Stop-WithError "Service '$service' is not running. Start the stack first (run-dockerall.ps1 for docker-compose-dev.yml)."
        }
    }
    New-Item -ItemType Directory -Force -Path $exportFull | Out-Null
    & docker @dockerArgs
    $exitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}
exit $exitCode
