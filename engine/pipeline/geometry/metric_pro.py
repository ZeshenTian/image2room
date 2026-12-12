"""Run depth and camera estimation in the optional geometry environment."""
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent


def solve(photos, out, proposals, spec):
    python = os.environ.get("IMAGE2ROOM_METRIC_PYTHON", sys.executable)
    device = os.getenv("IMAGE2ROOM_DEVICE", "cpu")
    if len(photos) == 1:
        subprocess.run([python, ROOT / "extract_single_view.py", "--image", photos[0],
                        "--device", device, "--out-dir", out], check=True)
        flags = ["--camera", out/"camera_auth.json", "--depth", out/"depth_metric.npy"]
    else:
        with TemporaryDirectory(dir=out) as folder:
            for index, path in enumerate(photos):
                shutil.copyfile(path, Path(folder)/f"{index:02d}{path.suffix.lower()}")
            subprocess.run([python, ROOT / "occupancy_shell.py", "--image-dir", folder,
                            "--device", device, "--out-dir", out], check=True)
        flags = ["--camera", out/"cameras.json", "--all-cameras", out/"cameras.json",
                 "--depths", out/"depths.npy"]
    subprocess.run([sys.executable, ROOT.parent/"layout_solver.py", "--layout",
                    out/"layout_spec.json", *flags, "--vlm", proposals, "--out-spec", spec], check=True)
