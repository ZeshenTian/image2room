"""Versioned scene and atomic edit contracts."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, model_validator

Vector = tuple[float, float, float]
Size = tuple[PositiveFloat, PositiveFloat, PositiveFloat]


class Furniture(BaseModel):
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,96}$")
    category: str = Field(min_length=1)
    position_world_m: Vector
    dims_local_m: Size
    yaw_deg: float


class RoomLayout(BaseModel):
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)
    polygon_xy_m: list[tuple[float, float]] = Field(min_length=3)
    bounds: dict[str, float]


class Scene(BaseModel):
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)
    schema_version: Literal["scene_spec.v1"]
    room_layout: RoomLayout
    camera: dict
    furniture: list[Furniture]
    surfaces: dict

    @model_validator(mode="after")
    def unique_ids(self):
        if len({item.id for item in self.furniture}) != len(self.furniture):
            raise ValueError("Duplicate furniture ID")
        return self


class PatchBase(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,96}$")


class Move(PatchBase):
    op: Literal["move"]
    value: Vector


class Resize(PatchBase):
    op: Literal["resize"]
    value: Size


class Rotate(PatchBase):
    op: Literal["rotate"]
    value: float


class Recolor(PatchBase):
    op: Literal["recolor"]
    value: str = Field(pattern=r"^#[a-fA-F0-9]{6}$")


class Remove(PatchBase):
    op: Literal["remove"]


class Add(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["add"]
    value: Furniture


Patch = Annotated[Move | Resize | Rotate | Recolor | Remove | Add, Field(discriminator="op")]
