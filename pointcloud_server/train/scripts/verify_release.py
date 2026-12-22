from pathlib import Path

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
REQUIRED_FILES = [
    "Pointcept/tools/train.py",
    "Pointcept/tools/test.py",
    "Pointcept/libs/pointops/setup.py",
    "Pointcept/pointcept/datasets/sonata_airplane_npz.py",
    "Pointcept/configs/sonata/pretrain-sonata-airplane-sonata8192-v1m1.py",
    "Pointcept/configs/airplane/semseg-sonata-v1m1-airplane-sixclass-752-corrected.py",
    "data/splits/train_ids.txt",
    "data/splits/test_ids.txt",
]


for relative_path in REQUIRED_FILES:
    path = ROOT / relative_path
    if not path.is_file():
        raise FileNotFoundError(path)

sonata_specs = (
    ("native_2048", 603, 2048),
    ("brep_8192", 149, 8192),
)
for split, expected_count, expected_points in sonata_specs:
    files = sorted((ROOT / "data" / "sonata_8192" / "models" / split).glob("*.npz"))
    if len(files) != expected_count:
        raise RuntimeError(f"{split}: expected {expected_count} files, found {len(files)}")
    for path in files:
        with np.load(path, allow_pickle=True) as data:
            if data["points"].shape != (expected_points, 3):
                raise ValueError(f"{path}: invalid points shape {data['points'].shape}")
            if data["normals"].shape != (expected_points, 3):
                raise ValueError(f"{path}: invalid normals shape {data['normals'].shape}")

ptv3_ids = {}
for split, expected_count in (("train", 602), ("test", 150)):
    split_root = ROOT / "data" / "ptv3_752" / split
    model_dirs = sorted(path for path in split_root.iterdir() if path.is_dir())
    if len(model_dirs) != expected_count:
        raise RuntimeError(f"{split}: expected {expected_count} models, found {len(model_dirs)}")
    ptv3_ids[split] = {path.name for path in model_dirs}
    for model_dir in model_dirs:
        coord = np.load(model_dir / "coord.npy")
        normal = np.load(model_dir / "normal.npy")
        segment = np.load(model_dir / "segment_new.npy")
        instance = np.load(model_dir / "instance.npy")
        if coord.shape != (2048, 3) or normal.shape != (2048, 3):
            raise ValueError(f"{model_dir}: invalid coord/normal shape")
        if segment.shape != (2048,) or instance.shape != (2048,):
            raise ValueError(f"{model_dir}: invalid segment/instance shape")
        if int(segment.min()) < 0 or int(segment.max()) > 6:
            raise ValueError(f"{model_dir}: segment_new.npy label outside [0, 6]")

if ptv3_ids["train"] & ptv3_ids["test"]:
    raise RuntimeError("PTV3 train and test sets overlap")

for split in ("train", "test"):
    split_file = ROOT / "data" / "splits" / f"{split}_ids.txt"
    listed_ids = {
        line.strip()
        for line in split_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    if listed_ids != ptv3_ids[split]:
        raise RuntimeError(f"{split_file}: IDs do not match the packaged dataset")

print("Release verification passed.")
print("Sonata: native_2048=603, brep_8192=149")
print("PTV3: train=602, test=150, labels=0..6 from segment_new.npy")
