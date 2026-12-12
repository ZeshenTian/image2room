export type Vec3 = [number, number, number];
export interface Furniture {
  id: string;
  category: string;
  position_world_m: Vec3;
  dims_local_m: Vec3;
  yaw_deg: number;
  [key: string]: unknown;
}
export interface Scene {
  schema_version: "scene_spec.v1";
  room_layout: { polygon_xy_m: [number, number][]; bounds: Record<string, number> };
  camera: Record<string, unknown>;
  surfaces: Record<string, unknown>;
  furniture: Furniture[];
}
export type ScenePatchOp =
  | { op: "move" | "resize"; id: string; value: Vec3 }
  | { op: "rotate"; id: string; value: number }
  | { op: "recolor"; id: string; value: string }
  | { op: "remove"; id: string }
  | { op: "add"; value: Furniture };
