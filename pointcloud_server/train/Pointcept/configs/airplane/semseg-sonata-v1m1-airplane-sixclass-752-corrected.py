_base_ = ["../_base_/default_runtime.py"]

# Runtime
batch_size = 1
batch_size_val = 1
num_worker = 0
gradient_accumulation_steps = 16
mix_prob = 0.0
clip_grad = 3.0
empty_cache = False
enable_amp = True
enable_wandb = False
evaluate = True
test_only = False
save_path = "exp/airplane/semseg-sixclass-752"

# Seven-class PT-v3m2 segmentation model initialized from an expanded six-class
# model_best.pth. The seventh index (6) is the newly added tail class.
model = dict(
    type="DefaultSegmentorV2",
    num_classes=6,
    backbone_out_channels=64,
    backbone=dict(
        type="PT-v3m2",
        in_channels=6,
        order=("z", "z-trans", "hilbert", "hilbert-trans"),
        stride=(2, 2, 2, 2),
        enc_depths=(3, 3, 3, 12, 3),
        enc_channels=(48, 96, 192, 384, 512),
        enc_num_head=(3, 6, 12, 24, 32),
        enc_patch_size=(1024, 1024, 1024, 1024, 1024),
        dec_depths=(2, 2, 2, 2),
        dec_channels=(64, 96, 192, 384),
        dec_num_head=(4, 6, 12, 24),
        dec_patch_size=(1024, 1024, 1024, 1024),
        mlp_ratio=4,
        qkv_bias=True,
        qk_scale=None,
        attn_drop=0.0,
        proj_drop=0.0,
        drop_path=0.3,
        shuffle_orders=True,
        pre_norm=True,
        enable_rpe=False,
        enable_flash=False,
        upcast_attention=False,
        upcast_softmax=False,
        traceable=False,
        mask_token=False,
        enc_mode=False,
        freeze_encoder=False,
    ),
    criteria=[
        dict(type="CrossEntropyLoss", loss_weight=1.0, ignore_index=-1),
        dict(type="LovaszLoss", mode="multiclass", loss_weight=1.0, ignore_index=-1),
    ],
    freeze_backbone=False,
)

# Optimization
epoch = 300
eval_epoch = 10
optimizer = dict(type="AdamW", lr=0.002, weight_decay=0.02)
scheduler = dict(
    type="OneCycleLR",
    max_lr=[0.002, 0.0002],
    pct_start=0.05,
    anneal_strategy="cos",
    div_factor=10.0,
    final_div_factor=1000.0,
)
param_dicts = [dict(keyword="block", lr=0.0002)]

# Dataset: 603 corrected native clouds + 149 corrected BRep-derived clouds.
# segment_new.npy supplies the seven-class supervision and leaves the original
# six-class segment.npy unchanged for comparison.
dataset_type = "DefaultDataset"
data_root = "../data/ptv3_752"
grid_size = 0.0005

data = dict(
    num_classes=6,
    ignore_index=-1,
    names=[
        "nose",
        "fuselage",
        "vertical_tail",
        "horizontal_tail",
        "main_wing",
        "engine",
    ],
    train=dict(
        type=dataset_type,
        split="train",
        data_root=data_root,
        segment_file="segment_new.npy",
        transform=[
            dict(type="NormalizeCoord"),
            dict(type="RandomRotate", angle=[-1, 1], axis="z", center=[0, 0, 0], p=0.5),
            dict(type="RandomRotate", angle=[-1 / 18, 1 / 18], axis="x", p=0.3),
            dict(type="RandomRotate", angle=[-1 / 18, 1 / 18], axis="y", p=0.3),
            dict(type="RandomScale", scale=[0.95, 1.05]),
            dict(type="RandomJitter", sigma=0.002, clip=0.01),
            dict(
                type="GridSample",
                grid_size=grid_size,
                hash_type="fnv",
                mode="train",
                return_grid_coord=True,
            ),
            dict(type="ToTensor"),
            dict(
                type="Collect",
                keys=("coord", "grid_coord", "segment"),
                feat_keys=("coord", "normal"),
            ),
        ],
        test_mode=False,
    ),
    val=dict(
        type=dataset_type,
        split="test",
        data_root=data_root,
        segment_file="segment_new.npy",
        transform=[
            dict(type="NormalizeCoord"),
            dict(type="Copy", keys_dict={"segment": "origin_segment"}),
            dict(
                type="GridSample",
                grid_size=grid_size,
                hash_type="fnv",
                mode="train",
                return_grid_coord=True,
                return_inverse=True,
            ),
            dict(type="ToTensor"),
            dict(
                type="Collect",
                keys=("coord", "grid_coord", "segment", "origin_segment", "inverse"),
                feat_keys=("coord", "normal"),
            ),
        ],
        test_mode=False,
    ),
    test=dict(
        type=dataset_type,
        split="test",
        data_root=data_root,
        segment_file="segment_new.npy",
        transform=[dict(type="NormalizeCoord")],
        test_mode=True,
        test_cfg=dict(
            voxelize=dict(
                type="GridSample",
                grid_size=grid_size,
                hash_type="fnv",
                mode="test",
                return_grid_coord=True,
            ),
            crop=None,
            post_transform=[
                dict(type="ToTensor"),
                dict(
                    type="Collect",
                    keys=("coord", "grid_coord", "index"),
                    feat_keys=("coord", "normal"),
                ),
            ],
            aug_transform=[
                [
                    dict(
                        type="RandomRotateTargetAngle",
                        angle=[0],
                        axis="z",
                        center=[0, 0, 0],
                        p=1,
                    )
                ]
            ],
        ),
    ),
)

# Load the expanded seven-class model_best checkpoint as a transfer initializer.
hooks = [
    dict(type="CheckpointLoader"),
    dict(type="ModelHook"),
    dict(type="IterationTimer", warmup_iter=2),
    dict(type="InformationWriter"),
    dict(type="SemSegEvaluator"),
    dict(type="CheckpointSaver", save_freq=None),
    dict(type="PreciseEvaluator", test_last=False),
]
