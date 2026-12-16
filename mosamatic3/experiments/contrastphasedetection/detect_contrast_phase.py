"""
Detect the contrast phase of a single CT scan using TotalSegmentator's
totalseg_get_phase functionality.

Usage:
    python detect_contrast_phase.py <ct.nii.gz | dicom_series_dir> [-o result.json]

The input can be a NIfTI file or a directory containing one DICOM series.
A DICOM directory is converted to a temporary NIfTI file first.

Required packages:
    pip install TotalSegmentator xgboost
(TotalSegmentator pulls in torch, nibabel and dicom2nifti; xgboost is needed
for the phase classifier and is not installed by TotalSegmentator itself.)
"""
import argparse
import json
import tempfile
import time
from pathlib import Path

import nibabel as nib
from totalsegmentator.bin.totalseg_get_phase import get_ct_contrast_phase


def load_ct(input_path: Path, tmp_dir: Path) -> nib.Nifti1Image:
    if input_path.is_dir():
        import dicom2nifti
        nifti_file = tmp_dir / 'ct.nii.gz'
        print(f'Converting DICOM series in {input_path} to NIfTI...')
        dicom2nifti.dicom_series_to_nifti(str(input_path), str(nifti_file), reorient_nifti=True)
        return nib.load(str(nifti_file))
    return nib.load(str(input_path))


def main():
    parser = argparse.ArgumentParser(description='Detect CT contrast phase with TotalSegmentator')
    parser.add_argument('input', type=Path, help='NIfTI file or directory with a single DICOM series')
    parser.add_argument('-o', '--output', type=Path, default=None, help='Optional JSON output file')
    parser.add_argument('--device', choices=['auto', 'gpu', 'cpu'], default='auto',
                        help='Device for TotalSegmentator (default: gpu if CUDA is available, else cpu)')
    args = parser.parse_args()

    device = args.device
    if device == 'auto':
        import torch
        device = 'gpu' if torch.cuda.is_available() else 'cpu'
    print(f'Using device: {device}')

    with tempfile.TemporaryDirectory() as tmp:
        ct_img = load_ct(args.input, Path(tmp))
        start = time.time()
        output = get_ct_contrast_phase(ct_img, device=device)
        if isinstance(output, dict):
            # TotalSegmentator before 2.14 returns the result directly.
            result = output
        else:
            # TotalSegmentator 2.14 and later yield progress updates; the last one holds
            # the result. Consume them here, while the temporary NIfTI file still exists.
            result = None
            for update in output:
                print(f'  {update.get("status", "")}')
                if update.get('progress') == 100:
                    result = update.get('result')
            if result is None:
                raise SystemExit('The phase classifier returned no result')
        elapsed = time.time() - start

    # Values may be numpy types, so convert them to plain Python for printing/JSON
    result = json.loads(json.dumps(result, default=lambda x: x.item() if hasattr(x, 'item') else str(x)))
    print(json.dumps(result, indent=2))
    print(f'Done in {elapsed:.1f} s')

    if args.output:
        args.output.write_text(json.dumps(result, indent=2))
        print(f'Saved result to {args.output}')


if __name__ == '__main__':
    main()
