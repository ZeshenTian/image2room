"""Adapter for a user-configured local generation service."""
import base64

from .base import AssetProvider


class CustomHTTP(AssetProvider):
    def __init__(self, endpoint, key=""):
        super().__init__(key)
        self.endpoint = endpoint.rstrip("/")
        if not key:
            self.session.headers.pop("Authorization")

    def submit(self,image,prompt):
        payload = {"prompt":prompt}
        if image:
            payload["image_base64"] = base64.b64encode(image.read_bytes()).decode()
        return self.request("POST","/jobs",json=payload)["id"]

    def poll(self,task):
        data = self.request("GET","/jobs/"+task)
        return data["status"],data.get("model_url"),data.get("thumbnail_url"),None
