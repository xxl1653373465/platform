"""Expand a Pointcept linear segmentation head while preserving old classes.

This is intended for transfer initialization, not checkpoint resumption.  The
optimizer and scheduler state in the source checkpoint are deliberately
discarded so the destination must be trained with ``resume=False``.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

import torch
from torch import nn


def expand_head_tensor(
    tensor: torch.Tensor,
    old_classes: int,
    new_classes: int,
    fan_in: int | None = None,
) -> torch.Tensor:
    if tensor.shape[0] != old_classes:
        raise ValueError(
            f"Expected first dimension {old_classes}, got {tuple(tensor.shape)}"
        )

    expanded = tensor.new_empty((new_classes, *tensor.shape[1:]))
    expanded[:old_classes].copy_(tensor)
    if tensor.ndim == 2:
        nn.init.kaiming_uniform_(expanded[old_classes:], a=math.sqrt(5))
    elif tensor.ndim == 1:
        if fan_in is None:
            raise ValueError("fan_in is required when expanding a bias tensor")
        bound = 1 / math.sqrt(fan_in)
        nn.init.uniform_(expanded[old_classes:], -bound, bound)
    else:
        raise ValueError(f"Unsupported segmentation-head tensor shape: {tuple(tensor.shape)}")
    return expanded


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Expand DefaultSegmentorV2 seg_head in a Pointcept checkpoint."
    )
    parser.add_argument("--source", type=Path, required=True, help="Existing model_best.pth")
    parser.add_argument("--output", type=Path, required=True, help="New transfer-initialization checkpoint")
    parser.add_argument("--old-classes", type=int, default=6)
    parser.add_argument("--new-classes", type=int, default=7)
    args = parser.parse_args()

    if args.new_classes <= args.old_classes:
        raise ValueError("--new-classes must be greater than --old-classes")
    if not args.source.is_file():
        raise FileNotFoundError(args.source)
    if args.output.resolve() == args.source.resolve():
        raise ValueError("--output must be different from --source")

    checkpoint = torch.load(args.source, map_location="cpu", weights_only=False)
    if "state_dict" not in checkpoint:
        raise KeyError("Checkpoint does not contain state_dict")

    state_dict = checkpoint["state_dict"]
    head_keys = [
        key
        for key in state_dict
        if key.endswith("seg_head.weight") or key.endswith("seg_head.bias")
    ]
    if not head_keys:
        raise KeyError("No seg_head.weight or seg_head.bias found in checkpoint")

    for key in head_keys:
        fan_in = None
        if key.endswith("seg_head.bias"):
            weight_key = key[: -len("bias")] + "weight"
            fan_in = state_dict[weight_key].shape[1]
        state_dict[key] = expand_head_tensor(
            state_dict[key], args.old_classes, args.new_classes, fan_in
        )

    # Loading an optimizer created for a six-class head is invalid for seven classes.
    checkpoint.pop("optimizer", None)
    checkpoint.pop("scheduler", None)
    checkpoint.pop("scaler", None)
    checkpoint["epoch"] = 0
    checkpoint["best_metric_value"] = float("-inf")
    checkpoint["transfer_init"] = {
        "source": str(args.source),
        "old_classes": args.old_classes,
        "new_classes": args.new_classes,
        "preserved_classes": list(range(args.old_classes)),
        "initialized_classes": list(range(args.old_classes, args.new_classes)),
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    torch.save(checkpoint, args.output)
    print(f"Wrote transfer checkpoint: {args.output}")
    print(f"Preserved class rows: 0..{args.old_classes - 1}")
    print(f"Randomly initialized class rows: {args.old_classes}..{args.new_classes - 1}")


if __name__ == "__main__":
    main()
