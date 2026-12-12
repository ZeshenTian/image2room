"""Durable provider job receipt, content-hash caching, and bounded polling."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import time

import requests


@contextmanager
def job_lock(folder: Path):
    lock = folder / ".submitting"
    try:
        handle = lock.open("x")
    except FileExistsError as exc:
        raise RuntimeError("Generation already active. Inspect the job receipt before retrying.") from exc
    try:
        with handle:
            yield
    finally:
        lock.unlink(missing_ok=True)


class AssetProvider:
    endpoint: str

    def __init__(self, key: str):
        self.session = requests.Session()
        self.session.headers["Authorization"] = "Bearer " + key

    def request(self, method: str, route: str, **kwargs):
        url = self.endpoint + route
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                response = self.session.request(method, url, timeout=(15, 120), **kwargs)
                if response.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(2 ** (attempt + 1))
                    continue
                if response.status_code >= 400:
                    body = (response.text or "").strip()[:400]
                    raise requests.HTTPError(
                        f"{response.status_code} {response.reason} for {route}: {body}",
                        response=response,
                    )
                return response.json()
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"Request failed for {route}")

    def check_balance(self) -> int | None:
        return None

    def estimated_credits(self) -> int:
        return 30

    def cache_signature(self, image: Path | None, prompt: str) -> str:
        h = hashlib.sha256()
        if image is not None:
            h.update(image.read_bytes())
        h.update(b"|")
        h.update((prompt or "").encode("utf-8"))
        return h.hexdigest()

    def submit(self, image: Path | None, prompt: str):
        raise NotImplementedError

    def poll(self, task: str):
        raise NotImplementedError

    def is_cached(self, folder: Path, image: Path | None, prompt: str) -> Path | None:
        digest = self.cache_signature(image, prompt)
        slot = self._resolve_slot(folder, digest)
        receipt = slot / "task.json"
        model = slot / "model.glb"
        if receipt.is_file() and model.is_file():
            try:
                job = json.loads(receipt.read_text(encoding="utf-8"))
                if job.get("input_hash") == digest and job.get("finished"):
                    return model
            except (json.JSONDecodeError, OSError):
                return None
        return None

    def _resolve_slot(self, folder: Path, digest: str) -> Path:
        # Backward-compatible with existing receipt directly inside `folder`;
        # if a different input_hash already exists in `folder`, isolate cleanly into `folder/<digest[:12]>`.
        legacy_receipt = folder / "task.json"
        if legacy_receipt.is_file():
            try:
                old = json.loads(legacy_receipt.read_text(encoding="utf-8"))
                if old.get("input_hash") == digest:
                    return folder
            except (json.JSONDecodeError, OSError):
                pass
            return folder / digest[:12]
        return folder / digest[:12]

    def generate(self, folder: Path, image: Path | None, prompt: str) -> Path:
        digest = self.cache_signature(image, prompt)
        slot = self._resolve_slot(folder, digest)
        slot.mkdir(parents=True, exist_ok=True)
        with job_lock(slot):
            return self._generate(slot, image, prompt, digest)

    def _generate(self, folder: Path, image: Path | None, prompt: str, digest: str) -> Path:
        receipt = folder / "task.json"
        t0 = time.monotonic()
        if receipt.exists():
            job = json.loads(receipt.read_text(encoding="utf-8"))
            if job.get("input_hash") != digest:
                raise ValueError("Asset input changed. Use a new job directory.")
        else:
            job = {
                "task_id": self.submit(image, prompt),
                "input_hash": digest,
                "prompt": prompt,
                "image": image.name if image else None,
            }
            record(receipt, job)
        model = folder / "model.glb"
        if model.exists() and job.get("finished"):
            return model
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            status, url, preview, credits = self.poll(job["task_id"])
            if status in ("success", "succeeded"):
                download(url, model)
                if preview:
                    try:
                        download(preview, folder / "preview.png")
                    except Exception:
                        pass
                record(
                    receipt,
                    {
                        **job,
                        "finished": True,
                        "consumed_credits": credits,
                        "elapsed_s": round(time.monotonic() - t0, 2),
                    },
                )
                return model
            if status not in ("pending", "queued", "running", "processing", "in_progress", "waiting"):
                raise RuntimeError(f"Generation ended with status {status}")
            time.sleep(5)
        raise TimeoutError("Generation timed out. Resume using the same room directory.")


def record(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def download(url: str, dest: Path) -> None:
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError("Provider did not return an HTTPS asset")
    with requests.get(url, stream=True, timeout=(15, 120)) as response:
        response.raise_for_status()
        tmp = dest.with_suffix(".part")
        with tmp.open("wb") as fp:
            for chunk in response.iter_content(65536):
                fp.write(chunk)
        if dest.suffix == ".glb":
            with tmp.open("rb") as f:
                if f.read(4) != b"glTF":
                    raise ValueError("Provider output is not GLB")
        tmp.replace(dest)
