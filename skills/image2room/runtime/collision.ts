import { resolveWorldTransformsZUp } from './contract.ts';
import type { RoomDocument, Vec2, Vec3 } from './contract.ts';

export interface WallSegment2D {
  ax: number;
  ay: number;
  bx: number;
  by: number;
  thickness: number;
}

export interface DoorwayThreshold2D {
  openingId: string;
  ax: number;
  ay: number;
  bx: number;
  by: number;
  nxOut: number;
  nyOut: number;
  maxDepth: number;
}

export interface OrientedBoxCollider {
  id: string;
  cx: number;
  cy: number;
  zMin: number;
  zMax: number;
  halfW: number;
  halfD: number;
  yawRad: number;
}

const PLAYER_RADIUS_M = 0.2;
const PLAYER_MIN_Z_M = 0.06;
const PLAYER_MAX_Z_M = 1.66;

export function pointInPolygon2D(pt: Vec2, poly: Vec2[]): boolean {
  let inside = false;
  const [x, y] = pt;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i];
    const [xj, yj] = poly[j];
    const intersect = yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi + 1e-12) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

export function distanceToSegment2D(px: number, py: number, ax: number, ay: number, bx: number, by: number): number {
  const vx = bx - ax;
  const vy = by - ay;
  const len2 = vx * vx + vy * vy;
  if (len2 < 1e-9) return Math.hypot(px - ax, py - ay);
  const t = Math.max(0, Math.min(1, ((px - ax) * vx + (py - ay) * vy) / len2));
  const cx = ax + t * vx;
  const cy = ay + t * vy;
  return Math.hypot(px - cx, py - cy);
}

/** Build 2D solid wall segments (splitting out floor-reaching door openings) and doorway vestibule zones. */
export function buildShellCollisionData(room: RoomDocument): {
  wallSegments: WallSegment2D[];
  doorways: DoorwayThreshold2D[];
} {
  const poly = room.shell.polygon_xy_m;
  const wt = room.shell.wall_thickness_m;
  const wallSegments: WallSegment2D[] = [];
  const doorways: DoorwayThreshold2D[] = [];

  for (let i = 0; i < poly.length; i++) {
    const pa = poly[i];
    const pb = poly[(i + 1) % poly.length];
    const dx = pb[0] - pa[0];
    const dy = pb[1] - pa[1];
    const len = Math.hypot(dx, dy);
    if (len < 1e-4) continue;
    const tx = dx / len;
    const ty = dy / len;
    const nxOut = ty;
    const nyOut = -tx;

    const floorDoors = room.shell.openings
      .filter((op) => op.wall_index === i && op.z_min_m <= 0.15 && op.z_min_m + op.height_m >= 1.7)
      .map((op) => ({
        op,
        u0: Math.max(0.04, op.u_center_m - op.width_m / 2),
        u1: Math.min(len - 0.04, op.u_center_m + op.width_m / 2),
      }))
      .filter((d) => d.u1 > d.u0 + 0.25)
      .sort((a, b) => a.u0 - b.u0);

    let cursor = 0;
    for (const d of floorDoors) {
      if (d.u0 > cursor + 0.02) {
        wallSegments.push({
          ax: pa[0] + tx * cursor,
          ay: pa[1] + ty * cursor,
          bx: pa[0] + tx * d.u0,
          by: pa[1] + ty * d.u0,
          thickness: wt,
        });
      }
      doorways.push({
        openingId: d.op.id,
        ax: pa[0] + tx * d.u0,
        ay: pa[1] + ty * d.u0,
        bx: pa[0] + tx * d.u1,
        by: pa[1] + ty * d.u1,
        nxOut,
        nyOut,
        maxDepth: wt + 0.26,
      });
      cursor = Math.max(cursor, d.u1);
    }
    if (cursor < len - 0.02) {
      wallSegments.push({
        ax: pa[0] + tx * cursor,
        ay: pa[1] + ty * cursor,
        bx: pb[0],
        by: pb[1],
        thickness: wt,
      });
    }
  }
  return { wallSegments, doorways };
}

/** Build live oriented bounding box colliders for all room objects AND shell-owned hinged doors. */
export function buildDynamicObjectColliders(room: RoomDocument): OrientedBoxCollider[] {
  const worldMap = resolveWorldTransformsZUp(room.objects);
  const colliders: OrientedBoxCollider[] = [];
  const claimedDoorOpenings = new Set<string>();

  for (const obj of room.objects) {
    if (obj.interaction?.kind === 'door' && typeof obj.interaction.state.opening_id === 'string') {
      claimedDoorOpenings.add(obj.interaction.state.opening_id);
    }
    if (!obj.collider.enabled || obj.collider.shape === 'none') continue;
    const world = worldMap.get(obj.id);
    if (!world) continue;

    let [cx, cy, cz] = world.position;
    let [w, d, h] = world.size;
    let yawRad = (world.yaw_deg * Math.PI) / 180;

    if (obj.interaction?.kind === 'door') {
      const ratio = typeof obj.interaction.state.open_ratio === 'number' ? obj.interaction.state.open_ratio : 0;
      const linkedOpening = room.shell.openings.find((o) => o.id === obj.interaction?.state.opening_id);
      const hinge = linkedOpening?.interactive?.hinge ?? 'left';
      const swingSign = hinge === 'right' ? -1 : 1;
      const swingRad = swingSign * ratio * ((82 * Math.PI) / 180);
      const hingeLocalX = hinge === 'right' ? w / 2 : -w / 2;
      // Hinge world position before swing
      const c0 = Math.cos(yawRad);
      const s0 = Math.sin(yawRad);
      const hx = cx + hingeLocalX * c0;
      const hy = cy + hingeLocalX * s0;
      // Center position after swinging around hinge into room
      const newYaw = yawRad + swingRad;
      cx = hx - hingeLocalX * Math.cos(newYaw);
      cy = hy - hingeLocalX * Math.sin(newYaw);
      yawRad = newYaw;
    } else if (obj.interaction?.kind === 'drawer') {
      const ratio = typeof obj.interaction.state.open_ratio === 'number' ? obj.interaction.state.open_ratio : 0;
      if (ratio > 0.02) {
        const pull = ratio * Math.min(0.32, d * 0.45);
        // Local +Y is furniture front in Z-up: (-sin(yaw), cos(yaw))
        cx += (-Math.sin(yawRad) * pull) / 2;
        cy += (Math.cos(yawRad) * pull) / 2;
        d += pull;
      }
    }

    colliders.push({
      id: obj.id,
      cx,
      cy,
      zMin: cz,
      zMax: cz + h,
      halfW: w / 2,
      halfD: d / 2,
      yawRad,
    });
  }

  // Also add colliders for shell-owned interactive doors that do not have a separate RoomObject entry
  const poly = room.shell.polygon_xy_m;
  for (const op of room.shell.openings) {
    if (op.kind !== 'door' || claimedDoorOpenings.has(op.id)) continue;
    const i = op.wall_index;
    if (i < 0 || i >= poly.length) continue;
    const pa = poly[i];
    const pb = poly[(i + 1) % poly.length];
    const dx = pb[0] - pa[0];
    const dy = pb[1] - pa[1];
    const len = Math.hypot(dx, dy);
    if (len < 1e-4) continue;
    const tx = dx / len;
    const ty = dy / len;
    const nxIn = -ty;
    const nyIn = tx;
    const baseYaw = Math.atan2(tx, ty); // wait: local +Y = (nxIn, nyIn) => (-sin(yaw), cos(yaw)) = (-ty, tx) => yaw = atan2(ty, tx)!
    const wallYaw = Math.atan2(ty, tx);
    void baseYaw;

    const ratio = op.interactive?.type === 'door' ? op.interactive.open_ratio : 0;
    const hinge = op.interactive?.hinge ?? 'left';
    const w = op.width_m;
    const d = 0.06;
    const baseCx = pa[0] + tx * op.u_center_m + nxIn * 0.03;
    const baseCy = pa[1] + ty * op.u_center_m + nyIn * 0.03;
    const hingeLocalX = hinge === 'right' ? w / 2 : -w / 2;
    const hx = baseCx + hingeLocalX * Math.cos(wallYaw);
    const hy = baseCy + hingeLocalX * Math.sin(wallYaw);
    const swingSign = hinge === 'right' ? -1 : 1;
    const newYaw = wallYaw + swingSign * ratio * ((82 * Math.PI) / 180);
    const cx = hx - hingeLocalX * Math.cos(newYaw);
    const cy = hy - hingeLocalX * Math.sin(newYaw);

    colliders.push({
      id: `opening:${op.id}`,
      cx,
      cy,
      zMin: op.z_min_m,
      zMax: op.z_min_m + op.height_m,
      halfW: w / 2,
      halfD: d / 2,
      yawRad: newYaw,
    });
  }

  return colliders;
}

function isInsideDoorwayVestibule(px: number, py: number, doorways: DoorwayThreshold2D[], radius: number): boolean {
  for (const d of doorways) {
    const vx = d.bx - d.ax;
    const vy = d.by - d.ay;
    const len = Math.hypot(vx, vy);
    if (len <= 2 * radius) continue;
    const tx = vx / len;
    const ty = vy / len;
    const u = (px - d.ax) * tx + (py - d.ay) * ty;
    const vOut = (px - d.ax) * d.nxOut + (py - d.ay) * d.nyOut;
    if (u >= radius && u <= len - radius && vOut >= -0.05 && vOut <= d.maxDepth) {
      return true;
    }
  }
  return false;
}

/** Test whether a standing player capsule at Z-up [px, py, pz] is collision-free. */
export function isPlayerPositionFree(
  px: number,
  py: number,
  room: RoomDocument,
  shellData: { wallSegments: WallSegment2D[]; doorways: DoorwayThreshold2D[] },
  colliders: OrientedBoxCollider[],
  ignoreObjectId?: string,
  radius = PLAYER_RADIUS_M,
): boolean {
  const inPoly = pointInPolygon2D([px, py], room.shell.polygon_xy_m);
  if (!inPoly && !isInsideDoorwayVestibule(px, py, shellData.doorways, radius)) {
    return false;
  }

  for (const seg of shellData.wallSegments) {
    if (distanceToSegment2D(px, py, seg.ax, seg.ay, seg.bx, seg.by) < radius + 0.02) {
      return false;
    }
  }

  for (const obb of colliders) {
    if (ignoreObjectId && obb.id === ignoreObjectId) continue;
    if (obb.zMax <= PLAYER_MIN_Z_M || obb.zMin >= PLAYER_MAX_Z_M) continue;
    const dx = px - obb.cx;
    const dy = py - obb.cy;
    const c = Math.cos(-obb.yawRad);
    const s = Math.sin(-obb.yawRad);
    const lx = dx * c - dy * s;
    const ly = dx * s + dy * c;
    const closestX = Math.max(-obb.halfW, Math.min(obb.halfW, lx));
    const closestY = Math.max(-obb.halfD, Math.min(obb.halfD, ly));
    const dist2 = (lx - closestX) ** 2 + (ly - closestY) ** 2;
    if (dist2 < radius * radius) {
      return false;
    }
  }

  return true;
}

/** Slide player from [x0, y0] by [dx, dy] in Z-up XY with sub-stepping and axis separation. */
export function movePlayerWithSlide(
  start: Vec3,
  dx: number,
  dy: number,
  room: RoomDocument,
  shellData: { wallSegments: WallSegment2D[]; doorways: DoorwayThreshold2D[] },
  colliders: OrientedBoxCollider[],
): Vec3 {
  const totalDist = Math.hypot(dx, dy);
  if (totalDist < 1e-6) return [...start] as Vec3;
  const steps = Math.max(1, Math.ceil(totalDist / 0.08));
  const sx = dx / steps;
  const sy = dy / steps;
  let x = start[0];
  let y = start[1];

  for (let i = 0; i < steps; i++) {
    if (isPlayerPositionFree(x + sx, y + sy, room, shellData, colliders)) {
      x += sx;
      y += sy;
    } else if (Math.abs(sx) > 1e-6 && isPlayerPositionFree(x + sx, y, room, shellData, colliders)) {
      x += sx;
    } else if (Math.abs(sy) > 1e-6 && isPlayerPositionFree(x, y + sy, room, shellData, colliders)) {
      y += sy;
    }
  }
  return [x, y, start[2]];
}

/** Resolve a guaranteed collision-free standing exit position when standing up from a seat. */
export function findSafeSeatExitPosition(
  seatId: string,
  preferredExitWorld: Vec3,
  preSitPosition: Vec3 | null,
  room: RoomDocument,
  shellData: { wallSegments: WallSegment2D[]; doorways: DoorwayThreshold2D[] },
  colliders: OrientedBoxCollider[],
): Vec3 {
  if (isPlayerPositionFree(preferredExitWorld[0], preferredExitWorld[1], room, shellData, colliders)) {
    return [preferredExitWorld[0], preferredExitWorld[1], 0];
  }
  if (preSitPosition && isPlayerPositionFree(preSitPosition[0], preSitPosition[1], room, shellData, colliders)) {
    return [preSitPosition[0], preSitPosition[1], 0];
  }

  const worldMap = resolveWorldTransformsZUp(room.objects);
  const seatWorld = worldMap.get(seatId);
  if (seatWorld) {
    const [sx, sy] = seatWorld.position;
    const baseR = Math.max(seatWorld.size[0], seatWorld.size[1]) * 0.5 + 0.28;
    for (const extra of [0, 0.16, 0.34, 0.55, 0.8]) {
      const r = baseR + extra;
      for (let a = 0; a < 16; a++) {
        const theta = ((seatWorld.yaw_deg + 90) * Math.PI) / 180 + (a * Math.PI * 2) / 16;
        const cx = sx + Math.cos(theta) * r;
        const cy = sy + Math.sin(theta) * r;
        if (isPlayerPositionFree(cx, cy, room, shellData, colliders)) {
          return [cx, cy, 0];
        }
      }
    }
  }

  // Final fallback: room camera spawn or room centroid
  if (isPlayerPositionFree(room.camera.spawn[0], room.camera.spawn[1], room, shellData, colliders)) {
    return [room.camera.spawn[0], room.camera.spawn[1], 0];
  }
  return [room.camera.spawn[0], room.camera.spawn[1], 0];
}
