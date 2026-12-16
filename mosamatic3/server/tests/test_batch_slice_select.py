import json
import tempfile
import unittest
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian

from django.core.management.base import CommandError
from core.management.commands.batch_slice_select import Command, discover
from core.processing import contrastphase
from core.processing.sliceselect import engine

PHASE = {'phase': 'portal_venous', 'probability': 1.0, 'pi_time': 75.2,
         'pi_time_min': 70.1, 'pi_time_max': 80.3, 'stddev': 3.4}


def image_bytes():
    out = BytesIO()
    Image.new('L', (2, 2)).save(out, 'PNG')
    return out.getvalue()


def dicom(path, uid, sop, z):
    meta = FileMetaDataset()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    meta.MediaStorageSOPClassUID = CTImageStorage
    meta.MediaStorageSOPInstanceUID = sop
    d = FileDataset(str(path), {}, file_meta=meta, preamble=b'\0'*128)
    d.SOPClassUID, d.SOPInstanceUID, d.SeriesInstanceUID = CTImageStorage, sop, uid
    d.Modality, d.ImagePositionPatient = 'CT', [0, 0, z]
    d.Rows = d.Columns = 2
    d.save_as(path, enforce_file_format=True)


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.scan = self.root / 'patient' / 'scan'
        self.scan.mkdir(parents=True)
        for i in range(3):
            dicom(self.scan / f'{i}.dcm', '1.2.3', f'1.2.3.{i+1}', i)
        self.folder_list = self.root / 'folders.txt'
        self.folder_list.write_text(f'# comment\n"{self.scan}"\n{self.scan}\n', encoding='utf-8')
        self.output = self.root / 'output'
        self.cmd = Command(stdout=StringIO(), stderr=StringIO(), no_color=True)
        self.opts = dict(folder_list=str(self.folder_list), output_dir=str(self.output),
                         temp_dir=None, dry_run=False, overwrite=False)
        patcher = patch.object(contrastphase, 'detect_contrast_phase', return_value=dict(PHASE))
        self.phase = patcher.start()
        self.addCleanup(patcher.stop)

    def process(self, scan, options, temp):
        self.assertEqual(len(scan.files), 3)
        return ([engine.SliceSelectArtifact('one.dcm', scan.files[1].read_bytes()),
                 engine.SliceSelectArtifact('a.png', image_bytes()),
                 engine.SliceSelectArtifact('s.png', image_bytes())],
                {'status':'completed', 'selected_slice': scan.files[1].name,
                 'selected_z_position_mm': 1., 'warnings': []})

    def test_resume_missing_png_and_changed_source(self):
        with patch.object(engine, 'process_scan', side_effect=self.process) as process:
            self.cmd.handle(**self.opts)
            self.assertEqual(process.call_count, 1)
            record_file = next((self.output / 'records').glob('*.json'))
            record = json.loads(record_file.read_text())
            self.assertEqual(record['status'], 'completed')
            self.assertEqual((self.output / record['outputs']['dicom']).read_bytes(), (self.scan / '1.dcm').read_bytes())
            self.cmd.handle(**self.opts)
            self.assertEqual(process.call_count, 1)
            (self.output / record['outputs']['sagittal']).unlink()
            self.cmd.handle(**self.opts)
            self.assertEqual(process.call_count, 2)
            (self.scan / '1.dcm').touch()
            self.cmd.handle(**self.opts)
            self.assertEqual(process.call_count, 3)

    def test_multiple_series_is_failure_without_inference(self):
        dicom(self.scan / 'other', '1.2.4', '1.2.4.1', 3)
        with patch.object(engine, 'process_scan') as process:
            with self.assertRaises(CommandError):
                self.cmd.handle(**self.opts)
        process.assert_not_called()
        record = json.loads(next((self.output / 'records').glob('*.json')).read_text())
        self.assertIn('Ambiguous folder', record['error'])

    def test_error_then_resume(self):
        with patch.object(engine, 'process_scan', side_effect=RuntimeError('model error')):
            with self.assertRaises(CommandError): self.cmd.handle(**self.opts)
        record_file = next((self.output / 'records').glob('*.json'))
        self.assertEqual(json.loads(record_file.read_text())['status'], 'failed')
        with patch.object(engine, 'process_scan', side_effect=self.process):
            self.cmd.handle(**self.opts)
        self.assertEqual(json.loads(record_file.read_text())['status'], 'completed')

    def test_dry_run_and_duplicate_uid(self):
        with patch.object(engine, 'process_scan') as process:
            self.cmd.handle(**{**self.opts, 'dry_run':True})
        process.assert_not_called()
        self.assertFalse(self.output.exists())
        dicom(self.scan / 'duplicate', '1.2.3', '1.2.3.1', 12)
        with self.assertRaisesRegex(ValueError, 'Duplicate SOP'):
            discover(self.scan)

    def test_collision_resistance_for_equal_folder_names(self):
        second = self.root / 'patient2' / 'scan'
        second.mkdir(parents=True)
        for i in range(3): dicom(second / f'{i}.dcm', '1.3.2', f'1.3.2.{i+1}', i)
        self.folder_list.write_text(f'{self.scan}\n{second}\n')
        with patch.object(engine, 'process_scan', side_effect=self.process):
            self.cmd.handle(**self.opts)
        self.assertEqual(len(list((self.output / 'selected').glob('*.dcm'))), 2)

    def record(self):
        return json.loads(next((self.output / 'records').glob('*.json')).read_text())

    def report_row(self):
        import csv
        text = (self.output / 'batch_slice_select_report.csv').read_text(encoding='utf-8-sig')
        return next(csv.DictReader(text.splitlines()))

    def test_contrast_phase_stored_in_record_and_report(self):
        with patch.object(engine, 'process_scan', side_effect=self.process):
            self.cmd.handle(**self.opts)
        self.assertEqual(self.phase.call_count, 1)
        self.assertEqual(len(self.phase.call_args.args[0]), 3)
        record = self.record()
        self.assertEqual(record['contrast_phase_status'], 'completed')
        self.assertEqual(record['contrast_phase'], PHASE)
        row = self.report_row()
        self.assertEqual((row['status'], row['contrast_phase'], row['contrast_phase_probability'], row['pi_time_seconds']),
                         ('completed', 'portal_venous', '1.0', '75.2'))

    def test_contrast_phase_detected_when_slice_selection_fails(self):
        for failure in (RuntimeError('segmentation crashed'),
                        None):  # None: the engine reports that L3 is not in the scan
            with self.subTest(failure=failure):
                self.phase.reset_mock()
                outcome = ([], {'status': 'failed', 'errors': ['L3 not found in segmentation'], 'warnings': []})
                side_effect = failure if failure else (lambda *a: outcome)
                with patch.object(engine, 'process_scan', side_effect=side_effect):
                    with self.assertRaises(CommandError):
                        self.cmd.handle(**{**self.opts, 'overwrite': True})
                self.assertEqual(self.phase.call_count, 1)
                record = self.record()
                self.assertEqual(record['status'], 'failed')
                self.assertEqual(record['contrast_phase']['phase'], 'portal_venous')
                self.assertEqual(self.report_row()['contrast_phase'], 'portal_venous')

    def test_failed_phase_detection_is_retried_without_rerunning_slice_selection(self):
        self.phase.side_effect = RuntimeError('phase model error')
        with patch.object(engine, 'process_scan', side_effect=self.process) as process:
            with self.assertRaisesRegex(CommandError, '(?i)contrast phase detection failed for 1 scan'):
                self.cmd.handle(**self.opts)
            record = self.record()
            self.assertEqual((record['status'], record['contrast_phase_status']), ('completed', 'failed'))
            self.assertIn('phase model error', record['contrast_phase_error'])
            self.phase.side_effect = None
            self.cmd.handle(**self.opts)
            self.assertEqual(process.call_count, 1)
        self.assertEqual(self.phase.call_count, 2)
        self.assertEqual(self.record()['contrast_phase_status'], 'completed')

    def test_detected_phase_is_reused_unless_overwrite_or_source_changed(self):
        with patch.object(engine, 'process_scan', side_effect=self.process):
            self.cmd.handle(**self.opts)
            self.cmd.handle(**self.opts)
            self.assertEqual(self.phase.call_count, 1)
            (self.output / self.record()['outputs']['axial']).unlink()  # slice selection reruns, phase does not
            self.cmd.handle(**self.opts)
            self.assertEqual(self.phase.call_count, 1)
            self.cmd.handle(**{**self.opts, 'overwrite': True})
            self.assertEqual(self.phase.call_count, 2)
            (self.scan / '1.dcm').touch()
            self.cmd.handle(**self.opts)
            self.assertEqual(self.phase.call_count, 3)

    def test_phase_reused_when_slice_selection_keeps_failing(self):
        with patch.object(engine, 'process_scan', side_effect=RuntimeError('no L3')):
            for _ in range(2):
                with self.assertRaises(CommandError):
                    self.cmd.handle(**self.opts)
        self.assertEqual(self.phase.call_count, 1)
        self.assertEqual(self.record()['contrast_phase']['phase'], 'portal_venous')

    def test_skip_contrast_phase_and_unreadable_folder(self):
        with patch.object(engine, 'process_scan', side_effect=self.process):
            self.cmd.handle(**{**self.opts, 'skip_contrast_phase': True})
        self.phase.assert_not_called()
        self.assertNotIn('contrast_phase', self.record())
        dicom(self.scan / 'other', '1.2.4', '1.2.4.1', 3)
        with self.assertRaises(CommandError):
            self.cmd.handle(**self.opts)
        self.phase.assert_not_called()  # no single CT series, so nothing to detect a phase on


if __name__ == '__main__':
    unittest.main()
