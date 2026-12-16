# Runs the batch_slice_select Django command in a one-off Docker container.
#
# Edit the settings below, then run from any folder:
#   powershell -ExecutionPolicy Bypass -File .\run-sliceselect.ps1
#
# The script mounts the folders you choose into the container for this run only, so
# docker-compose-dev.yml does not need editing. A host folder such as M:\data\CT
# appears inside the container as /mnt/host/M/data/CT.
#
# The folder list holds one scan folder per line, written as normal Windows paths:
# absolute (M:\data\CT\PATIENT001\CT) or relative to the list file (PATIENT001\CT).
# Blank lines and lines starting with # are ignored. Every scan folder must be inside
# $InputDir. The script translates the list to container paths before the run.

# ============================== Settings ==============================

# Folder that contains the CT scan folders. Mounted read-only.
$InputDir = "M:\data\mosamatic\test\CT\abdomen"

# Text file with one scan folder per line (UTF-8). It can be anywhere.
$FolderList = "M:\data\mosamatic\test\CT\abdomen\scan_folders.txt"

# Folder for the results (selected/, axial/, sagittal/, records/ and the report CSV).
# Created if it does not exist. Must not be inside a scan folder.
$OutputDir = "M:\data\mosamatic\test\CT\abdomen_l3"

# Optional folder for temporary DICOMs and segmentation masks. Leave "" to use the
# container's own temporary folder.
$TempDir = ""

# $true: only check the folders, run no inference and write no outputs.
$DryRun = $false

# $true: process scans again even if they already have completed outputs.
$Overwrite = $false

# $true: also detect the contrast phase of each scan (native, arterial or portal venous).
# This runs even when slice selection fails, and adds a TotalSegmentator run per scan.
$DetectContrastPhase = $true

# docker-compose-dev.yml uses the locally built image; docker-compose.yml uses the
# image from Docker Hub.
$ComposeFile = "docker-compose-dev.yml"

# $true: rebuild the image before running (only with docker-compose-dev.yml).
$Rebuild = $false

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
$listFull = Get-FullHostPath $FolderList $scriptDir
$outputFull = Get-FullHostPath $OutputDir $scriptDir
if (-not (Test-Path -LiteralPath $inputFull -PathType Container)) { Stop-WithError "Input folder not found: $inputFull" }
if (-not (Test-Path -LiteralPath $listFull -PathType Leaf)) { Stop-WithError "Folder list not found: $listFull" }
if (Test-InsideFolder $outputFull $inputFull) { Stop-WithError "The output folder must not be inside the input folder (it is mounted read-only): $outputFull" }
if ($TempDir) {
    $tempFull = Get-FullHostPath $TempDir $scriptDir
    if (-not (Test-Path -LiteralPath $tempFull -PathType Container)) { Stop-WithError "Temporary folder not found: $tempFull" }
}
if ($Rebuild -and $ComposeFile -ne "docker-compose-dev.yml") { Stop-WithError "Rebuild only works with docker-compose-dev.yml" }
if (-not (Test-Path -LiteralPath (Join-Path $scriptDir $ComposeFile))) { Stop-WithError "Compose file not found: $ComposeFile" }

# --- Translate the folder list to container paths ---
$listDir = Split-Path -Parent $listFull
$translated = New-Object System.Collections.Generic.List[string]
$scanCount = 0
$lineNumber = 0
foreach ($raw in [System.IO.File]::ReadAllLines($listFull, [System.Text.Encoding]::UTF8)) {
    $lineNumber++
    $text = $raw.Trim()
    if (-not $text -or $text.StartsWith("#")) { $translated.Add($raw); continue }
    if ($text.Length -ge 2 -and $text[0] -eq $text[-1] -and ($text[0] -eq '"' -or $text[0] -eq "'")) {
        $text = $text.Substring(1, $text.Length - 2)
    }
    if ($OnWindows -and $text.StartsWith("/")) {
        # Already a container path (for example /scan_input/...): pass it through unchanged.
        Write-Host "WARNING: line $lineNumber is a container path and is used unchanged: $text" -ForegroundColor Yellow
        $translated.Add($text); $scanCount++; continue
    }
    $folder = Get-FullHostPath $text $listDir
    if (-not (Test-InsideFolder $folder $inputFull)) {
        Stop-WithError "Line $lineNumber of the folder list is not inside the input folder ${inputFull}: $folder"
    }
    if (-not (Test-Path -LiteralPath $folder -PathType Container)) {
        Write-Host "WARNING: line $lineNumber, folder not found (it will be reported as failed): $folder" -ForegroundColor Yellow
    }
    $translated.Add((ConvertTo-ContainerPath $folder)); $scanCount++
}
if ($scanCount -eq 0) { Stop-WithError "The folder list contains no scan folders: $listFull" }

$containerListFile = Join-Path ([System.IO.Path]::GetTempPath()) ("mosamatic3_folder_list_" + [guid]::NewGuid().ToString("N") + ".txt")
$utf8NoBom = New-Object System.Text.UTF8Encoding $false
[System.IO.File]::WriteAllText($containerListFile, (($translated -join "`n") + "`n"), $utf8NoBom)

# --- Build the Docker command ---
$inputContainer = ConvertTo-ContainerPath $inputFull
$outputContainer = ConvertTo-ContainerPath $outputFull
$dockerArgs = @("compose", "-f", $ComposeFile, "run", "--rm", "--no-deps")
if ($Rebuild) { $dockerArgs += "--build" }
$dockerArgs += @(
    "-v", "${inputFull}:${inputContainer}:ro",
    "-v", "${outputFull}:${outputContainer}",
    "-v", "${containerListFile}:/mnt/folder_list.txt:ro"
)
$commandArgs = @("python", "manage.py", "batch_slice_select", "/mnt/folder_list.txt", "--output-dir", $outputContainer)
if ($TempDir) {
    $tempContainer = ConvertTo-ContainerPath $tempFull
    $dockerArgs += @("-v", "${tempFull}:${tempContainer}")
    $commandArgs += @("--temp-dir", $tempContainer)
}
if ($DryRun) { $commandArgs += "--dry-run" }
if ($Overwrite) { $commandArgs += "--overwrite" }
if (-not $DetectContrastPhase) { $commandArgs += "--skip-contrast-phase" }
$dockerArgs += "cli"
$dockerArgs += $commandArgs

Write-Host "Input folder : $inputFull -> $inputContainer"
Write-Host "Output folder: $outputFull -> $outputContainer"
Write-Host "Folder list  : $listFull ($scanCount scan folders)"
Write-Host ""
Write-Host ("docker " + (($dockerArgs | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join " "))
Write-Host ""

if ($ShowCommandOnly) {
    Write-Host "Container folder list ($containerListFile):"
    Get-Content -LiteralPath $containerListFile | ForEach-Object { Write-Host "  $_" }
    Remove-Item -LiteralPath $containerListFile -Force
    exit 0
}

# Docker needs the output folder to exist before it can mount it, also for a dry run.
New-Item -ItemType Directory -Force -Path $outputFull | Out-Null

Push-Location $scriptDir
try {
    & docker @dockerArgs
    $exitCode = $LASTEXITCODE
}
finally {
    Pop-Location
    Remove-Item -LiteralPath $containerListFile -Force -ErrorAction SilentlyContinue
}
exit $exitCode
