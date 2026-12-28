import importlib
import sys


MODULES = [
    "torch",
    "numpy",
    "addict",
    "yaml",
    "torch_scatter",
    "torch_sparse",
    "torch_cluster",
    "torch_geometric",
    "spconv",
    "timm",
    "tensorboard",
    "tensorboardX",
    "einops",
    "scipy",
    "plyfile",
    "termcolor",
]


print("python", sys.executable)
failed = []
for module_name in MODULES:
    try:
        module = importlib.import_module(module_name)
        print("OK", module_name, getattr(module, "__version__", "unknown"))
    except Exception as exc:
        failed.append(module_name)
        print("MISS", module_name, f"{type(exc).__name__}: {exc}")

torch = importlib.import_module("torch")

print("torch_cuda", torch.version.cuda)
print("cuda_available", torch.cuda.is_available())
print("gpu_count", torch.cuda.device_count())
if failed:
    raise SystemExit("Missing dependencies: " + ", ".join(failed))
