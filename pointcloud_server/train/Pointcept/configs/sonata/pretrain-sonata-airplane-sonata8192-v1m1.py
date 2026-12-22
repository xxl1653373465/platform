"""
Sonata pretraining config for the Sonata_8192 airplane experiment.

Dataset:
- native_2048: 603 manually corrected original 2048-point clouds
- brep_8192: 149 BRep clouds sampled as 16384 -> normalized -> FPS 8192

This config intentionally keeps the same model and optimization settings as
pretrain-sonata-airplane-mixed-v1m1.py so the density experiment remains
comparable.
"""

_base_ = ["pretrain-sonata-airplane-mixed-v1m1.py"]

save_path = "exp/sonata/pretrain-sonata-airplane-sonata8192-v1m1"

# The training scripts run from Pointcept/, so the bundled data is one level up.
sonata_models_root = "../data/sonata_8192/models"

from runpy import run_path

transform = run_path(r"{{ fileDirname }}/pretrain-sonata-airplane-mixed-v1m1.py")[
    "transform"
]
del run_path

data = dict(
    train=dict(
        type="ConcatDataset",
        datasets=[
            dict(
                type="SonataAirplaneNPZDataset",
                split="native_2048",
                data_root=sonata_models_root,
                transform=transform,
                test_mode=False,
                loop=1,
            ),
            dict(
                type="SonataAirplaneNPZDataset",
                split="brep_8192",
                data_root=sonata_models_root,
                transform=transform,
                test_mode=False,
                loop=1,
            ),
        ],
    )
)
