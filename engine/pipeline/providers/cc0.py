#!/usr/bin/env python3
"""
Self-contained CC0 1.0 PBR Texture & Poly Haven 1K glTF Fetcher.
Downloads verified CC0 1.0 PBR texture sets (Poly Haven + ambientCG) and lightweight
Poly Haven 1K glTF furniture models into a local cache directory on demand.
Always sends custom User-Agent per Poly Haven API guidelines.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
import zipfile
from pathlib import Path

UA = "interior-room-builder/1.0 (https://github.com/image2room)"

DEFAULT_POLYHAVEN_TEX_IDS = [
    "laminate_floor_02",
    "fine_grained_wood",
    "wood_table_001",
    "beige_wall_001",
    "brushed_concrete_04",
    "rough_linen",
    "cotton_jersey",
]

DEFAULT_POLYHAVEN_MODEL_IDS = [
    "WoodenChair_01",
    "antique_ceramic_vase_01",
]

DEFAULT_AMBIENTCG_IDS = ["Chipboard004"]


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_file(url: str, dst: Path) -> int:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size > 0:
        return dst.stat().st_size
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    dst.write_bytes(data)
    return len(data)


def fetch_polyhaven_texture(tid: str, out_root: Path) -> dict:
    files = fetch_json(f"https://api.polyhaven.com/files/{tid}")
    t_out = out_root / tid
    entry = {"source": f"Poly Haven ({tid})", "license": "CC0 1.0", "maps": {}}
    for chan_key, role in [("Diffuse", "color"), ("Rough", "roughness"), ("nor_gl", "normal")]:
        chan = files.get(chan_key, {}).get("1k", {})
        fmt_info = chan.get("jpg") or chan.get("png")
        if not fmt_info:
            raise RuntimeError(f"Missing 1k {chan_key} for Poly Haven texture '{tid}'")
        ext = Path(fmt_info["url"]).suffix
        dst = t_out / f"{tid}_{role}_1k{ext}"
        nbytes = download_file(fmt_info["url"], dst)
        entry["maps"][role] = {"path": str(dst), "bytes": nbytes}
    return entry


def fetch_ambientcg_texture(aid: str, out_root: Path) -> dict:
    meta = fetch_json(f"https://ambientcg.com/api/v2/full_json?id={aid}&include=downloadData")
    asset = meta["foundAssets"][0]
    dls = asset["downloadFolders"]["default"]["downloadFiletypeCategories"]["zip"]["downloads"]
    dl1k = next(d for d in dls if d.get("attribute") == "1K-JPG")
    zip_path = out_root / f"{aid}_1K-JPG.zip"
    zbytes = download_file(dl1k["fullDownloadPath"], zip_path)
    t_out = out_root / aid
    t_out.mkdir(parents=True, exist_ok=True)
    entry = {"source": f"ambientCG ({aid})", "license": "CC0 1.0", "zip_bytes": zbytes, "maps": {}}
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.namelist():
            lower = member.lower()
            role = None
            if "_color." in lower:
                role = "color"
            elif "_roughness." in lower:
                role = "roughness"
            elif "_normalgl." in lower:
                role = "normal"
            if role:
                dst = t_out / Path(member).name
                data = zf.read(member)
                dst.write_bytes(data)
                entry["maps"][role] = {"path": str(dst), "bytes": len(data)}
    zip_path.unlink(missing_ok=True)
    return entry


def fetch_polyhaven_model(mid: str, models_root: Path) -> dict:
    m_files = fetch_json(f"https://api.polyhaven.com/files/{mid}")
    gltf_1k = m_files["gltf"]["1k"]["gltf"]
    m_dir = models_root / mid
    m_dir.mkdir(parents=True, exist_ok=True)
    gltf_dst = m_dir / Path(gltf_1k["url"]).name
    mbytes = download_file(gltf_1k["url"], gltf_dst)
    for rel_path, inc_info in gltf_1k.get("include", {}).items():
        inc_dst = (m_dir / rel_path).resolve()
        if not inc_dst.is_relative_to(m_dir.resolve()):
            raise ValueError("Invalid asset include path")
        mbytes += download_file(inc_info["url"], inc_dst)
    return {"gltf_path": str(gltf_dst), "bytes": mbytes, "license": "CC0 1.0"}


def main() -> None:
    ap = argparse.ArgumentParser(description="Fetch CC0 1.0 PBR textures and Poly Haven 1K glTF models.")
    ap.add_argument(
        "--out-dir",
        default=str(Path.home() / ".cache/interior-room-builder/cc0_assets"),
        help="Local cache directory for CC0 textures and polyhaven_models/",
    )
    ap.add_argument("--textures", nargs="*", default=DEFAULT_POLYHAVEN_TEX_IDS)
    ap.add_argument("--ambientcg", nargs="*", default=DEFAULT_AMBIENTCG_IDS)
    ap.add_argument("--models", nargs="*", default=DEFAULT_POLYHAVEN_MODEL_IDS)
    args = ap.parse_args()

    identifiers = [*args.textures,*args.ambientcg,*args.models]
    if any(not name or not name.replace("_","").replace("-","").isalnum() for name in identifiers):
        ap.error("Asset identifiers must contain only letters, digits, hyphens, and underscores")
    out_root = Path(args.out_dir).expanduser().resolve()
    models_root = out_root / "polyhaven_models"
    out_root.mkdir(parents=True, exist_ok=True)
    models_root.mkdir(parents=True, exist_ok=True)

    t0 = time.monotonic()
    manifest = {"out_dir": str(out_root), "textures": {}, "models": {}, "elapsed_s": 0.0}

    for tid in args.textures:
        manifest["textures"][tid] = fetch_polyhaven_texture(tid, out_root)
    for aid in args.ambientcg:
        manifest["textures"][aid] = fetch_ambientcg_texture(aid, out_root)
    for mid in args.models:
        manifest["models"][mid] = fetch_polyhaven_model(mid, models_root)

    manifest["elapsed_s"] = round(time.monotonic() - t0, 2)
    (out_root / "cc0_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "out_dir": str(out_root), "elapsed_s": manifest["elapsed_s"]}, indent=2))


if __name__ == "__main__":
    main()
