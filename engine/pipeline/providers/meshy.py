"""Meshy OpenAPI v2 provider adapter for WebGL-budgeted PBR furniture assets."""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

from .base import AssetProvider


class Meshy(AssetProvider):
    endpoint = "https://api.meshy.ai/openapi/v2"

    def _model_config(self) -> dict:
        return {
            "ai_model": os.getenv("MESHY_AI_MODEL", "meshy-7.5"),
            "should_texture": True,
            "texture_model": os.getenv("MESHY_TEXTURE_MODEL", "meshy-7"),
            "enable_pbr": True,
            "should_remesh": True,
            "topology": "triangle",
            "target_polycount": int(os.getenv("MESHY_TARGET_POLYCOUNT", "6000")),
            "target_formats": ["glb"],
        }

    def estimated_credits(self) -> int:
        model = os.getenv("MESHY_AI_MODEL", "meshy-7.5")
        if "lite" in model:
            return 15
        return 30

    def check_balance(self) -> int | None:
        try:
            data = self.request("GET", "/balance")
            bal = data.get("balance")
            return int(bal) if bal is not None else None
        except Exception:
            return None

    def cache_signature(self, image: Path | None, prompt: str) -> str:
        cfg = self._model_config()
        h = hashlib.sha256()
        h.update(f"{cfg['ai_model']}|{cfg['texture_model']}|{cfg['target_polycount']}|{cfg['enable_pbr']}|".encode("utf-8"))
        if image is not None:
            h.update(image.read_bytes())
        h.update(b"|")
        h.update((prompt or "").encode("utf-8"))
        return h.hexdigest()

    def submit(self, image: Path | None, prompt: str) -> str:
        payload = self._model_config()
        if image:
            payload["image_url"] = "data:image/png;base64," + base64.b64encode(image.read_bytes()).decode()
            if prompt and prompt.strip():
                payload["texture_prompt"] = prompt.strip()[:400]
            route = "/image-to-3d"
        else:
            payload.update(prompt=prompt)
            route = "/text-to-3d"
        return self.request("POST", route, json=payload)["id"]

    def poll(self, task: str):
        data = self.request("GET", "/tasks/" + task)
        out = data.get("output") or {}
        return (
            data["status"].lower(),
            (out.get("model_urls") or {}).get("glb"),
            out.get("thumbnail_url"),
            data.get("consumed_credits"),
        )
