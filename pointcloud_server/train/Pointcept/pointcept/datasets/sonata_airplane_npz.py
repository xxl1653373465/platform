"""
Sonata airplane pretraining dataset from flat NPZ files.

This dataset is designed for the local airplane workflow where each sample is
stored as a single ``.npz`` file under folders such as ``2048`` and ``8192``.
Only geometry and normals are used. This dataset intentionally does not expose
any color channel so the pretraining pipeline runs in a pure 6-channel mode
``coord + normal``.
"""

from pathlib import Path
from collections.abc import Sequence

import numpy as np
from torch.utils.data import Dataset

from pointcept.utils.logger import get_root_logger
from .builder import DATASETS
from .transform import Compose


@DATASETS.register_module()
class SonataAirplaneNPZDataset(Dataset):
    def __init__(
        self,
        split="train",
        data_root="data/sonata_airplane",
        transform=None,
        test_mode=False,
        test_cfg=None,
        loop=1,
        use_normals=True,
    ):
        super().__init__()
        self.data_root = Path(data_root)
        self.split = split
        self.transform = Compose(transform)
        self.test_mode = test_mode
        self.test_cfg = test_cfg if test_mode else None
        self.loop = loop if not test_mode else 1
        self.use_normals = use_normals
        if self.test_mode:
            raise NotImplementedError(
                "SonataAirplaneNPZDataset is intended for pretraining only."
            )

        self.data_list = self.get_data_list()
        logger = get_root_logger()
        logger.info(
            "Totally {} x {} samples in {} {} set.".format(
                len(self.data_list), self.loop, self.data_root.name, split
            )
        )

    def get_data_list(self):
        if isinstance(self.split, str):
            split_list = [self.split]
        elif isinstance(self.split, Sequence):
            split_list = list(self.split)
        else:
            raise NotImplementedError

        data_list = []
        for split in split_list:
            split_path = self.data_root / split
            if split_path.is_dir():
                data_list.extend(split_path.glob("*.npz"))
            elif split == "" and self.data_root.is_dir():
                data_list.extend(self.data_root.glob("*.npz"))
            else:
                raise FileNotFoundError(f"Dataset split path not found: {split_path}")

        def _sort_key(path: Path):
            try:
                return (0, int(path.stem))
            except ValueError:
                return (1, path.stem)

        return sorted(data_list, key=_sort_key)

    def get_data_name(self, idx):
        return self.data_list[idx % len(self.data_list)].stem

    def get_split_name(self, idx):
        return self.data_list[idx % len(self.data_list)].parent.name

    def get_data(self, idx):
        data_path = self.data_list[idx % len(self.data_list)]
        data = np.load(data_path, allow_pickle=True)

        coord = data["points"].astype(np.float32)
        if self.use_normals and "normals" in data.files:
            normal = data["normals"].astype(np.float32)
        else:
            normal = np.zeros_like(coord, dtype=np.float32)

        point_count = coord.shape[0]
        data_dict = dict(
            coord=coord,
            normal=normal,
            segment=np.full(point_count, -1, dtype=np.int32),
            instance=np.full(point_count, -1, dtype=np.int32),
            name=self.get_data_name(idx),
            split=self.get_split_name(idx),
        )
        return data_dict

    def prepare_train_data(self, idx):
        data_dict = self.get_data(idx)
        data_dict = self.transform(data_dict)
        return data_dict

    def __getitem__(self, idx):
        return self.prepare_train_data(idx)

    def __len__(self):
        return len(self.data_list) * self.loop
