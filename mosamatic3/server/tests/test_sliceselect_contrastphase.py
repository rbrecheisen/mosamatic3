"""Contrast phase detection in the web slice-selection task, with the models mocked."""
import csv
from pathlib import Path
from uuid import uuid4

import pytest
from celery.exceptions import Ignore
from django.contrib.auth.models import User

from core.datasets.services import OutputDatasetFile, dataset_upload_root
from core.models import Dataset, DatasetFile, TaskRun
from core.processing import contrastphase
from core.processing.sliceselect import service
from test_batch_slice_select import PHASE, dicom


class FakeCeleryTask:
    def __init__(self, task_id):
        self.request = type('Request', (), {'id': task_id})()

    def update_state(self, *, state, meta):
        pass


@pytest.fixture
def setup(tmp_path, settings, monkeypatch):
    settings.UPLOAD_ROOT = tmp_path / 'uploads'
    user = User.objects.create_user(username='phase-test-user', password='test')
    dataset = Dataset.objects.create(owner=user, name='ct', kind='input', status='ready')
    root = dataset_upload_root(user.id, dataset.id)
    for patient, uid in (('patient1', '1.2.3'), ('patient2', '1.2.4')):
        for i in range(3):
            relative = f'ct/{patient}/{i}.dcm'
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            dicom(root / relative, uid, f'{uid}.{i + 1}', i)
            DatasetFile.objects.create(dataset=dataset, relative_path=relative, size_bytes=1)
    phase = []

    def fake_phase(files, temp_root, device='gpu'):
        phase.append(len(files))
        return dict(PHASE)

    monkeypatch.setattr(contrastphase, 'detect_contrast_phase', fake_phase)
    return user, dataset, phase


def run(user, dataset, celery_task=None, **extra):
    parameters = {'dataset_id': str(dataset.id), 'vertebral_level': 'L3', **extra}
    return service.run_slice_select_task(parameters, str(user.id), celery_task=celery_task)


def selected(scan, params, temp_root):
    if scan.series_instance_uid == '1.2.4':  # what the engine reports when L3 is not in the scan
        return [], {'series_instance_uid': scan.series_instance_uid, 'relative_path': scan.relative_path,
                    'status': 'failed', 'errors': ['no voxels found in vertebrae_L3.nii.gz'], 'warnings': []}
    return [OutputDatasetFile('L3_patient1.dcm', scan.files[1].read_bytes())], {
        'series_instance_uid': scan.series_instance_uid, 'relative_path': scan.relative_path,
        'status': 'completed', 'errors': [], 'warnings': []}


def output_of(dataset):
    output = Dataset.objects.get(kind='output', source_dataset=dataset)
    return output, service.load_manifest(output), dataset_upload_root(output.owner_id, output.id)


def phase_rows(root):
    text = (root / service.CONTRAST_PHASES_RELATIVE_PATH).read_text(encoding='utf-8-sig')
    return {row['series_instance_uid']: row for row in csv.DictReader(text.splitlines())}


@pytest.mark.django_db
def test_phase_detected_for_every_scan_also_when_slice_selection_fails(setup, monkeypatch):
    user, dataset, phase = setup
    monkeypatch.setattr(service, 'process_scan', selected)
    result = run(user, dataset)
    output, manifest, root = output_of(dataset)
    assert output.status == 'done'
    assert phase == [3, 3]
    assert manifest['scans']['1.2.3']['status'] == 'completed'
    assert manifest['scans']['1.2.4']['status'] == 'failed'
    for entry in manifest['scans'].values():
        assert entry['contrast_phase'] == PHASE
    assert (manifest['contrast_phase_completed_count'], manifest['contrast_phase_failed_count']) == (2, 0)
    rows = phase_rows(root)
    assert rows['1.2.4']['status'] == 'failed'
    assert rows['1.2.4']['contrast_phase'] == 'portal_venous'
    assert rows['1.2.3']['pi_time_seconds'] == '75.2'
    assert 'Contrast phase: 2 detected, 0 failed' in result['message']


@pytest.mark.django_db
def test_phase_results_kept_when_no_slice_is_selected(setup, monkeypatch):
    user, dataset, phase = setup
    monkeypatch.setattr(service, 'process_scan', lambda *a: (_ for _ in ()).throw(RuntimeError('segmentation crashed')))
    with pytest.raises(RuntimeError, match='Contrast phase: 2 detected'):
        run(user, dataset)
    output, manifest, root = output_of(dataset)
    assert output.status == 'failed'
    assert {row['contrast_phase'] for row in phase_rows(root).values()} == {'portal_venous'}


@pytest.mark.django_db
def test_failed_phase_does_not_affect_slice_selection(setup, monkeypatch):
    user, dataset, phase = setup
    monkeypatch.setattr(service, 'process_scan', selected)
    monkeypatch.setattr(contrastphase, 'detect_contrast_phase',
                        lambda *a, **k: (_ for _ in ()).throw(ValueError('phase model error')))
    result = run(user, dataset)
    output, manifest, root = output_of(dataset)
    assert output.status == 'done'
    entry = manifest['scans']['1.2.3']
    assert (entry['status'], entry['contrast_phase_status']) == ('completed', 'failed')
    assert 'phase model error' in phase_rows(root)['1.2.3']['contrast_phase_error']
    assert 'Contrast phase: 0 detected, 2 failed' in result['message']


@pytest.mark.django_db
def test_resume_after_cancel_runs_only_the_missing_phase(setup, monkeypatch):
    user, dataset, phase = setup
    task_id = str(uuid4())
    TaskRun.objects.create(owner=user, task_key='sliceselect', celery_task_id=task_id, status='queued')

    def select_then_cancel(scan, params, temp_root):
        TaskRun.objects.filter(celery_task_id=task_id).update(cancel_requested=True)
        return selected(scan, params, temp_root)

    monkeypatch.setattr(service, 'process_scan', select_then_cancel)
    with pytest.raises(Ignore):
        run(user, dataset, celery_task=FakeCeleryTask(task_id))
    assert phase == []  # cancelled after the first slice selection, before its phase

    calls = []
    monkeypatch.setattr(service, 'process_scan', lambda *a: calls.append(a[0].series_instance_uid) or selected(*a))
    run(user, dataset)
    output, manifest, root = output_of(dataset)
    assert calls == ['1.2.4']  # the finished scan's slice selection is not redone ...
    assert phase == [3, 3]  # ... but its phase is detected
    assert manifest['contrast_phase_completed_count'] == 2


@pytest.mark.django_db
def test_phase_detection_can_be_switched_off(setup, monkeypatch):
    user, dataset, phase = setup
    monkeypatch.setattr(service, 'process_scan', selected)
    result = run(user, dataset, detect_contrast_phase=False)
    output, manifest, root = output_of(dataset)
    assert phase == []
    assert not (root / service.CONTRAST_PHASES_RELATIVE_PATH).exists()
    assert 'contrast_phase_status' not in manifest['scans']['1.2.3']
    assert 'Contrast phase' not in result['message']
