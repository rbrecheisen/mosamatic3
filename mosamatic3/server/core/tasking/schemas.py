from typing import Literal
from uuid import UUID
from pydantic import BaseModel, Field


class DemoTaskParameters(BaseModel):
  text_value: str = Field(default='Hello from demo task', title='Text value')
  integer_value: int = Field(default=5, title='Iterations', ge=1, le=100)
  float_value: float = Field(default=1.5, title='Float value')
  slider_value: int = Field(default=50, title='Slider value', ge=0, le=100)
  processing_mode: Literal['fast', 'balanced', 'accurate'] = Field(default='balanced', title='Processing mode')
  enable_debug_output: bool = Field(default=False, title='Enable debug output')
  dataset_id: UUID | None = Field(default=None, title='Dataset', json_schema_extra={'ui_widget': 'dataset_select', 'dataset_reference': True})
  dataset_ids: list[UUID] = Field(default_factory=list, title='Datasets', json_schema_extra={'ui_widget': 'dataset_multiselect', 'dataset_reference': True})


class DecompressDicomFilesTaskParameters(BaseModel):
  input_dataset_id: UUID = Field(
    title='Input dataset',
    description='Dataset containing DICOM images. Compressed images are decompressed; already uncompressed images are copied unchanged.',
    json_schema_extra={'ui_widget': 'dataset_select', 'dataset_reference': True},
  )


class RescaleDicomImagesTaskParameters(BaseModel):
  dataset_id: UUID = Field(
    title='Dataset', 
    description='Dataset containing the DICOM files to rescale', 
    json_schema_extra={'ui_widget': 'dataset_select', 'dataset_reference': True}
  )
  target_size: int = Field(
    default=512, 
    title='Target size', 
    ge=64, 
    le=4096, 
    description='Target square image size in pixels'
  )


class SliceSelectTaskParameters(BaseModel):
  dataset_id: UUID = Field(
    title='Dataset', 
    description='Dataset containing the DICOM files to rescale', 
    json_schema_extra={'ui_widget': 'dataset_select', 'dataset_reference': True}
  )
  vertebral_level: Literal['L3', 'T4'] = Field(
    default='L3', 
    title='Vertebral level'
  )
  thumbnail_width: int = Field(
    default=220,
    title='Thumbnail width',
    ge=80,
    le=1000,
    description='Fixed width in pixels for sagittal thumbnails in the overview PNG. Height is scaled to preserve aspect ratio.'
  )
  patient_id_path_part_index: int = Field(
    default=1,
    title='Patient ID part index (advanced, default=1)'
  )
  detect_contrast_phase: bool = Field(
    default=True,
    title='Detect contrast phase',
    description='Also predict the contrast phase of each scan with TotalSegmentator, also when slice '
                'selection fails. Results go to contrast_phases.csv. Adds a TotalSegmentator run per scan.'
  )


class SegmentMuscleFatL3TensorFlowTaskParameters(BaseModel):
  dataset_id: UUID = Field(
    title='Selected slice dataset',
    description='Dataset containing DICOM slices, for example the output of Slice Select',
    json_schema_extra={'ui_widget': 'dataset_select', 'dataset_reference': True},
  )
  model_files_dataset_id: UUID = Field(
    title='Model files dataset',
    description='Dataset containing model-<version>.zip, contour_model-<version>.zip and params-<version>.json',
    json_schema_extra={'ui_widget': 'dataset_select', 'dataset_reference': True},
  )
  model_version: str = Field(
    default='1.0',
    title='Model version',
    description='Model version used to select model-<version>.zip, contour_model-<version>.zip and params-<version>.json',
  )
  input_path_prefix: str | None = Field(
    default='',
    title='Input path prefix',
    description='Optional subfolder/prefix inside the selected slice dataset. Leave empty for root/all files. Use selected_slices for Slice Select output.',
  )
  probabilities: bool = Field(
    default=False,
    title='Output probabilities',
    description='If enabled, stores probability maps instead of hard segmentation labels',
  )


class SegmentMuscleFatT4PyTorchTaskParameters(BaseModel):
  dataset_id: UUID = Field(
    title='T4 slice dataset',
    description='Dataset with T4 axial DICOM slices (typically rescaled to 512x512)',
    json_schema_extra={'ui_widget': 'dataset_select', 'dataset_reference': True},
  )
  model_files_dataset_id: UUID = Field(
    title='T4 PyTorch model dataset',
    description='Dataset containing model-<version>.pt, contour_model-<version>.pt and params-<version>.json (Mosamatic2-compatible PyTorch state_dict models)',
    json_schema_extra={'ui_widget': 'dataset_select', 'dataset_reference': True},
  )
  model_version: str = Field(
    default='1.0',
    title='Model version',
    description='Filename version for model-<version> and params-<version>.json',
  )
  input_path_prefix: str | None = Field(
    default='',
    title='Input path prefix',
    description='Optional folder prefix within the T4 DICOM dataset',
  )
  probabilities: bool = Field(
    default=False,
    title='Output probabilities',
    description='Optional: store HxWxC softmax probability maps instead of 0/1/5/7 labels (not supported by Calculate Scores)',
  )


class CalculateScoresTaskParameters(BaseModel):
  input_dataset_id: UUID = Field(
    title='Input dataset',
    description='Dataset containing both DICOM images and .seg.npy segmentation files.',
    json_schema_extra={'ui_widget': 'dataset_select', 'dataset_reference': True},
  )
  patient_info_dataset_id: UUID | None = Field(
    default=None,
    title='Patient info dataset (optional)',
    description='Optional dataset containing a CSV file with columns: file, height, weight, sex, age.',
    json_schema_extra={'ui_widget': 'dataset_select', 'dataset_reference': True},
  )
  patient_info_relative_path: str | None = Field(
    default='',
    title='Patient info CSV relative path (optional)',
    description='Optional CSV path inside the patient info dataset. Leave empty if the dataset contains exactly one CSV file.',
  )
  file_type: Literal['npy', 'tag'] = Field(
    default='npy',
    title='Segmentation file type',
    description='Use npy for .seg.npy files or tag for .tag files.',
  )
  input_path_prefix: str | None = Field(
    default='',
    title='Input path prefix',
    description='Optional subfolder/prefix inside the input dataset. Leave empty for root/all files.',
  )


class CollectSingleCTImagesTaskParameters(BaseModel):
  input_dataset_id: UUID = Field(
    title='Input dataset',
    description='Dataset containing patient-specific folders with individual CT images.',
    json_schema_extra={
      'ui_widget': 'dataset_select',
      'dataset_reference': True,
    },
  )