"""Local Studio FastAPI server with SSE job streaming, natural-language editing, refinement, and rebaking."""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from PIL import Image
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from engine.pipeline.blender import discover
from engine.pipeline.vlm.nl_editor import apply_patch_ops, nl_edit_scene
from packages.schema.models import Scene

SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,96}$")
VIEWER_FILES = {"room.glb", "scene_spec.json", "camera.json", "before.jpg",
                "lightmap_day.webp", "lightmap_evening.webp"}


def _detect_blender_info() -> dict[str, Any]:
    try:
        binary = discover()
        proc = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=10, check=False)
        first = (proc.stdout or "").splitlines()[0].strip() if proc.stdout else ""
        return {"available": True, "binary": Path(binary).name, "version": first or "detected"}
    except Exception:
        return {"available": False, "binary": None, "version": None}


def _safe_slug(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", (name or "").strip().lower()).strip("-")
    return slug[:48] or f"room-{uuid.uuid4().hex[:6]}"


@dataclass
class JobState:
    job_id: str
    kind: str
    room_id: str
    status: str = "queued"
    events: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    error: str | None = None
    result: dict[str, Any] | None = None

    def push(self, stage: str, progress: float, message: str, **extra: Any) -> None:
        ev = {
            "job_id": self.job_id,
            "kind": self.kind,
            "room_id": self.room_id,
            "stage": stage,
            "progress": round(progress, 3),
            "message": message,
            "ts": round(time.time(), 3),
            **extra,
        }
        self.events.append(ev)


class NLEditRequest(BaseModel):
    instruction: str
    scene_spec: dict[str, Any] | None = None
    provider: str | None = None
    apply: bool = False


class PatchApplyRequest(BaseModel):
    ops: list[dict[str, Any]]
    scene_spec: dict[str, Any] | None = None


class RefineRequest(BaseModel):
    item_id: str
    provider: str = "meshy"
    max_credits: int = 60


class RebakeRequest(BaseModel):
    scene_spec: dict[str, Any] | None = None
    bake_samples: int = 48


def create_app(
    *,
    workspace_dir: Path | None = None,
    demos_dir: Path | None = None,
    static_dist_dir: Path | None = None,
) -> FastAPI:
    repo_root = Path(__file__).resolve().parents[2]
    rooms_root = (workspace_dir or (repo_root / "artifacts" / "studio-rooms")).resolve()
    rooms_root.mkdir(parents=True, exist_ok=True)
    demos_root = (demos_dir or (repo_root / "apps" / "studio" / "public" / "demos")).resolve()
    dist_root = (static_dist_dir or (repo_root / "apps" / "studio" / "dist")).resolve()

    app = FastAPI(title="image2room Local Studio API", version="1.1.0-rc.1")
    dev_origins = ["http://127.0.0.1:5173", "http://localhost:5173"]

    @app.middleware("http")
    async def check_browser_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and origin not in dev_origins:
            if origin != f"{request.url.scheme}://{request.url.netloc}":
                return JSONResponse({"detail": "Untrusted browser origin"}, status_code=403)
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=dev_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    jobs: dict[str, JobState] = {}

    def _resolve_room_dir(room_id: str) -> tuple[Path, bool]:
        if not SAFE_ID_RE.match(room_id):
            raise HTTPException(status_code=400, detail="Invalid room_id")
        local_dir = rooms_root / room_id
        if local_dir.is_symlink():
            raise HTTPException(status_code=404, detail="Room not found")
        if local_dir.is_dir():
            return local_dir, False
        demo_dir = demos_root / room_id
        if not demo_dir.is_symlink() and demo_dir.is_dir():
            return demo_dir, True
        raise HTTPException(status_code=404, detail=f"Room '{room_id}' not found")

    def _load_scene(room_id: str) -> tuple[Path, bool, dict[str, Any]]:
        rdir, is_demo = _resolve_room_dir(room_id)
        spec_path = rdir / "scene_spec.json"
        if spec_path.is_symlink() or not spec_path.is_file():
            raise HTTPException(status_code=404, detail=f"scene_spec.json missing for '{room_id}'")
        return rdir, is_demo, json.loads(spec_path.read_text(encoding="utf-8"))

    @app.get("/api/health")
    def health(probe: bool = False) -> dict[str, Any]:
        if probe:
            # Detect the backend even when a cold Blender process takes seconds to start.
            return {"ok": True, "mode": "local-studio"}
        return {
            "ok": True,
            "mode": "local-studio",
            "version": "1.1.0-rc.1",
            "blender": _detect_blender_info(),
            "providers": {
                "meshy": bool(os.getenv("MESHY_API_KEY")),
                "tripo": bool(os.getenv("TRIPO_API_KEY")),
                "custom": bool(os.getenv("IMAGE2ROOM_ASSET_ENDPOINT")),
                "vlm": os.getenv("IMAGE2ROOM_VLM", "gemini"),
                "vlm_ready": bool(
                    os.getenv("GEMINI_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("OPENROUTER_API_KEY")
                ),
            },
        }

    @app.get("/api/rooms")
    def list_rooms() -> dict[str, Any]:
        rooms: list[dict[str, Any]] = []
        manifest_path = demos_root / "rooms.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                for entry in (manifest if isinstance(manifest, list) else manifest.get("rooms", [])):
                    rooms.append({**entry, "source": "demo"})
            except json.JSONDecodeError:
                pass

        for sub in sorted(rooms_root.iterdir()):
            if (not SAFE_ID_RE.fullmatch(sub.name) or sub.is_symlink()
                    or not sub.is_dir() or not (sub / "room.glb").is_file()
                    or (sub / "room.glb").is_symlink() or (sub / "scene_spec.json").is_symlink()):
                continue
            rooms.append(
                {
                    "id": sub.name,
                    "title": sub.name.replace("-", " ").title(),
                    "source": "local",
                    "baseUrl": f"/local-rooms/{sub.name}",
                    "hasEvening": (sub / "lightmap_evening.webp").is_file() and not (sub / "lightmap_evening.webp").is_symlink(),
                    "hasBefore": (sub / "before.jpg").is_file() and not (sub / "before.jpg").is_symlink(),
                }
            )
        return {"rooms": rooms}

    @app.post("/api/build")
    async def start_build(
        files: list[UploadFile] = File(...),
        name: str = Form("my-room"),
        geometry: Literal["lite", "metric"] = Form("lite"),
        quality: Literal["fast", "hero", "ultra"] = Form("fast"),
        provider: Literal["meshy", "tripo", "custom"] = Form("meshy"),
        max_credits: int = Form(90, ge=0),
        bake_samples: int = Form(48, ge=1, le=4096),
    ) -> dict[str, Any]:
        if not (len(files) == 1 or 3 <= len(files) <= 8):
            raise HTTPException(400, "Upload 1 photo or 3-8 photos")
        if len(files) > 1:
            geometry = "metric"

        formats = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}
        for up in files:
            fmt = formats.get(Path(up.filename or "").suffix.lower())
            if not fmt or up.content_type != "image/" + fmt.lower():
                raise HTTPException(400, "Expected JPEG, PNG or WebP with matching type")
            if up.size is None or up.size > 20 * 1024 * 1024:
                raise HTTPException(413, "Maximum photo size is 20 MiB")
            try:
                with Image.open(up.file, formats=[fmt]) as image:
                    if image.width * image.height > 40_000_000:
                        raise HTTPException(413, "Maximum photo resolution is 40 MP")
                    image.verify()
                await up.seek(0)
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
                raise HTTPException(400, "Invalid photograph") from exc

        room_id = f"{_safe_slug(name)}-{uuid.uuid4().hex[:12]}"
        room_dir = rooms_root / room_id
        room_dir.mkdir()
        src_dir = room_dir / "source"
        src_dir.mkdir()
        saved_paths: list[Path] = []
        for idx, up in enumerate(files):
            ext = Path(up.filename).suffix.lower()
            dest = src_dir / f"view_{idx:02d}{ext}"
            dest.write_bytes(await up.read())
            saved_paths.append(dest)
        with Image.open(saved_paths[0]) as photo:
            photo.convert("RGB").save(room_dir / "before.jpg", quality=90)

        job_id = uuid.uuid4().hex[:12]
        job = JobState(job_id=job_id, kind="build", room_id=room_id)
        job.push("queued", 0.05, f"Queued {len(saved_paths)} photo(s) for {geometry}/{quality} build")
        jobs[job_id] = job

        def _worker() -> None:
            try:
                job.status = "running"
                job.push("triage", 0.15, "Validating input photographs...")
                from engine.pipeline.cli import build as cli_build
                import argparse

                ns = argparse.Namespace(
                    images=[str(p) for p in saved_paths],
                    out=room_dir,
                    geometry=geometry,
                    quality=quality,
                    provider=provider,
                    max_credits=max_credits,
                    max_hero_items=None,
                    no_studio_ref=False,
                    dry_run_assets=False,
                    reuse_proposals=None,
                    bake_samples=bake_samples,
                )
                job.push("building", 0.40, "Extracting layout, solving physics, and baking dual lightmaps...")
                cli_build(ns)
                job.status = "completed"
                job.result = {"room_id": room_id, "baseUrl": f"/local-rooms/{room_id}"}
                job.push("completed", 1.0, "Room ready for real-time walkthrough", result=job.result)
            except Exception as exc:
                job.status = "failed"
                job.error = str(exc)
                job.push("failed", 1.0, f"Build failed: {exc}", error=str(exc))
            finally:
                job.done = True

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id, "room_id": room_id}

    @app.get("/api/jobs/{job_id}/events")
    async def job_events(job_id: str) -> StreamingResponse:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")

        async def _stream():
            cursor = 0
            while True:
                while cursor < len(job.events):
                    ev = job.events[cursor]
                    cursor += 1
                    yield f"event: {ev['stage']}\ndata: {json.dumps(ev)}\n\n"
                if job.done and cursor >= len(job.events):
                    break
                await asyncio.sleep(0.2)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    @app.post("/api/rooms/{room_id}/nl-edit")
    def nl_edit(room_id: str, req: NLEditRequest) -> dict[str, Any]:
        rdir, is_demo, disk_scene = _load_scene(room_id)
        base_scene = req.scene_spec if req.scene_spec is not None else disk_scene
        try:
            result = nl_edit_scene(req.instruction, base_scene, provider=req.provider)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"NL edit failed: {exc}") from exc

        if req.apply and not is_demo:
            (rdir / "scene_spec.json").write_text(json.dumps(result["preview_scene"], indent=2), encoding="utf-8")
        return result

    @app.post("/api/rooms/{room_id}/apply-ops")
    def apply_ops(room_id: str, req: PatchApplyRequest) -> dict[str, Any]:
        _, _, disk_scene = _load_scene(room_id)
        base_scene = req.scene_spec if req.scene_spec is not None else disk_scene
        try:
            return apply_patch_ops(base_scene, req.ops)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/rooms/{room_id}/refine")
    def start_refine(room_id: str, req: RefineRequest) -> dict[str, Any]:
        rdir, is_demo, disk_scene = _load_scene(room_id)
        target_dir = rdir
        target_room_id = room_id
        if is_demo:
            # Fork built-in demo into local workspace so demos stay immutable
            target_room_id = f"{room_id}-edit-{uuid.uuid4().hex[:5]}"
            target_dir = rooms_root / target_room_id
            target_dir.mkdir(parents=True, exist_ok=True)
            for fname in ("scene_spec.json", "before.jpg", "camera.json", "room.glb", "lightmap_day.webp", "lightmap_evening.webp"):
                src_f = rdir / fname
                if src_f.is_file():
                    (target_dir / fname).write_bytes(src_f.read_bytes())

        if not any(it["id"] == req.item_id for it in disk_scene.get("furniture", [])):
            raise HTTPException(status_code=404, detail=f"Furniture item '{req.item_id}' not found")

        job_id = uuid.uuid4().hex[:12]
        job = JobState(job_id=job_id, kind="refine", room_id=target_room_id)
        job.push("queued", 0.05, f"Queued {req.provider} refinement for {req.item_id}")
        jobs[job_id] = job

        def _worker() -> None:
            try:
                job.status = "running"
                job.push("refining", 0.35, f"Generating 3D hero asset via {req.provider} and re-baking...")
                from engine.pipeline.cli import refine as cli_refine
                import argparse

                imgs = [target_dir / "before.jpg"] if (target_dir / "before.jpg").is_file() else None
                ns = argparse.Namespace(
                    room=target_dir,
                    item=req.item_id,
                    items=None,
                    provider=req.provider,
                    images=imgs,
                    max_credits=req.max_credits,
                    no_studio_ref=False,
                    dry_run_assets=False,
                    bake_samples=48,
                )
                cli_refine(ns)
                job.status = "completed"
                job.result = {"room_id": target_room_id, "baseUrl": f"/local-rooms/{target_room_id}"}
                job.push("completed", 1.0, f"Refined {req.item_id} and updated lightmaps", result=job.result)
            except Exception as exc:
                job.status = "failed"
                job.error = str(exc)
                job.push("failed", 1.0, f"Refine failed: {exc}", error=str(exc))
            finally:
                job.done = True

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id, "room_id": target_room_id}

    @app.post("/api/rooms/{room_id}/rebake")
    def start_rebake(room_id: str, req: RebakeRequest) -> dict[str, Any]:
        rdir, is_demo, disk_scene = _load_scene(room_id)
        spec_to_bake = req.scene_spec if req.scene_spec is not None else disk_scene
        try:
            Scene.model_validate(spec_to_bake)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Invalid scene_spec: {exc}") from exc

        target_dir = rdir
        target_room_id = room_id
        if is_demo:
            target_room_id = f"{room_id}-rebake-{uuid.uuid4().hex[:5]}"
            target_dir = rooms_root / target_room_id
            target_dir.mkdir(parents=True, exist_ok=True)
            if (rdir / "before.jpg").is_file():
                (target_dir / "before.jpg").write_bytes((rdir / "before.jpg").read_bytes())

        (target_dir / "scene_spec.json").write_text(json.dumps(spec_to_bake, indent=2), encoding="utf-8")

        job_id = uuid.uuid4().hex[:12]
        job = JobState(job_id=job_id, kind="rebake", room_id=target_room_id)
        job.push("queued", 0.05, "Queued Blender dual-lightmap rebake")
        jobs[job_id] = job

        def _worker() -> None:
            try:
                job.status = "running"
                job.push("baking", 0.40, "Running Blender Gate 1 check and Day/Evening Cycles lightmap bake...")
                from engine.pipeline.cli import bake_scene

                bake_scene(discover(), target_dir / "scene_spec.json", target_dir, samples=req.bake_samples)
                job.status = "completed"
                job.result = {"room_id": target_room_id, "baseUrl": f"/local-rooms/{target_room_id}"}
                job.push("completed", 1.0, "Dual lightmaps and GLB rebuilt", result=job.result)
            except Exception as exc:
                job.status = "failed"
                job.error = str(exc)
                job.push("failed", 1.0, f"Rebake failed: {exc}", error=str(exc))
            finally:
                job.done = True

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job_id, "room_id": target_room_id}

    @app.get("/local-rooms/{room_id}/{file_path:path}")
    def serve_local_room_file(room_id: str, file_path: str) -> FileResponse:
        if not SAFE_ID_RE.match(room_id):
            raise HTTPException(status_code=400, detail="Invalid room_id")
        base = rooms_root / room_id
        target = base / file_path
        if file_path not in VIEWER_FILES or base.is_symlink() or target.is_symlink() or not target.is_file():
            raise HTTPException(status_code=404, detail="Asset not found")
        return FileResponse(target)

    if dist_root.is_dir():
        app.mount("/", StaticFiles(directory=str(dist_root), html=True), name="studio-frontend")

    return app


def run_server(host: str = "127.0.0.1", port: int = 8787, workspace_dir: Path | None = None) -> None:
    import uvicorn

    app = create_app(workspace_dir=workspace_dir)
    uvicorn.run(app, host=host, port=port)
