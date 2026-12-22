from __future__ import annotations

import argparse
import json
import random
import shutil
from pathlib import Path

import numpy as np


LABEL_VOCAB = [
    "nose",
    "fuselage",
    "vertical_tail",
    "horizontal_tail",
    "main_wing",
    "engine",
    "tail",
]


def sorted_npz_files(root: Path) -> list[Path]:
    def key(path: Path):
        try:
            return (0, int(path.stem))
        except ValueError:
            return (1, path.stem)

    return sorted(root.glob("*.npz"), key=key)


def copy_native_and_brep(native_root: Path, brep_root: Path, merged_root: Path) -> list[dict]:
    if merged_root.exists():
        shutil.rmtree(merged_root)
    merged_root.mkdir(parents=True)

    records = []
    for src in sorted_npz_files(native_root):
        dst_name = src.name
        shutil.copy2(src, merged_root / dst_name)
        records.append({"id": src.stem, "source": "native_603", "path": str(src)})

    for src in sorted_npz_files(brep_root):
        dst_name = f"b{int(src.stem):04d}.npz"
        shutil.copy2(src, merged_root / dst_name)
        records.append({"id": Path(dst_name).stem, "source": "brep_2048", "path": str(src)})

    return records


def create_split(records: list[dict], split_root: Path, test_ratio: float, seed: int) -> dict:
    split_root.mkdir(parents=True, exist_ok=True)
    ids = [record["id"] for record in records]
    test_count = round(len(ids) * test_ratio)
    if test_count <= 0 or test_count >= len(ids):
        raise ValueError(f"Invalid test_count={test_count} for total={len(ids)}")

    rng = random.Random(seed)
    shuffled = ids.copy()
    rng.shuffle(shuffled)
    test_ids = sorted(shuffled[:test_count])
    train_ids = sorted(shuffled[test_count:])

    (split_root / "train_ids.txt").write_text("\n".join(train_ids) + "\n", encoding="utf-8")
    (split_root / "test_ids.txt").write_text("\n".join(test_ids) + "\n", encoding="utf-8")

    meta = {
        "seed": seed,
        "test_ratio": test_ratio,
        "total_models": len(ids),
        "train_count": len(train_ids),
        "test_count": len(test_ids),
        "train_ids": train_ids,
        "test_ids": test_ids,
    }
    (split_root / "split_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return meta


def export_one_model(src_npz: Path, dst_dir: Path) -> None:
    with np.load(src_npz, allow_pickle=True) as data:
        points = data["points"].astype(np.float32)
        normals = data["normals"].astype(np.float32)
        if "seven_class_label_id" in data.files:
            labels = data["seven_class_label_id"].astype(np.int32)
        elif "segment_new" in data.files:
            labels = data["segment_new"].astype(np.int32)
        elif "six_class_label_id" in data.files:
            labels = data["six_class_label_id"].astype(np.int32)
        else:
            raise KeyError(
                f"{src_npz} does not contain seven_class_label_id, segment_new, or six_class_label_id"
            )
        if "instance_label" in data.files:
            instance = data["instance_label"].astype(np.int32)
        elif "face_indices" in data.files:
            instance = data["face_indices"].astype(np.int32)
        else:
            instance = np.zeros(labels.shape, dtype=np.int32)

    if points.shape != (2048, 3):
        raise ValueError(f"{src_npz} invalid points shape: {points.shape}")
    if normals.shape != (2048, 3):
        raise ValueError(f"{src_npz} invalid normals shape: {normals.shape}")
    if labels.shape != (2048,):
        raise ValueError(f"{src_npz} invalid label shape: {labels.shape}")
    if int(labels.min()) < 0 or int(labels.max()) > 6:
        raise ValueError(f"{src_npz} labels outside [0, 6]")
    if instance.shape != (2048,):
        instance = np.zeros((2048,), dtype=np.int32)

    dst_dir.mkdir(parents=True, exist_ok=True)
    np.save(dst_dir / "coord.npy", points)
    np.save(dst_dir / "normal.npy", normals)
    np.save(dst_dir / "segment_new.npy", labels)
    np.save(dst_dir / "instance.npy", instance)


def export_pointcept_dataset(merged_root: Path, split_root: Path, out_root: Path) -> dict:
    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True)

    split_counts = {}
    for split_name in ("train", "test"):
        ids = [
            line.strip()
            for line in (split_root / f"{split_name}_ids.txt").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        split_counts[split_name] = len(ids)
        for model_id in ids:
            src = merged_root / f"{model_id}.npz"
            if not src.exists():
                raise FileNotFoundError(src)
            export_one_model(src, out_root / split_name / model_id)

    meta = {
        "source_npz_dir": str(merged_root),
        "split_dir": str(split_root),
        "pointcept_dataset_root": str(out_root),
        "train_count": split_counts["train"],
        "test_count": split_counts["test"],
        "total_count": split_counts["train"] + split_counts["test"],
        "num_classes": len(LABEL_VOCAB),
        "label_vocab": LABEL_VOCAB,
        "per_sample_files": ["coord.npy", "normal.npy", "segment_new.npy", "instance.npy"],
    }
    (out_root / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_root / "label_vocab.json").write_text(
        json.dumps(LABEL_VOCAB, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return meta


def main() -> None:
    release_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Prepare the 603 native + 149 BRep corrected Pointcept dataset."
    )
    parser.add_argument(
        "--native-root",
        type=Path,
        required=True,
        help="Directory containing the 603 corrected native NPZ files.",
    )
    parser.add_argument(
        "--brep-root",
        type=Path,
        required=True,
        help="Directory containing the 149 corrected BRep-derived 2048-point NPZ files.",
    )
    parser.add_argument(
        "--merged-root",
        type=Path,
        default=release_root / "data" / "merged_752_corrected",
    )
    parser.add_argument(
        "--split-root",
        type=Path,
        default=release_root / "data" / "splits",
    )
    parser.add_argument(
        "--out-root",
        type=Path,
        default=release_root / "data" / "ptv3_752",
    )
    parser.add_argument("--seed", type=int, default=20260710)
    parser.add_argument("--test-ratio", type=float, default=0.2)
    args = parser.parse_args()

    records = copy_native_and_brep(args.native_root, args.brep_root, args.merged_root)
    source_counts = {}
    for record in records:
        source_counts[record["source"]] = source_counts.get(record["source"], 0) + 1

    merge_meta = {
        "native_root": str(args.native_root),
        "brep_root": str(args.brep_root),
        "merged_root": str(args.merged_root),
        "total_count": len(records),
        "source_counts": source_counts,
        "records": records,
    }
    (args.merged_root / "merge_meta.json").write_text(
        json.dumps(merge_meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    split_meta = create_split(records, args.split_root, args.test_ratio, args.seed)
    dataset_meta = export_pointcept_dataset(args.merged_root, args.split_root, args.out_root)

    print(
        json.dumps(
            {
                "merged_root": str(args.merged_root),
                "split_root": str(args.split_root),
                "out_root": str(args.out_root),
                "source_counts": source_counts,
                "split": {
                    "train": split_meta["train_count"],
                    "test": split_meta["test_count"],
                },
                "dataset_total": dataset_meta["total_count"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
