from .base import AssetProvider


class Tripo(AssetProvider):
    endpoint = "https://api.tripo3d.ai/v2/openapi"

    def data(self, method, route, **kwargs):
        result = self.request(method, route, **kwargs)
        if result["code"] != 0:
            raise RuntimeError(f"Tripo API error {result['code']}")
        return result["data"]

    def check_balance(self) -> int | None:
        try:
            info = self.data("GET", "/user/balance")
            bal = info.get("balance")
            return int(bal) if bal is not None else None
        except Exception:
            return None

    def submit(self, image, prompt):
        payload = {"model_version": "v2.5-20250123", "texture": True}
        if image:
            with image.open("rb") as stream:
                upload = self.data("POST", "/upload", files={"file": ("crop.png", stream, "image/png")})
            payload.update(type="image_to_model", file={"type": "png", "file_token": upload["image_token"]})
        else:
            payload.update(type="text_to_model", prompt=prompt)
        return self.data("POST", "/task", json=payload)["task_id"]

    def poll(self, task):
        data = self.data("GET", "/task/" + task)
        output = data.get("output") or {}
        return (
            data["status"],
            output.get("pbr_model") or output.get("model"),
            output.get("rendered_image"),
            data.get("consumed_credit"),
        )
