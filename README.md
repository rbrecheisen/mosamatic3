# Mosamatic3

## Django management commands

The Django server lives in `mosamatic3/server`. Its custom management commands are in
`mosamatic3/server/core/management/commands/`.

### Running commands

Locally, from `mosamatic3/server` with the virtual environment activated:

```bash
python manage.py <command> [arguments]
```

In Docker, run them inside the `web` container. For production, use `docker-compose.yml`
instead of `docker-compose-dev.yml`:

```bash
docker compose -f docker-compose-dev.yml exec web python manage.py <command> [arguments]
```

Paths passed to the batch commands must be visible inside the container. In
`docker-compose-dev.yml` the `web` service mounts these input and output folders:

| Container path | Purpose |
|---|---|
| `/batch_l3` | Read-only input for `batch_l3` |
| `/scan_input` | Read-only input for `batch_slice_select` |
| `/scan_output` | Output for `batch_slice_select` |

The batch commands also have run scripts in `mosamatic3/server/`, which avoid these fixed
mounts: `run-batchl3.ps1` / `.sh` and `run-sliceselect.ps1` / `.sh`. Set the folders and
options in the settings block at the top of a script, then run it. Each script starts a
one-off container of the `cli` service (`docker compose run --rm cli`) that mounts your
folders for that run only. The `cli` service has the same image, `.env` and data volumes as
`web`, but none of its fixed host mounts, and its profile keeps `docker compose up` from
starting it.
A host folder appears inside it under `/mnt/host`, so `M:\data\CT` becomes `/mnt/host/M/data/CT`
and `/Volumes/data/CT` becomes `/mnt/host/Volumes/data/CT`. Set `$ShowCommandOnly` /
`SHOW_COMMAND_ONLY` to print the Docker command without running it.

### Commands run automatically

These commands run on startup, so you rarely need to run them by hand:

- `docker/entrypoint-web.sh` and `run-server.ps1` / `run-server.sh` run `makemigrations`,
  `migrate`, `collectstatic`, `ensure_admin` and `ensure_systemdatasets`.
- `run_dicom_scp` is the startup command of its own service in both compose files.

### `ensure_admin`

Creates the admin user named in `ADMIN_USERNAME` if it does not exist yet, and makes sure
that user is an active staff superuser. Takes no arguments.

- **Password:** read from `ADMIN_PASSWORD_FILE` if that file exists, otherwise from
  `ADMIN_PASSWORD` (default `admin`).
- The password is only set when the user is first created. Running the command again never
  resets it.

```bash
python manage.py ensure_admin
```

### `ensure_systemdatasets`

Creates or updates the built-in system datasets for every user, such as the AI model files
dataset. Run it if a pipeline fails because its model files are missing. Takes no arguments.

```bash
python manage.py ensure_systemdatasets
```

### `run_dicom_scp`

Starts a long-running DICOM Storage SCP that receives CT images from a PACS via C-STORE.
Takes no arguments.

- **Settings:** `DICOM_SCP_AE_TITLE`, `DICOM_SCP_HOST` and `DICOM_SCP_PORT`.
- After each received image, the import is finalized by a Celery task on the `tasks` queue,
  delayed by `DICOM_IMPORT_STABLE_SECONDS`.

```bash
python manage.py run_dicom_scp
```

### `batch_l3`

Runs the `default_body_composition` pipeline on a folder of L3 `.dcm` files, in batches.

- Each batch becomes a dataset named `BATCH_L3_<hash>_<n>`.
- The command waits for each pipeline run to finish, then exports that batch's
  `bc_scores.csv` to the export folder.
- If it stops, run it again with the same arguments and it continues where it left off.

| Argument | Default | Meaning |
|---|---|---|
| `source` (positional) | — | Folder of `.dcm` files, as seen from inside the container |
| `--username` | required | An existing Mosamatic3 user who will own the datasets and runs |
| `--batch-size` | `100` | Images per batch. Cannot be changed for an export folder that already has a run. |
| `--export-dir` | `/data/batch_l3_results` | Where the score CSVs and the batch manifest are written |
| `--poll-seconds` | `10` | How often to check the status of a pipeline run |
| `--retry-failed` | off | Retry batches whose pipeline run failed or was canceled |

```bash
docker compose -f docker-compose-dev.yml exec web python manage.py batch_l3 /batch_l3 --username <user>
```

Or use `run-batchl3.ps1` / `run-batchl3.sh`. The pipeline runs in the worker containers, so
start the stack first; the script stops if `redis`, `pipeline-worker` or `task-worker` is not
running. The dataset names come from the input folder's path inside the container, so a run
started with the script (under `/mnt/host/...`) does not resume a run started with the
command above (under `/batch_l3`), and the other way round.

### `batch_slice_select`

Runs L3 slice selection on a list of CT folders. Each folder must contain exactly one CT
series. For full details, see `mosamatic3/server/README_batch_slice_select.md`.

- **Input:** a UTF-8 text file with one folder per line. Lines starting with `#` are
  ignored, and relative paths are resolved against the location of the list file.
- **Output per scan:** the selected slice as DICOM, axial and sagittal PNGs, and a JSON
  record.
- **Report:** progress and outcomes for the whole run go to `batch_slice_select_report.csv`.
- **Contrast phase:** for every folder with a readable CT series, the command also predicts
  the contrast phase (`native`, `arterial_early`, `arterial_late` or `portal_venous`) with
  TotalSegmentator's phase classifier. This runs even when slice selection fails, for
  example when L3 is not in the scan. The phase, its probability and the estimated seconds
  after injection go to the JSON record and to the report columns `contrast_phase`,
  `contrast_phase_probability` and `pi_time_seconds`. If detection fails, the error goes to
  `contrast_phase_error`.
- Scans that already finished are skipped unless their source files changed. A detected
  phase is also kept; a failed phase detection is retried on the next run without rerunning
  the slice selection.
- The web UI's slice-selection task detects the contrast phase in the same way and with the
  same code (`core/processing/contrastphase.py`), unless you untick **Detect contrast
  phase**. Its output dataset gets `contrast_phases.csv` with the same phase columns, and the
  phase is also stored per scan in `slice_select_manifest.json`. When the task is cancelled
  and resumed, scans whose slice was already selected only get their missing phase detected.
  This also applies to the slice-selection step of the PACS import pipeline.

| Argument | Meaning |
|---|---|
| `folder_list` (positional) | The text file listing the scan folders |
| `--output-dir` | Required. Folder where outputs are written. |
| `--temp-dir` | Optional folder for temporary files |
| `--dry-run` | Only check the folders; do not run inference or write outputs |
| `--overwrite` | Re-run scans that already finished, including the contrast phase |
| `--skip-contrast-phase` | Do not detect the contrast phase |

Check the folders first, then run:

```bash
docker compose -f docker-compose-dev.yml exec web python manage.py batch_slice_select /scan_input/scan_folders.txt --output-dir /scan_output --dry-run
docker compose -f docker-compose-dev.yml exec web python manage.py batch_slice_select /scan_input/scan_folders.txt --output-dir /scan_output
```

Or use `run-sliceselect.ps1` / `run-sliceselect.sh`, with `$DryRun` / `DRY_RUN` for the
check. With the scripts, the folder list holds normal host paths (absolute, or relative to
the list file), and every scan folder must be inside the input folder. The script writes a
copy of the list with container paths and passes that to the command. It does not need the
running stack. Set `$DetectContrastPhase` / `DETECT_CONTRAST_PHASE` to false to skip the
contrast phase. The `cli` service keeps TotalSegmentator's model weights in the
`totalseg_weights` volume, so they are downloaded only once.

The JSON records are named after each scan folder's path inside the container. So the script
does not recognize scans completed with the command above (under `/scan_input`) as done, and
processes them again.

### Built-in commands

The standard Django and Django REST Framework commands are also available, for example
`migrate`, `createsuperuser`, `changepassword`, `runserver`, `shell`, `test` and
`drf_create_token`.
