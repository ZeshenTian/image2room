import { cloneRoom, resolveWorldTransformsZUp } from '../contract/index.ts';
import type {
  DiagnosticIssue,
  RoomDocument,
  RoomObject,
  RoomOpening,
  Vec2,
} from '../contract/types.ts';

interface WallSeg {
  index: number;
  label: string;
  ax: number;
  ay: number;
  bx: number;
  by: number;
  tx: number;
  ty: number;
  nx: number;
  ny: number;
  length: number;
}

function buildWallSegments(room: RoomDocument): WallSeg[] {
  const poly = room.shell.polygon_xy_m;
  const segs: WallSeg[] = [];
  for (let i = 0; i < poly.length; i++) {
    const [ax, ay] = poly[i];
    const [bx, by] = poly[(i + 1) % poly.length];
    const dx = bx - ax;
    const dy = by - ay;
    const length = Math.hypot(dx, dy);
    if (length < 1e-4) continue;
    const tx = dx / length;
    const ty = dy / length;
    // CCW polygon => inward normal is (-ty, tx)
    const nx = -ty;
    const ny = tx;
    const wall = room.shell.walls.find((w) => w.index === i);
    segs.push({ index: i, label: wall?.label ?? `wall_${i}`, ax, ay, bx, by, tx, ty, nx, ny, length });
  }
  return segs;
}

function pointInPoly(x: number, y: number, poly: Vec2[]): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i];
    const [xj, yj] = poly[j];
    const intersect = (yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi || 1e-12) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

function distToSeg(px: number, py: number, s: WallSeg): { dist: number; u: number; signedV: number; cx: number; cy: number } {
  const rx = px - s.ax;
  const ry = py - s.ay;
  const uRaw = rx * s.tx + ry * s.ty;
  const u = Math.max(0, Math.min(s.length, uRaw));
  const cx = s.ax + u * s.tx;
  const cy = s.ay + u * s.ty;
  const signedV = rx * s.nx + ry * s.ny;
  return { dist: Math.hypot(px - cx, py - cy), u, signedV, cx, cy };
}

function obbCornersXY(cx: number, cy: number, w: number, d: number, yawDeg: number): Vec2[] {
  const hw = w / 2;
  const hd = d / 2;
  const rad = (yawDeg * Math.PI) / 180;
  const c = Math.cos(rad);
  const s = Math.sin(rad);
  return [
    [cx - hw * c + hd * s, cy - hw * s - hd * c],
    [cx + hw * c + hd * s, cy + hw * s - hd * c],
    [cx + hw * c - hd * s, cy + hw * s + hd * c],
    [cx - hw * c - hd * s, cy - hw * s + hd * c],
  ];
}

function worldHalfExtentsXY(w: number, d: number, yawDeg: number): [number, number] {
  const rad = (yawDeg * Math.PI) / 180;
  const c = Math.abs(Math.cos(rad));
  const s = Math.abs(Math.sin(rad));
  return [0.5 * (w * c + d * s), 0.5 * (w * s + d * c)];
}

function isFloorSolid(obj: RoomObject): boolean {
  if (obj.parent) return false;
  if (obj.support === 'wall' || obj.support === 'ceiling') return false;
  if (obj.category === 'rug' || obj.category === 'curtain' || obj.category === 'wall_art' || obj.category === 'door') return false;
  return obj.collider.enabled && obj.size[2] > 0.12;
}

function doorwayZones(room: RoomDocument, segs: WallSeg[]): Array<{ opening: RoomOpening; seg: WallSeg; u0: number; u1: number; clearDepth: number }> {
  const zones: Array<{ opening: RoomOpening; seg: WallSeg; u0: number; u1: number; clearDepth: number }> = [];
  for (const op of room.shell.openings) {
    if (op.kind !== 'door' && op.kind !== 'balcony_door') continue;
    const seg = segs.find((s) => s.index === op.wall_index);
    if (!seg) continue;
    const half = op.width_m / 2 + 0.08;
    zones.push({
      opening: op,
      seg,
      u0: op.u_center_m - half,
      u1: op.u_center_m + half,
      clearDepth: op.kind === 'balcony_door' ? 0.55 : 0.85,
    });
  }
  return zones;
}

function clampInsideRoom(obj: RoomObject, poly: Vec2[], segs: WallSeg[], wallGap = 0.02): boolean {
  if (obj.parent || obj.support === 'wall') return false;
  let moved = false;
  for (let iter = 0; iter < 6; iter++) {
    let iterMoved = false;
    if (!pointInPoly(obj.position[0], obj.position[1], poly)) {
      let best = segs[0];
      let bestD = Infinity;
      let bestC: [number, number] = [0, 0];
      for (const s of segs) {
        const res = distToSeg(obj.position[0], obj.position[1], s);
        if (res.dist < bestD) {
          bestD = res.dist;
          best = s;
          bestC = [res.cx, res.cy];
        }
      }
      const [hx, hy] = worldHalfExtentsXY(obj.size[0], obj.size[1], obj.yaw_deg);
      const inset = wallGap + Math.min(hx, hy) + 0.04;
      obj.position[0] = +(bestC[0] + best.nx * inset).toFixed(4);
      obj.position[1] = +(bestC[1] + best.ny * inset).toFixed(4);
      moved = iterMoved = true;
    }
    const corners = obbCornersXY(obj.position[0], obj.position[1], obj.size[0], obj.size[1], obj.yaw_deg);
    for (const [cx, cy] of corners) {
      for (const s of segs) {
        const signedV = (cx - s.ax) * s.nx + (cy - s.ay) * s.ny;
        if (signedV < wallGap) {
          const push = wallGap - signedV;
          obj.position[0] = +(obj.position[0] + s.nx * push).toFixed(4);
          obj.position[1] = +(obj.position[1] + s.ny * push).toFixed(4);
          moved = iterMoved = true;
          break;
        }
      }
      if (iterMoved) break;
    }
    if (!iterMoved) break;
  }
  return moved;
}

export interface WalkabilityReport {
  ok: boolean;
  walkable_area_m2: number;
  reachable_targets: Record<string, boolean>;
  unreachable_targets: string[];
  spawn_valid: boolean;
}

export function computeWalkability(room: RoomDocument, segs: WallSeg[], capsuleRadius = 0.24, gridStep = 0.08): WalkabilityReport {
  const poly = room.shell.polygon_xy_m;
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const [x, y] of poly) {
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  }
  const nx = Math.max(2, Math.floor((maxX - minX) / gridStep) + 1);
  const ny = Math.max(2, Math.floor((maxY - minY) / gridStep) + 1);
  const world = resolveWorldTransformsZUp(room.objects);
  const obstacles = room.objects
    .filter((o) => isFloorSolid(o))
    .map((o) => {
      const w = world.get(o.id)!;
      const [hx, hy] = worldHalfExtentsXY(o.size[0], o.size[1], w.yaw_deg);
      return { id: o.id, x0: w.position[0] - hx, x1: w.position[0] + hx, y0: w.position[1] - hy, y1: w.position[1] + hy };
    });

  const standable = new Uint8Array(nx * ny);
  const idx = (ix: number, iy: number) => ix * ny + iy;
  for (let ix = 0; ix < nx; ix++) {
    const x = minX + ix * gridStep;
    for (let iy = 0; iy < ny; iy++) {
      const y = minY + iy * gridStep;
      if (!pointInPoly(x, y, poly)) continue;
      let blocked = false;
      for (const s of segs) {
        if (distToSeg(x, y, s).dist < capsuleRadius) {
          blocked = true;
          break;
        }
      }
      if (blocked) continue;
      for (const ob of obstacles) {
        const cx = Math.max(ob.x0, Math.min(x, ob.x1));
        const cy = Math.max(ob.y0, Math.min(y, ob.y1));
        if ((x - cx) ** 2 + (y - cy) ** 2 < capsuleRadius ** 2) {
          blocked = true;
          break;
        }
      }
      if (!blocked) standable[idx(ix, iy)] = 1;
    }
  }

  const sx = Math.round((room.camera.spawn[0] - minX) / gridStep);
  const sy = Math.round((room.camera.spawn[1] - minY) / gridStep);
  let seed: [number, number] | null = null;
  let spawnValid = false;
  if (sx >= 0 && sx < nx && sy >= 0 && sy < ny && standable[idx(sx, sy)]) {
    seed = [sx, sy];
    spawnValid = true;
  } else {
    // Try small neighborhood around spawn (within 0.25m)
    for (let r = 1; r <= 3 && !seed; r++) {
      for (let dx = -r; dx <= r && !seed; dx++) {
        for (let dy = -r; dy <= r && !seed; dy++) {
          const ix = sx + dx;
          const iy = sy + dy;
          if (ix >= 0 && ix < nx && iy >= 0 && iy < ny && standable[idx(ix, iy)]) {
            seed = [ix, iy];
            spawnValid = r <= 2;
          }
        }
      }
    }
  }

  const visited = new Uint8Array(nx * ny);
  let visitedCount = 0;
  if (seed) {
    const q: Array<[number, number]> = [seed];
    visited[idx(seed[0], seed[1])] = 1;
    let head = 0;
    while (head < q.length) {
      const [cx, cy] = q[head++];
      visitedCount++;
      for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
        const jx = cx + dx;
        const jy = cy + dy;
        if (jx >= 0 && jx < nx && jy >= 0 && jy < ny && standable[idx(jx, jy)] && !visited[idx(jx, jy)]) {
          visited[idx(jx, jy)] = 1;
          q.push([jx, jy]);
        }
      }
    }
  }

  const walkableArea = +(visitedCount * gridStep * gridStep).toFixed(3);
  const reachableTargets: Record<string, boolean> = {};
  const unreachableTargets: string[] = [];

  function isNearReachable(tx: number, ty: number, reachRadius: number): boolean {
    const rCells = Math.ceil(reachRadius / gridStep);
    const cx = Math.round((tx - minX) / gridStep);
    const cy = Math.round((ty - minY) / gridStep);
    for (let dx = -rCells; dx <= rCells; dx++) {
      for (let dy = -rCells; dy <= rCells; dy++) {
        const ix = cx + dx;
        const iy = cy + dy;
        if (ix >= 0 && ix < nx && iy >= 0 && iy < ny && visited[idx(ix, iy)]) {
          const wx = minX + ix * gridStep;
          const wy = minY + iy * gridStep;
          if (Math.hypot(wx - tx, wy - ty) <= reachRadius) return true;
        }
      }
    }
    return false;
  }

  // Check reachability of windows and key interactive/seating objects
  for (const op of room.shell.openings) {
    const seg = segs.find((s) => s.index === op.wall_index);
    if (!seg) continue;
    const tx = seg.ax + op.u_center_m * seg.tx + seg.nx * 0.55;
    const ty = seg.ay + op.u_center_m * seg.ty + seg.ny * 0.55;
    const ok = isNearReachable(tx, ty, 0.75);
    reachableTargets[op.id] = ok;
    if (!ok) unreachableTargets.push(op.id);
  }
  for (const obj of room.objects) {
    if (obj.parent) continue;
    if (!['sofa', 'desk', 'table', 'bar_counter', 'bed'].includes(obj.category)) continue;
    const w = world.get(obj.id)!;
    const [hx, hy] = worldHalfExtentsXY(obj.size[0], obj.size[1], w.yaw_deg);
    const reach = Math.max(hx, hy) + 0.65;
    const ok = isNearReachable(w.position[0], w.position[1], reach);
    reachableTargets[obj.id] = ok;
    if (!ok) unreachableTargets.push(obj.id);
  }

  return {
    ok: spawnValid && walkableArea >= 1.5 && unreachableTargets.length === 0,
    walkable_area_m2: walkableArea,
    reachable_targets: reachableTargets,
    unreachable_targets: unreachableTargets,
    spawn_valid: spawnValid,
  };
}

export interface RoomCheckReport {
  ok: boolean;
  hard_failures: DiagnosticIssue[];
  warnings: DiagnosticIssue[];
  unknowns: DiagnosticIssue[];
  walkability: WalkabilityReport;
}

export function checkRoom(room: RoomDocument): RoomCheckReport {
  const hard: DiagnosticIssue[] = [];
  const warnings: DiagnosticIssue[] = [];
  const unknowns: DiagnosticIssue[] = [];
  const poly = room.shell.polygon_xy_m;
  const segs = buildWallSegments(room);
  const world = resolveWorldTransformsZUp(room.objects);
  const byId = new Map(room.objects.map((o) => [o.id, o]));
  let issueSeq = 1;
  const nextId = (prefix: string) => `${prefix}_${issueSeq++}`;

  // 1. Boundary & support checks
  for (const obj of room.objects) {
    const w = world.get(obj.id)!;
    if (obj.support === 'floor' && Math.abs(w.position[2]) > 0.03) {
      hard.push({
        id: nextId('float'),
        code: 'FLOATING_OBJECT',
        severity: 'hard',
        message: `Floor-supported object "${obj.id}" is at z=${w.position[2].toFixed(3)}m instead of 0.0m`,
        object_ids: [obj.id],
        suggested_action: `Snap ${obj.id} z to 0.0m`,
        certainty: 0.99,
      });
    }
    if (obj.support === 'parent' && obj.parent) {
      const parentObj = byId.get(obj.parent);
      if (!parentObj) {
        hard.push({
          id: nextId('support'),
          code: 'MISSING_SUPPORT',
          severity: 'hard',
          message: `Object "${obj.id}" references missing parent "${obj.parent}"`,
          object_ids: [obj.id],
          suggested_action: `Attach ${obj.id} to an existing support or place on floor`,
          certainty: 1.0,
        });
      } else {
        const expectedZ = parentObj.size[2];
        const minSurfaceZ = Math.min(0.35, expectedZ * 0.4);
        if (obj.position[2] < minSurfaceZ - 0.05 || obj.position[2] > expectedZ + 0.08) {
          hard.push({
            id: nextId('parent_z'),
            code: 'FLOATING_ON_PARENT',
            severity: 'hard',
            message: `Child "${obj.id}" local z=${obj.position[2].toFixed(2)}m is outside parent "${parentObj.id}" support height ${expectedZ.toFixed(2)}m`,
            object_ids: [obj.id, parentObj.id],
            suggested_action: `Seat ${obj.id} on parent top at z=${expectedZ.toFixed(2)}m`,
            certainty: 0.92,
          });
        }
      }
    }
    if (obj.support === 'free' && w.position[2] > 0.05 && obj.category !== 'lamp' && obj.category !== 'wall_art') {
      unknowns.push({
        id: nextId('free'),
        code: 'UNSUPPORTED_FREE_OBJECT',
        severity: 'unknown',
        message: `Object "${obj.id}" uses free support at z=${w.position[2].toFixed(2)}m; verify whether suspended or needs floor support`,
        object_ids: [obj.id],
        certainty: 0.6,
      });
    }

    if (!obj.parent && obj.support !== 'wall') {
      const corners = obbCornersXY(w.position[0], w.position[1], obj.size[0], obj.size[1], w.yaw_deg);
      const outside = corners.some(([cx, cy]) => !pointInPoly(cx, cy, poly));
      if (outside) {
        hard.push({
          id: nextId('bounds'),
          code: 'OUT_OF_BOUNDS',
          severity: 'hard',
          message: `Object "${obj.id}" extends outside the room polygon boundary`,
          object_ids: [obj.id],
          suggested_action: `Clamp ${obj.id} inward inside room walls`,
          certainty: 0.99,
        });
      }
    }
  }

  // 2. Doorway blockage check
  const doors = doorwayZones(room, segs);
  for (const dz of doors) {
    for (const obj of room.objects) {
      if (!isFloorSolid(obj)) continue;
      const w = world.get(obj.id)!;
      const corners = [...obbCornersXY(w.position[0], w.position[1], obj.size[0], obj.size[1], w.yaw_deg), [w.position[0], w.position[1]] as Vec2];
      const us = corners.map(([cx, cy]) => (cx - dz.seg.ax) * dz.seg.tx + (cy - dz.seg.ay) * dz.seg.ty);
      const vs = corners.map(([cx, cy]) => (cx - dz.seg.ax) * dz.seg.nx + (cy - dz.seg.ay) * dz.seg.ny);
      const ou = Math.min(Math.max(...us), dz.u1) - Math.max(Math.min(...us), dz.u0);
      const ov = Math.min(Math.max(...vs), dz.clearDepth) - Math.max(Math.min(...vs), 0);
      if (ou > 0.02 && ov > 0.02) {
        hard.push({
          id: nextId('door'),
          code: 'BLOCKED_DOORWAY',
          severity: 'hard',
          message: `Object "${obj.id}" blocks doorway "${dz.opening.id}" clearance zone (${dz.clearDepth}m)`,
          object_ids: [obj.id],
          suggested_action: `Slide ${obj.id} clear of doorway "${dz.opening.id}"`,
          certainty: 0.98,
        });
      }
    }
  }

  // 3. Floor solid object overlaps
  const solids = room.objects.filter((o) => isFloorSolid(o));
  for (let i = 0; i < solids.length; i++) {
    for (let j = i + 1; j < solids.length; j++) {
      const a = solids[i];
      const b = solids[j];
      const wa = world.get(a.id)!;
      const wb = world.get(b.id)!;
      const [ahx, ahy] = worldHalfExtentsXY(a.size[0], a.size[1], wa.yaw_deg);
      const [bhx, bhy] = worldHalfExtentsXY(b.size[0], b.size[1], wb.yaw_deg);
      const ox = Math.min(wa.position[0] + ahx, wb.position[0] + bhx) - Math.max(wa.position[0] - ahx, wb.position[0] - bhx);
      const oy = Math.min(wa.position[1] + ahy, wb.position[1] + bhy) - Math.max(wa.position[1] - ahy, wb.position[1] - bhy);
      // Allow chairs to tuck slightly (up to 0.12m) under tables/desks
      const chairUnderTable =
        (a.category === 'chair' && (b.category === 'table' || b.category === 'desk')) ||
        (b.category === 'chair' && (a.category === 'table' || a.category === 'desk'));
      const tol = chairUnderTable ? 0.14 : 0.02;
      if (ox > tol && oy > tol) {
        hard.push({
          id: nextId('overlap'),
          code: 'OBJECT_OVERLAP',
          severity: 'hard',
          message: `Objects "${a.id}" and "${b.id}" overlap on floor by ${(Math.min(ox, oy) * 100).toFixed(1)} cm`,
          object_ids: [a.id, b.id],
          suggested_action: `Separate ${a.locked ? b.id : a.id} away from ${a.locked ? a.id : b.id}`,
          certainty: 0.95,
        });
      }
    }
  }

  // 4. Chair orientation check (detect backward chair facing away from paired desk/table)
  const desksTables = room.objects.filter((o) => o.category === 'desk' || o.category === 'table');
  for (const chair of room.objects) {
    if (chair.category !== 'chair') continue;
    const wc = world.get(chair.id)!;
    let nearest: RoomObject | null = null;
    let bestDist = 1.25;
    for (const dt of desksTables) {
      const wd = world.get(dt.id)!;
      const d = Math.hypot(wd.position[0] - wc.position[0], wd.position[1] - wc.position[1]);
      if (d < bestDist) {
        bestDist = d;
        nearest = dt;
      }
    }
    if (nearest) {
      const wd = world.get(nearest.id)!;
      const toTableX = wd.position[0] - wc.position[0];
      const toTableY = wd.position[1] - wc.position[1];
      const len = Math.hypot(toTableX, toTableY) || 1;
      // Local +Y is front: rotated by yaw_deg gives (-sin(yaw), cos(yaw))
      const rad = (wc.yaw_deg * Math.PI) / 180;
      const fx = -Math.sin(rad);
      const fy = Math.cos(rad);
      const dot = (fx * toTableX + fy * toTableY) / len;
      if (dot < -0.3) {
        warnings.push({
          id: nextId('chair_dir'),
          code: 'CHAIR_FACING_AWAY',
          severity: 'warning',
          message: `Chair "${chair.id}" faces away from nearby ${nearest.category} "${nearest.id}" (dot=${dot.toFixed(2)})`,
          object_ids: [chair.id, nearest.id],
          suggested_action: `Rotate ${chair.id} to face ${nearest.id}`,
          certainty: 0.88,
        });
      }
    }
  }

  // 5. Walkability & reachability check
  const walkability = computeWalkability(room, segs);
  if (!walkability.spawn_valid) {
    hard.push({
      id: nextId('spawn'),
      code: 'TRAPPED_AT_SPAWN',
      severity: 'hard',
      message: `Camera spawn [${room.camera.spawn.join(', ')}] is blocked by wall or furniture`,
      object_ids: [],
      suggested_action: 'Relocate spawn point to largest open floor cell',
      certainty: 0.99,
    });
  }
  if (walkability.walkable_area_m2 < 1.5) {
    hard.push({
      id: nextId('narrow'),
      code: 'NARROW_SPACE',
      severity: 'hard',
      message: `Walkable floor area is only ${walkability.walkable_area_m2} m^2 (< 1.5 m^2 minimum)`,
      object_ids: [],
      suggested_action: 'Compact or reposition non-locked furniture to widen walking aisle',
      certainty: 0.96,
    });
  }
  for (const targetId of walkability.unreachable_targets) {
    hard.push({
      id: nextId('reach'),
      code: 'UNREACHABLE_TARGET',
      severity: 'hard',
      message: `Target "${targetId}" cannot be reached along a walkable path from spawn`,
      object_ids: [targetId],
      suggested_action: `Clear walking path from spawn to ${targetId}`,
      certainty: 0.93,
    });
  }

  // 6. Placeholder assets & room unknowns
  for (const obj of room.objects) {
    if (obj.asset.kind === 'placeholder') {
      warnings.push({
        id: nextId('placeholder'),
        code: 'PLACEHOLDER_ASSET',
        severity: 'warning',
        message: `Object "${obj.id}" uses a replaceable local placeholder (${obj.asset.fallback_reason || 'external asset unavailable'})`,
        object_ids: [obj.id],
        suggested_action: `Replace ${obj.id} with a local GLB or opt-in provider asset when ready`,
        certainty: 1.0,
      });
    }
  }
  for (const u of room.intent.unknowns) {
    unknowns.push({
      id: nextId('unknown_zone'),
      code: 'INFERRED_ZONE',
      severity: 'unknown',
      message: `${u.zone}: ${u.description} (${u.strategy})`,
      object_ids: [],
      certainty: 0.7,
    });
  }

  return {
    ok: hard.length === 0,
    hard_failures: hard,
    warnings,
    unknowns,
    walkability,
  };
}

/**
 * Deterministic spatial constraint solver:
 * Priority: Boundary -> Support -> Doorway clearance -> Collision separation -> Chair facing -> Spawn/Reachability.
 * NEVER silently deletes locked objects!
 */
export function solveRoomLayout(inputRoom: RoomDocument): { room: RoomDocument; actions: string[]; report: RoomCheckReport } {
  const room = cloneRoom(inputRoom);
  const actions: string[] = [];
  const poly = room.shell.polygon_xy_m;
  const segs = buildWallSegments(room);
  const byId = new Map(room.objects.map((o) => [o.id, o]));

  // Step 1: Apply semantic relations (against, facing, on)
  for (const rel of room.intent.relations) {
    const subj = byId.get(rel.subject);
    if (!subj) continue;
    if (rel.predicate === 'against' && rel.wall) {
      const seg = segs.find((s) => s.label === rel.wall);
      if (seg) {
        const yaw = +((Math.atan2(-seg.nx, seg.ny) * 180) / Math.PI).toFixed(2);
        const proj = distToSeg(subj.position[0], subj.position[1], seg);
        const halfW = subj.size[0] / 2;
        const halfD = subj.size[1] / 2;
        const u = Math.max(halfW + 0.03, Math.min(seg.length - halfW - 0.03, proj.u));
        const v = halfD + 0.025;
        subj.position[0] = +(seg.ax + u * seg.tx + v * seg.nx).toFixed(4);
        subj.position[1] = +(seg.ay + u * seg.ty + v * seg.ny).toFixed(4);
        subj.yaw_deg = yaw;
        actions.push(`relation:against:${subj.id}->${rel.wall}`);
      }
    } else if (rel.predicate === 'on') {
      const target = byId.get(rel.target);
      if (target) {
        subj.parent = target.id;
        subj.support = 'parent';
        if (subj.position[2] < 0.25 || subj.position[2] > target.size[2] + 0.05) {
          subj.position[2] = target.category === 'sofa' ? +(target.size[2] * 0.5).toFixed(3) : target.size[2];
        }
        actions.push(`relation:on:${subj.id}->${target.id}`);
      }
    } else if (rel.predicate === 'facing') {
      const target = byId.get(rel.target);
      if (target && !subj.parent && !target.parent) {
        const dx = target.position[0] - subj.position[0];
        const dy = target.position[1] - subj.position[1];
        subj.yaw_deg = +((Math.atan2(-dx, dy) * 180) / Math.PI).toFixed(2);
        actions.push(`relation:facing:${subj.id}->${target.id}`);
      }
    }
  }

  // Step 2: Grounding & support repair
  for (const obj of room.objects) {
    if (obj.support === 'floor' && Math.abs(obj.position[2]) > 0.01) {
      obj.position[2] = 0;
      actions.push(`ground:${obj.id}`);
    } else if (obj.support === 'parent' && obj.parent) {
      const p = byId.get(obj.parent);
      if (p) {
        const minZ = Math.min(0.35, p.size[2] * 0.4);
        if (obj.position[2] < minZ - 0.03 || obj.position[2] > p.size[2] + 0.05) {
          obj.position[2] = p.category === 'sofa' ? +(p.size[2] * 0.5).toFixed(3) : p.size[2];
          actions.push(`seat_on_parent:${obj.id}->${p.id}`);
        }
      }
    }
    if (clampInsideRoom(obj, poly, segs, 0.02)) {
      actions.push(`clamp_bounds:${obj.id}`);
    }
  }

  // Steps 3 & 4: Convergent doorway clearance (0.85m) + floor collision separation
  const doors = doorwayZones(room, segs);
  const solids = room.objects.filter((o) => isFloorSolid(o));

  for (let outer = 0; outer < 4; outer++) {
    let changedOuter = false;

    for (const dz of doors) {
      for (const obj of solids) {
        const corners = [...obbCornersXY(obj.position[0], obj.position[1], obj.size[0], obj.size[1], obj.yaw_deg), [obj.position[0], obj.position[1]] as Vec2];
        const us = corners.map(([cx, cy]) => (cx - dz.seg.ax) * dz.seg.tx + (cy - dz.seg.ay) * dz.seg.ty);
        const vs = corners.map(([cx, cy]) => (cx - dz.seg.ax) * dz.seg.nx + (cy - dz.seg.ay) * dz.seg.ny);
        const ou = Math.min(Math.max(...us), dz.u1) - Math.max(Math.min(...us), dz.u0);
        const ov = Math.min(Math.max(...vs), dz.clearDepth) - Math.max(Math.min(...vs), 0);
        if (ou > 0.01 && ov > 0.01) {
          const uCenter = (obj.position[0] - dz.seg.ax) * dz.seg.tx + (obj.position[1] - dz.seg.ay) * dz.seg.ty;
          const zMid = 0.5 * (dz.u0 + dz.u1);
          if (outer === 0 && ou <= ov * 1.1) {
            const shift = uCenter >= zMid ? ou + 0.06 : -(ou + 0.06);
            obj.position[0] = +(obj.position[0] + shift * dz.seg.tx).toFixed(4);
            obj.position[1] = +(obj.position[1] + shift * dz.seg.ty).toFixed(4);
          } else {
            const shift = ov + 0.08;
            obj.position[0] = +(obj.position[0] + shift * dz.seg.nx).toFixed(4);
            obj.position[1] = +(obj.position[1] + shift * dz.seg.ny).toFixed(4);
          }
          clampInsideRoom(obj, poly, segs, 0.02);
          actions.push(`door_clear:${obj.id}`);
          changedOuter = true;
        }
      }
    }

    for (let pass = 0; pass < 20; pass++) {
      let movedAny = false;
      for (let i = 0; i < solids.length; i++) {
        for (let j = i + 1; j < solids.length; j++) {
          const a = solids[i];
          const b = solids[j];
          const [ahx, ahy] = worldHalfExtentsXY(a.size[0], a.size[1], a.yaw_deg);
          const [bhx, bhy] = worldHalfExtentsXY(b.size[0], b.size[1], b.yaw_deg);
          const chairUnderTable =
            (a.category === 'chair' && (b.category === 'table' || b.category === 'desk')) ||
            (b.category === 'chair' && (a.category === 'table' || a.category === 'desk'));
          const gap = chairUnderTable ? -0.05 : 0.03;
          const ox = Math.min(a.position[0] + ahx, b.position[0] + bhx) - Math.max(a.position[0] - ahx, b.position[0] - bhx) + gap;
          const oy = Math.min(a.position[1] + ahy, b.position[1] + bhy) - Math.max(a.position[1] - ahy, b.position[1] - bhy) + gap;
          if (ox > 0.005 && oy > 0.005) {
            const mover = a.locked && !b.locked ? b : b.locked && !a.locked ? a : b;
            const anchor = mover === a ? b : a;
            if (ox < oy) {
              const dir = mover.position[0] >= anchor.position[0] ? 1 : -1;
              mover.position[0] = +(mover.position[0] + dir * (ox + 0.01)).toFixed(4);
            } else {
              const dir = mover.position[1] >= anchor.position[1] ? 1 : -1;
              mover.position[1] = +(mover.position[1] + dir * (oy + 0.01)).toFixed(4);
            }
            clampInsideRoom(mover, poly, segs, 0.02);
            movedAny = true;
            changedOuter = true;
            actions.push(`separate:${mover.id}_from_${anchor.id}`);
          }
        }
      }
      if (!movedAny) break;
    }

    if (!changedOuter) break;
  }

  // Step 5: Fix chairs facing away from nearest desk/table
  const desksTables = room.objects.filter((o) => o.category === 'desk' || o.category === 'table');
  for (const chair of room.objects) {
    if (chair.category !== 'chair' || chair.parent) continue;
    let nearest: RoomObject | null = null;
    let bestDist = 1.25;
    for (const dt of desksTables) {
      const d = Math.hypot(dt.position[0] - chair.position[0], dt.position[1] - chair.position[1]);
      if (d < bestDist) {
        bestDist = d;
        nearest = dt;
      }
    }
    if (nearest) {
      const dx = nearest.position[0] - chair.position[0];
      const dy = nearest.position[1] - chair.position[1];
      const len = Math.hypot(dx, dy) || 1;
      const rad = (chair.yaw_deg * Math.PI) / 180;
      const dot = (-Math.sin(rad) * dx + Math.cos(rad) * dy) / len;
      if (dot < -0.3) {
        chair.yaw_deg = +((Math.atan2(-dx, dy) * 180) / Math.PI).toFixed(2);
        actions.push(`face_table:${chair.id}->${nearest.id}`);
      }
    }
  }

  // Step 6: Validate and relocate spawn if trapped
  let report = checkRoom(room);
  if (!report.walkability.spawn_valid) {
    // Search for safest open floor cell near camera.spawn
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const [x, y] of poly) {
      minX = Math.min(minX, x); maxX = Math.max(maxX, x);
      minY = Math.min(minY, y); maxY = Math.max(maxY, y);
    }
    let bestPt: Vec2 | null = null;
    let bestDist = Infinity;
    for (let x = minX + 0.35; x <= maxX - 0.35; x += 0.15) {
      for (let y = minY + 0.35; y <= maxY - 0.35; y += 0.15) {
        if (!pointInPoly(x, y, poly)) continue;
        let ok = segs.every((s) => distToSeg(x, y, s).dist >= 0.28);
        if (!ok) continue;
        for (const o of solids) {
          const [hx, hy] = worldHalfExtentsXY(o.size[0], o.size[1], o.yaw_deg);
          if (Math.abs(x - o.position[0]) < hx + 0.28 && Math.abs(y - o.position[1]) < hy + 0.28) {
            ok = false;
            break;
          }
        }
        if (ok) {
          const d = Math.hypot(x - room.camera.spawn[0], y - room.camera.spawn[1]);
          if (d < bestDist) {
            bestDist = d;
            bestPt = [x, y];
          }
        }
      }
    }
    if (bestPt) {
      room.camera.spawn = [+bestPt[0].toFixed(3), +bestPt[1].toFixed(3), 0];
      actions.push(`relocate_spawn:${room.camera.spawn[0]},${room.camera.spawn[1]}`);
      report = checkRoom(room);
    }
  }

  room.diagnostics = {
    checked_at: new Date().toISOString(),
    ok: report.ok,
    hard_failures: report.hard_failures,
    warnings: report.warnings,
    unknowns: report.unknowns,
  };
  return { room, actions, report };
}
