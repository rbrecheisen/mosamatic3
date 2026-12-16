"""Contrast phase detection for one CT series. No Django, Celery or dataset dependencies.

Uses TotalSegmentator's phase classifier (totalseg_get_phase). It runs its own fast
TotalSegmentator model, plus the head-and-neck model when the scan contains the brain,
and predicts the time since contrast injection from the median intensity of organs and
vessels. The classifier needs the xgboost package.
"""
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

RESULT_KEYS = ('phase', 'probability', 'pi_time', 'pi_time_min', 'pi_time_max', 'stddev')


def _plain(value):
    """Convert numpy scalars to plain Python values, so the result can be stored as JSON."""
    return value.item() if hasattr(value, 'item') else value


def detect_contrast_phase(files: list[Path], temp_root: Path, device: str = 'gpu') -> dict[str, Any]:
    """Predict the contrast phase of the CT series made of these DICOM files.

    Returns phase (native, arterial_early, arterial_late or portal_venous), probability,
    pi_time (estimated seconds since injection), pi_time_min, pi_time_max and stddev.
    On a machine without a GPU, TotalSegmentator falls back to the CPU.
    """
    if not files:
        raise ValueError('Cannot detect the contrast phase of a scan without DICOM files')
    import nibabel as nib
    import numpy as np
    from totalsegmentator.bin.totalseg_get_phase import get_ct_contrast_phase
    from totalsegmentator.dicom_io import dcm_to_nifti

    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='phase_', dir=temp_root) as work_dir:
        work_root = Path(work_dir)
        dicom_dir = work_root / 'dicom'
        dicom_dir.mkdir()
        # Only this series' files, with numbered names in case source basenames collide.
        for index, source in enumerate(files):
            target = dicom_dir / f'{index:08d}.dcm'
            try:
                os.link(source, target)
            except OSError:
                shutil.copy2(source, target)
        nifti_file = work_root / 'ct.nii.gz'
        dcm_to_nifti(dicom_dir, nifti_file, tmp_dir=work_root, verbose=False)
        if not nifti_file.is_file():
            raise ValueError('DICOM to NIfTI conversion produced no image')
        loaded = nib.load(str(nifti_file))
        # Read the voxels now: the file is deleted with the temporary folder.
        ct_img = nib.Nifti1Image(np.asanyarray(loaded.dataobj), loaded.affine, loaded.header)
        output = get_ct_contrast_phase(ct_img, quiet=True, device=device)
        if isinstance(output, dict):
            # Older TotalSegmentator versions return the result directly.
            result = output
        else:
            # Newer versions yield progress updates; the last one holds the result.
            result = None
            for update in output:
                if update.get('progress') == 100:
                    result = update.get('result')
        if not result or 'phase' not in result:
            raise ValueError('The phase classifier returned no result')
    return {key: _plain(result.get(key)) for key in RESULT_KEYS}


# --- Shared by the batch_slice_select command and the web slice-selection task ---------
#
# Both store the outcome in a per-scan dict (a JSON record or a manifest entry) under the
# keys contrast_phase_status ('completed' or 'failed'), contrast_phase (the result above)
# and contrast_phase_error, and report it in the columns of REPORT_COLUMNS.

REPORT_COLUMNS = ['contrast_phase_status', 'contrast_phase', 'contrast_phase_probability',
                  'pi_time_seconds', 'contrast_phase_error']


def phase_completed(entry: dict | None) -> bool:
    """True if this per-scan dict holds a successfully detected contrast phase."""
    return bool(entry) and entry.get('contrast_phase_status') == 'completed' \
        and bool((entry.get('contrast_phase') or {}).get('phase'))


def detect_phase_fields(files: list[Path], temp_root: Path, previous: dict | None = None) -> tuple[dict[str, Any], bool]:
    """Detect the contrast phase and return (fields for the per-scan dict, reused).

    If previous (an earlier per-scan dict for the same, unchanged source files) holds a
    completed phase, it is reused and nothing is computed. Never raises: a failure is
    returned as contrast_phase_status 'failed', so the caller's slice-selection outcome
    is never affected by the phase detection.
    """
    if phase_completed(previous):
        return {'contrast_phase_status': 'completed', 'contrast_phase': previous['contrast_phase'],
                'contrast_phase_error': ''}, True
    try:
        phase = detect_contrast_phase(files, temp_root)
        return {'contrast_phase_status': 'completed', 'contrast_phase': phase, 'contrast_phase_error': ''}, False
    except Exception as exc:
        return {'contrast_phase_status': 'failed', 'contrast_phase': {},
                'contrast_phase_error': f'{type(exc).__name__}: {exc}'}, False


def describe(entry: dict) -> str:
    """One-line summary of a per-scan dict's contrast phase, for logs and progress messages."""
    if phase_completed(entry):
        phase = entry['contrast_phase']
        return f'{phase["phase"]} (probability {phase["probability"]}, {phase["pi_time"]} s after injection)'
    return f'failed: {entry.get("contrast_phase_error", "")}'


def report_values(entry: dict) -> dict[str, Any]:
    """The REPORT_COLUMNS values of a per-scan dict; empty when no phase was detected."""
    phase = entry.get('contrast_phase') or {}
    return {
        'contrast_phase_status': entry.get('contrast_phase_status', ''),
        'contrast_phase': phase.get('phase', ''),
        'contrast_phase_probability': phase.get('probability', ''),
        'pi_time_seconds': phase.get('pi_time', ''),
        'contrast_phase_error': entry.get('contrast_phase_error', ''),
    }
