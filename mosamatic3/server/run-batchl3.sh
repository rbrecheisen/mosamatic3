#!/usr/bin/env bash
# Runs the batch_l3 Django command in a one-off Docker container.
# For macOS and Linux; on Windows use run-batchl3.ps1.
#
# batch_l3 copies the .dcm files into Mosamatic3 datasets, queues the
# default_body_composition pipeline per batch, waits for it and exports each batch's
# scores CSV. The pipeline runs in the pipeline-worker container, so start the stack
# first (run-dockerall.sh or run-dockerallfromdockerhub.sh) with the same compose file.
#
# Edit the settings below, then run from any folder:
#   ./run-batchl3.sh
#
# The script mounts the folders you choose into the container for this run only, so
# docker-compose-dev.yml does not need editing. A host folder such as /Volumes/data/L3
# appears inside the container as /mnt/host/Volumes/data/L3.
#
# To resume an interrupted run, run the script again with the same settings.

# ============================== Settings ==============================

# Folder with the L3 .dcm files (subfolders are searched too). Mounted read-only.
INPUT_DIR="/Volumes/data/mosamatic/extracted_from_L"

# Folder for the batch score CSVs and the batch manifest. Created if it does not exist.
EXPORT_DIR="/Volumes/data/mosamatic/extracted_from_L_results"

# Existing Mosamatic3 user that will own the batch datasets and pipeline runs.
USERNAME="admin"

# Number of images per batch. Keep it the same when resuming a run.
BATCH_SIZE=100

# How often, in seconds, to check whether a batch's pipeline run has finished.
POLL_SECONDS=10

# true: retry batches whose pipeline run failed or was canceled.
RETRY_FAILED=false

# docker-compose-dev.yml uses the locally built image; docker-compose.yml uses the
# image from Docker Hub. Use the compose file the running stack was started with.
COMPOSE_FILE="docker-compose-dev.yml"

# true: print the Docker command without running it.
SHOW_COMMAND_ONLY=false

# ======================================================================

set -euo pipefail
CONTAINER_HOST_ROOT="/mnt/host"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

die() { echo "ERROR: $*" >&2; exit 1; }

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
EXPORT_FULL="$(full_path "$EXPORT_DIR" "$SCRIPT_DIR")"
[[ -d "$INPUT_FULL" ]] || die "Input folder not found: $INPUT_FULL"
inside "$EXPORT_FULL" "$INPUT_FULL" && die "The export folder must not be inside the input folder (it is mounted read-only): $EXPORT_FULL"
[[ -n "$USERNAME" ]] || die "Set USERNAME to an existing Mosamatic3 user"
[[ "$BATCH_SIZE" =~ ^[1-9][0-9]*$ && "$POLL_SECONDS" =~ ^[1-9][0-9]*$ ]] || die "BATCH_SIZE and POLL_SECONDS must be positive whole numbers"
[[ -f "$SCRIPT_DIR/$COMPOSE_FILE" ]] || die "Compose file not found: $COMPOSE_FILE"
DCM_COUNT="$(find "$INPUT_FULL" -type f -name '*.dcm' 2>/dev/null | wc -l | tr -d ' ')"
[[ "$DCM_COUNT" -gt 0 ]] || die "No .dcm files found in $INPUT_FULL"

# --- Build the Docker command ---
INPUT_CONTAINER="$(to_container "$INPUT_FULL")"
EXPORT_CONTAINER="$(to_container "$EXPORT_FULL")"
DOCKER_ARGS=(
    compose -f "$COMPOSE_FILE" run --rm --no-deps
    -v "$INPUT_FULL:$INPUT_CONTAINER:ro"
    -v "$EXPORT_FULL:$EXPORT_CONTAINER"
    cli
    python manage.py batch_l3 "$INPUT_CONTAINER"
    --username "$USERNAME"
    --batch-size "$BATCH_SIZE"
    --export-dir "$EXPORT_CONTAINER"
    --poll-seconds "$POLL_SECONDS"
)
[[ "$RETRY_FAILED" == true ]] && DOCKER_ARGS+=(--retry-failed)

echo "Input folder : $INPUT_FULL -> $INPUT_CONTAINER ($DCM_COUNT .dcm files)"
echo "Export folder: $EXPORT_FULL -> $EXPORT_CONTAINER"
echo
printf 'docker'; printf ' %q' "${DOCKER_ARGS[@]}"; echo
echo

[[ "$SHOW_COMMAND_ONLY" == true ]] && exit 0

cd "$SCRIPT_DIR"
# The pipeline runs in the stack's worker containers, so they must be running.
RUNNING="$(docker compose -f "$COMPOSE_FILE" ps --services --status running)" || die "Cannot reach Docker. Is Docker running?"
for service in redis pipeline-worker task-worker; do
    grep -qx "$service" <<< "$RUNNING" || die "Service '$service' is not running. Start the stack first (run-dockerall.sh for docker-compose-dev.yml)."
done
mkdir -p "$EXPORT_FULL"
docker "${DOCKER_ARGS[@]}"
