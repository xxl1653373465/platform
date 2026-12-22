from .defaults import DefaultDataset, DefaultImagePointDataset, ConcatDataset
from .builder import build_dataset
from .utils import point_collate_fn, collate_fn


def _optional_import(import_fn):
    try:
        return import_fn()
    except ImportError:
        return None


# indoor scene
S3DISDataset = _optional_import(lambda: __import__(__name__ + ".s3dis", fromlist=["S3DISDataset"]).S3DISDataset)
_scannet = _optional_import(lambda: __import__(__name__ + ".scannet", fromlist=["ScanNetDataset", "ScanNet200Dataset"]))
ScanNetDataset = getattr(_scannet, "ScanNetDataset", None)
ScanNet200Dataset = getattr(_scannet, "ScanNet200Dataset", None)
ScanNetPPDataset = _optional_import(lambda: __import__(__name__ + ".scannetpp", fromlist=["ScanNetPPDataset"]).ScanNetPPDataset)
ScanNetPairDataset = _optional_import(lambda: __import__(__name__ + ".scannet_pair", fromlist=["ScanNetPairDataset"]).ScanNetPairDataset)
HM3DDataset = _optional_import(lambda: __import__(__name__ + ".hm3d", fromlist=["HM3DDataset"]).HM3DDataset)
Structured3DDataset = _optional_import(lambda: __import__(__name__ + ".structure3d", fromlist=["Structured3DDataset"]).Structured3DDataset)
AEODataset = _optional_import(lambda: __import__(__name__ + ".aeo", fromlist=["AEODataset"]).AEODataset)

# outdoor scene
SemanticKITTIDataset = _optional_import(lambda: __import__(__name__ + ".semantic_kitti", fromlist=["SemanticKITTIDataset"]).SemanticKITTIDataset)
NuScenesDataset = _optional_import(lambda: __import__(__name__ + ".nuscenes", fromlist=["NuScenesDataset"]).NuScenesDataset)
WaymoDataset = _optional_import(lambda: __import__(__name__ + ".waymo", fromlist=["WaymoDataset"]).WaymoDataset)

# object
ModelNetDataset = _optional_import(lambda: __import__(__name__ + ".modelnet", fromlist=["ModelNetDataset"]).ModelNetDataset)
ShapeNetPartDataset = _optional_import(lambda: __import__(__name__ + ".shapenet_part", fromlist=["ShapeNetPartDataset"]).ShapeNetPartDataset)
from .sonata_airplane_npz import SonataAirplaneNPZDataset

# dataloader
from .dataloader import MultiDatasetDataloader
