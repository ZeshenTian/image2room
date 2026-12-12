"""Locate a supported Blender installation and run isolated workers."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

WORKERS = Path(__file__).resolve().parents[1] / "blender_worker"


def discover():
    candidates = [os.getenv("BLENDER_BIN"), shutil.which("blender"),
                  "/Applications/Blender.app/Contents/MacOS/Blender"]
    if os.name == "nt":
        root = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        candidates.extend(sorted((root / "Blender Foundation").glob("Blender */blender.exe"), reverse=True))
    for candidate in filter(None, candidates):
        if Path(candidate).is_file():
            version = subprocess.check_output([candidate, "--version"], text=True, timeout=30)
            match = re.search(r"Blender (\d+)\.(\d+)", version)
            if match and (4, 2) <= tuple(map(int, match.groups())) < (6, 0):
                return str(candidate)
    raise RuntimeError("Install Blender 4.2–5.x or set BLENDER_BIN")


def run_worker(binary, name, *args):
    env = os.environ.copy()
    if sys.platform == "darwin":
        env["BLENDER_STUDIO_GPU"] = "0"
    subprocess.run([binary, "-b", "--factory-startup", "--python-exit-code", "1",
                    "--python", WORKERS / (name + ".py"), "--", *map(str,args)],
                   env=env, check=True, timeout=3600)
