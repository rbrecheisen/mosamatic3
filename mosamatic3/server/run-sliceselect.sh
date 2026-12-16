#!/usr/bin/env bash
# Runs the batch_slice_select Django command in a one-off Docker container.
# For macOS and Linux; on Windows use run-sliceselect.ps1.
#
# Edit the settings below, then run from any folder:
#   ./run-sliceselect.sh
#
# The script mounts the folders you choose into the container for this run only, so
# docker-compose-dev.yml does not need editing. A host folder such as /Volumes/data/CT
# appears inside the container as /mnt/host/Volumes/data/CT.
#
# The folder list holds one scan folder per line, written as normal host paths:
# absolute (/Volumes/data/CT/PATIENT001/CT) or relative to the list file (PATIENT001/CT).
# Blank lines and lines starting with # are ignored. Every scan folder must be inside
# INPUT_DIR. The script translates the list to container paths before the run.

# ============================== Settings ==============================

# Folder that contains the CT scan folders. Mounted read-only.
INPUT_DIR="/Volumes/data/mosamatic/test/CT/abdomen"

# Text file with one scan folder per line (UTF-8). It can be anywhere.
FOLDER_LIST="/Volumes/data/mosamatic/test/CT/abdomen/scan_folders.txt"

# Folder for the results (selected/, axial/, sagittal/, records/ and the report CSV).
# Created if it does not exist. Must not be inside a scan folder.
OUTPUT_DIR="/Volumes/data/mosamatic/test/CT/abdomen_l3"

# Optional folder for temporary DICOMs and segmentation masks. Leave "" to use the
# container's own temporary folder.
TEMP_DIR=""

# true: only check the folders, run no inference and write no outputs.
DRY_RUN=false

# true: process scans again even if they already have completed outputs.
OVERWRITE=false

# true: also detect the contrast phase of each scan (native, arterial or portal venous).
# This runs even when slice selection fails, and adds a TotalSegmentator run per scan.
DETECT_CONTRAST_PHASE=true

# docker-compose-dev.yml uses the locally built image; docker-compose.yml uses the
# image from Docker Hub.
COMPOSE_FILE="docker-compose-dev.yml"

# true: rebuild the image before running (only with docker-compose-dev.yml).
REBUILD=false

# true: print the Docker command without running it.
SHOW_COMMAND_ONLY=false

# ======================================================================

set -euo pipefail
CONTAINER_HOST_ROOT="/mnt/host"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

die() { echo "ERROR: $*" >&2; exit 1; }
warn() { echo "WARNING: $*" >&2; }

# Absolute path of $1, relative paths taken from folder $2. Existing folders are resolved
# with pwd -P; for other paths the parent folder is resolved.
full_path() {
    local path="$1" base="$2"
    [[ "$path" == /* ]] || path="$base/$path"
    if [[ -d "$path" ]]; then
        (cd "$path" && pwd -P)
    else
        local parent name
        parent="$(dirname "$path")"; name="$(basename "$path")"
        if [[ -d "$parent" ]]; then
            parent="$(cd "$parent" && pwd -P)"
            [[ "$parent" == "/" ]] && echo "/$name" || echo "$parent/$name"
        else
            echo "$path"
        fi
    fi
}

to_container() { echo "$CONTAINER_HOST_ROOT$1"; }

inside() { [[ "$1" == "$2" || "$1" == "${2%/}/"* ]]; }

# --- Check the settings ---
INPUT_FULL="$(full_path "$INPUT_DIR" "$SCRIPT_DIR")"
LIST_FULL="$(full_path "$FOLDER_LIST" "$SCRIPT_DIR")"
OUTPUT_FULL="$(full_path "$OUTPUT_DIR" "$SCRIPT_DIR")"
[[ -d "$INPUT_FULL" ]] || die "Input folder not found: $INPUT_FULL"
[[ -f "$LIST_FULL" ]] || die "Folder list not found: $LIST_FULL"
inside "$OUTPUT_FULL" "$INPUT_FULL" && die "The output folder must not be inside the input folder (it is mounted read-only): $OUTPUT_FULL"
TEMP_FULL=""
if [[ -n "$TEMP_DIR" ]]; then
    TEMP_FULL="$(full_path "$TEMP_DIR" "$SCRIPT_DIR")"
    [[ -d "$TEMP_FULL" ]] || die "Temporary folder not found: $TEMP_FULL"
fi
if [[ "$REBUILD" == true && "$COMPOSE_FILE" != "docker-compose-dev.yml" ]]; then die "REBUILD only works with docker-compose-dev.yml"; fi
[[ -f "$SCRIPT_DIR/$COMPOSE_FILE" ]] || die "Compose file not found: $COMPOSE_FILE"

# --- Translate the folder list to container paths ---
LIST_DIR="$(dirname "$LIST_FULL")"
CONTAINER_LIST="$(mktemp "${TMPDIR:-/tmp}/mosamatic3_folder_list.XXXXXX")"
trap 'rm -f "$CONTAINER_LIST"' EXIT
scan_count=0
line_number=0
while IFS= read -r raw || [[ -n "$raw" ]]; do
    line_number=$((line_number + 1))
    raw="${raw%$'\r'}"
    [[ $line_number -eq 1 ]] && raw="${raw#$'\xEF\xBB\xBF'}"
    text="$(printf '%s' "$raw" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
    if [[ -z "$text" || "$text" == \#* ]]; then printf '%s\n' "$raw" >> "$CONTAINER_LIST"; continue; fi
    if [[ ${#text} -ge 2 && ( ( "$text" == \"*\" ) || ( "$text" == \'*\' ) ) ]]; then
        text="${text:1:${#text}-2}"
    fi
    folder="$(full_path "$text" "$LIST_DIR")"
    inside "$folder" "$INPUT_FULL" || die "Line $line_number of the folder list is not inside the input folder $INPUT_FULL: $folder"
    [[ -d "$folder" ]] || warn "line $line_number, folder not found (it will be reported as failed): $folder"
    to_container "$folder" >> "$CONTAINER_LIST"
    scan_count=$((scan_count + 1))
done < "$LIST_FULL"
[[ $scan_count -gt 0 ]] || die "The folder list contains no scan folders: $LIST_FULL"

# --- Build the Docker command ---
INPUT_CONTAINER="$(to_container "$INPUT_FULL")"
OUTPUT_CONTAINER="$(to_container "$OUTPUT_FULL")"
DOCKER_ARGS=(compose -f "$COMPOSE_FILE" run --rm --no-deps)
[[ "$REBUILD" == true ]] && DOCKER_ARGS+=(--build)
DOCKER_ARGS+=(
    -v "$INPUT_FULL:$INPUT_CONTAINER:ro"
    -v "$OUTPUT_FULL:$OUTPUT_CONTAINER"
    -v "$CONTAINER_LIST:/mnt/folder_list.txt:ro"
)
COMMAND_ARGS=(python manage.py batch_slice_select /mnt/folder_list.txt --output-dir "$OUTPUT_CONTAINER")
if [[ -n "$TEMP_FULL" ]]; then
    TEMP_CONTAINER="$(to_container "$TEMP_FULL")"
    DOCKER_ARGS+=(-v "$TEMP_FULL:$TEMP_CONTAINER")
    COMMAND_ARGS+=(--temp-dir "$TEMP_CONTAINER")
fi
[[ "$DRY_RUN" == true ]] && COMMAND_ARGS+=(--dry-run)
[[ "$OVERWRITE" == true ]] && COMMAND_ARGS+=(--overwrite)
[[ "$DETECT_CONTRAST_PHASE" == true ]] || COMMAND_ARGS+=(--skip-contrast-phase)
DOCKER_ARGS+=(cli "${COMMAND_ARGS[@]}")

echo "Input folder : $INPUT_FULL -> $INPUT_CONTAINER"
echo "Output folder: $OUTPUT_FULL -> $OUTPUT_CONTAINER"
echo "Folder list  : $LIST_FULL ($scan_count scan folders)"
echo
printf 'docker'; printf ' %q' "${DOCKER_ARGS[@]}"; echo
echo

if [[ "$SHOW_COMMAND_ONLY" == true ]]; then
    echo "Container folder list ($CONTAINER_LIST):"
    sed 's/^/  /' "$CONTAINER_LIST"
    exit 0
fi

# Docker needs the output folder to exist before it can mount it, also for a dry run.
mkdir -p "$OUTPUT_FULL"
chmod a+r "$CONTAINER_LIST"
cd "$SCRIPT_DIR"
docker "${DOCKER_ARGS[@]}"
