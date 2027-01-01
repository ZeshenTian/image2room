import type { RoomObject, Vec3 } from './types.ts';

/**
 * Canonical coordinate transforms between Image2Room Z-up (metres, right-handed Z-up, bottom-center pivot)
 * and Three.js / glTF Y-up (metres, right-handed Y-up, bottom-center pivot).
 *
 * Mapping:
 *   Three.js (X, Y, Z) = (x, z, -y)
 *   Z-up     (x, y, z) = (X, -Z, Y)
 * Determinant is +1 (pure -90 deg rotation around X), matching Blender's glTF exporter.
 *
 * Yaw convention:
 *   yaw_deg is counter-clockwise around +Z in Z-up, which maps identically to CCW around +Y in Three.js.
 *   Local +Y in Z-up is furniture front (matches layout_solver.py inward wall normal).
 *   In Three.js that maps to local -Z; meshes authored with +Z front (e.g. apps/studio/furniture/index.ts)
 *   apply FURNITURE_PLUS_Z_FRONT_OFFSET_RAD = Math.PI inside the mesh child only, keeping group.rotation.y canonical.
 */

export const FURNITURE_PLUS_Z_FRONT_OFFSET_RAD = Math.PI;

export function normalizeYawDeg(deg: number): number {
  let d = deg % 360;
  if (d > 180) d -= 360;
  if (d <= -180) d += 360;
  return Object.is(d, -0) ? 0 : d;
}

export function zUpToThree(v: Vec3): Vec3 {
  return [v[0], v[2], -v[1]];
}

export function threeToZUp(v: Vec3): Vec3 {
  return [v[0], -v[2], v[1]];
}

export function zUpSizeToThree(size: Vec3): Vec3 {
  return [size[0], size[2], size[1]];
}

export function threeSizeToZUp(size: Vec3): Vec3 {
  return [size[0], size[2], size[1]];
}

export function zUpYawDegToThreeRad(yawDeg: number): number {
  return (yawDeg * Math.PI) / 180;
}

export function threeRadToZUpYawDeg(rad: number): number {
  return normalizeYawDeg((rad * 180) / Math.PI);
}

/**
 * Compute world-space bottom-center position and accumulated world yaw (in Z-up)
 * for every object in a room, supporting arbitrary parent hierarchies.
 */
export function resolveWorldTransformsZUp(
  objects: RoomObject[],
): Map<string, { position: Vec3; yaw_deg: number; size: Vec3 }> {
  const byId = new Map<string, RoomObject>();
  for (const obj of objects) byId.set(obj.id, obj);

  const memo = new Map<string, { position: Vec3; yaw_deg: number; size: Vec3 }>();
  const visiting = new Set<string>();

  function resolve(obj: RoomObject): { position: Vec3; yaw_deg: number; size: Vec3 } {
    const cached = memo.get(obj.id);
    if (cached) return cached;
    if (visiting.has(obj.id)) {
      throw new Error(`Cycle detected in object parent chain at ${obj.id}`);
    }
    visiting.add(obj.id);
    let result: { position: Vec3; yaw_deg: number; size: Vec3 };
    if (!obj.parent) {
      result = {
        position: [obj.position[0], obj.position[1], obj.position[2]],
        yaw_deg: normalizeYawDeg(obj.yaw_deg),
        size: [obj.size[0], obj.size[1], obj.size[2]],
      };
    } else {
      const parentObj = byId.get(obj.parent);
      if (!parentObj) {
        throw new Error(`Missing parent ${obj.parent} referenced by ${obj.id}`);
      }
      const p = resolve(parentObj);
      const rad = (p.yaw_deg * Math.PI) / 180;
      const c = Math.cos(rad);
      const s = Math.sin(rad);
      const lx = obj.position[0];
      const ly = obj.position[1];
      const lz = obj.position[2];
      const wx = p.position[0] + lx * c - ly * s;
      const wy = p.position[1] + lx * s + ly * c;
      const wz = p.position[2] + lz;
      result = {
        position: [wx, wy, wz],
        yaw_deg: normalizeYawDeg(p.yaw_deg + obj.yaw_deg),
        size: [obj.size[0], obj.size[1], obj.size[2]],
      };
    }
    visiting.delete(obj.id);
    memo.set(obj.id, result);
    return result;
  }

  for (const obj of objects) resolve(obj);
  return memo;
}

/**
 * Resolve world transforms in Three.js Y-up space using Three-side matrix math
 * so tests can verify exact roundtrip agreement against Z-up hierarchy math.
 */
export function resolveWorldTransformsThree(
  objects: RoomObject[],
): Map<string, { position: Vec3; yaw_rad: number; size: Vec3 }> {
  const byId = new Map<string, RoomObject>();
  for (const obj of objects) byId.set(obj.id, obj);

  const memo = new Map<string, { position: Vec3; yaw_rad: number; size: Vec3 }>();
  function resolve(obj: RoomObject): { position: Vec3; yaw_rad: number; size: Vec3 } {
    const cached = memo.get(obj.id);
    if (cached) return cached;
    const localPos = zUpToThree(obj.position);
    const localYaw = zUpYawDegToThreeRad(obj.yaw_deg);
    const size = zUpSizeToThree(obj.size);
    if (!obj.parent) {
      const res = { position: localPos, yaw_rad: localYaw, size };
      memo.set(obj.id, res);
      return res;
    }
    const p = resolve(byId.get(obj.parent)!);
    // Rotation around +Y by theta: x' = x*cos + z*sin, z' = -x*sin + z*cos
    const c = Math.cos(p.yaw_rad);
    const s = Math.sin(p.yaw_rad);
    const wx = p.position[0] + localPos[0] * c + localPos[2] * s;
    const wy = p.position[1] + localPos[1];
    const wz = p.position[2] - localPos[0] * s + localPos[2] * c;
    const res = { position: [wx, wy, wz] as Vec3, yaw_rad: p.yaw_rad + localYaw, size };
    memo.set(obj.id, res);
    return res;
  }

  for (const obj of objects) resolve(obj);
  return memo;
}
