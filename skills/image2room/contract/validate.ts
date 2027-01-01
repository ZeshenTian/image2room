import { ROOM_SCHEMA_VERSION } from './types.ts';
import type { RoomDocument, RoomError, RoomObject, RoomPatch, RoomPatchOp, Vec3 } from './types.ts';

const ID_RE = /^[A-Za-z][A-Za-z0-9_-]{0,62}$/;
const HEX_RE = /^#[0-9a-fA-F]{6}$/;
const SHA256_RE = /^[a-f0-9]{64}$/;
const VALID_STYLES = new Set(['realistic', 'cartoon', 'lowpoly']);
const VALID_MODES = new Set(['create', 'restore']);
const VALID_PROFILES = new Set(['fast', 'quality']);
const VALID_INPUT_KINDS = new Set(['image+text', 'image', 'text']);
const VALID_SUPPORTS = new Set(['floor', 'wall', 'ceiling', 'parent', 'free']);
const VALID_SOURCES = new Set(['visible', 'inferred', 'user_requested']);
const VALID_ASSET_KINDS = new Set(['catalog', 'composite', 'primitive', 'placeholder']);
const VALID_INTERACTION_KINDS = new Set(['light', 'curtain', 'door', 'drawer', 'seat', 'custom']);
const VALID_LIGHT_PRESETS = new Set(['daylight', 'evening', 'night', 'lunar']);
const RESERVED_NAMES = new Set([
  'CON', 'PRN', 'AUX', 'NUL',
  'COM1', 'COM2', 'COM3', 'COM4', 'COM5', 'COM6', 'COM7', 'COM8', 'COM9',
  'LPT1', 'LPT2', 'LPT3', 'LPT4', 'LPT5', 'LPT6', 'LPT7', 'LPT8', 'LPT9',
]);

function isFiniteNum(v: unknown, min = -200, max = 200): v is number {
  return typeof v === 'number' && Number.isFinite(v) && v >= min && v <= max;
}

function isVec3(v: unknown, min = -200, max = 200): v is Vec3 {
  return Array.isArray(v) && v.length === 3 && v.every((n) => isFiniteNum(n, min, max));
}

function isPosVec3(v: unknown, max = 50): v is Vec3 {
  return Array.isArray(v) && v.length === 3 && v.every((n) => typeof n === 'number' && Number.isFinite(n) && n > 0 && n <= max);
}

function isSafeRelPath(p: unknown): p is string {
  if (typeof p !== 'string' || p.length === 0 || p.length > 512) return false;
  if (p.startsWith('/') || p.startsWith('\\') || /^[A-Za-z]:/.test(p)) return false;
  if (p.split(/[\\/]/).includes('..')) return false;
  return true;
}

export interface ValidationResult {
  ok: boolean;
  errors: string[];
}

export function validateRoomDocument(doc: unknown): ValidationResult {
  const errors: string[] = [];
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) {
    return { ok: false, errors: ['Room document must be a JSON object'] };
  }
  const r = doc as Record<string, unknown>;

  if (r.schema_version !== ROOM_SCHEMA_VERSION) {
    errors.push(`schema_version must be "${ROOM_SCHEMA_VERSION}"`);
  }
  if (r.units !== 'metres') errors.push('units must be "metres"');
  if (r.axes !== 'right-handed Z-up') errors.push('axes must be "right-handed Z-up"');
  if (r.pivot !== 'bottom-center') errors.push('pivot must be "bottom-center"');

  // meta
  const meta = r.meta as Record<string, unknown> | undefined;
  if (!meta || typeof meta !== 'object') {
    errors.push('meta is required');
  } else {
    if (typeof meta.project_id !== 'string' || !ID_RE.test(meta.project_id)) {
      errors.push('meta.project_id must match ^[A-Za-z][A-Za-z0-9_-]{0,62}$');
    }
    if (typeof meta.title !== 'string' || !meta.title.trim()) errors.push('meta.title must be non-empty');
    if (typeof meta.revision !== 'number' || !Number.isInteger(meta.revision) || meta.revision < 1) {
      errors.push('meta.revision must be a positive integer');
    }
    if (typeof meta.seed !== 'number' || !Number.isInteger(meta.seed)) errors.push('meta.seed must be an integer');
    if (!VALID_STYLES.has(String(meta.style))) errors.push('meta.style must be realistic|cartoon|lowpoly');
    if (!VALID_MODES.has(String(meta.mode))) errors.push('meta.mode must be create|restore');
    if (!VALID_PROFILES.has(String(meta.profile))) errors.push('meta.profile must be fast|quality');
  }

  // intent
  const intent = r.intent as Record<string, unknown> | undefined;
  if (!intent || typeof intent !== 'object') {
    errors.push('intent is required');
  } else {
    if (!VALID_INPUT_KINDS.has(String(intent.input_kind))) {
      errors.push('intent.input_kind must be image+text|image|text');
    }
    if (!VALID_MODES.has(String(intent.mode))) errors.push('intent.mode must be create|restore');
    if (!VALID_STYLES.has(String(intent.style))) errors.push('intent.style must be realistic|cartoon|lowpoly');
    const src = intent.source as Record<string, unknown> | undefined;
    if (!src || typeof src !== 'object') {
      errors.push('intent.source is required');
    } else {
      if (intent.input_kind === 'text') {
        if (src.image_sha256 !== undefined && src.image_sha256 !== null && src.image_sha256 !== '') {
          errors.push('text-only input must not forge intent.source.image_sha256');
        }
        if (typeof intent.prompt !== 'string' || !intent.prompt.trim()) {
          errors.push('text-only input requires a non-empty intent.prompt');
        }
      } else {
        if (typeof src.image_sha256 !== 'string' || !SHA256_RE.test(src.image_sha256)) {
          errors.push('image input requires a valid 64-hex intent.source.image_sha256');
        }
        if (src.image_relpath !== undefined && !isSafeRelPath(src.image_relpath)) {
          errors.push('intent.source.image_relpath must be a safe relative path');
        }
      }
    }
    if (!Array.isArray(intent.keep)) errors.push('intent.keep must be an array');
    if (!Array.isArray(intent.changes)) errors.push('intent.changes must be an array');
    if (!Array.isArray(intent.relations)) errors.push('intent.relations must be an array');
    if (!Array.isArray(intent.unknowns)) errors.push('intent.unknowns must be an array');
  }

  // shell
  const shell = r.shell as Record<string, unknown> | undefined;
  if (!shell || typeof shell !== 'object') {
    errors.push('shell is required');
  } else {
    const poly = shell.polygon_xy_m;
    if (!Array.isArray(poly) || poly.length < 3) {
      errors.push('shell.polygon_xy_m must have at least 3 vertices');
    } else {
      let area2 = 0;
      for (let i = 0; i < poly.length; i++) {
        const pt = poly[i];
        if (!Array.isArray(pt) || pt.length !== 2 || !isFiniteNum(pt[0], -100, 100) || !isFiniteNum(pt[1], -100, 100)) {
          errors.push(`shell.polygon_xy_m[${i}] must be [x, y] finite coordinates`);
        } else {
          const next = poly[(i + 1) % poly.length] as [number, number];
          if (Array.isArray(next) && isFiniteNum(next[0]) && isFiniteNum(next[1])) {
            area2 += pt[0] * next[1] - next[0] * pt[1];
          }
        }
      }
      if (Math.abs(area2) * 0.5 < 1.0) errors.push('shell.polygon_xy_m area must be >= 1.0 m^2');
      if (area2 < 0) errors.push('shell.polygon_xy_m must be counter-clockwise (CCW)');
    }
    if (!isFiniteNum(shell.height_m, 1.8, 12)) errors.push('shell.height_m must be in [1.8, 12]');
    if (!isFiniteNum(shell.wall_thickness_m, 0.04, 1.0)) errors.push('shell.wall_thickness_m must be in [0.04, 1.0]');
    if (!Array.isArray(shell.walls) || shell.walls.length < 3) errors.push('shell.walls must have >= 3 walls');
    if (!Array.isArray(shell.openings)) errors.push('shell.openings must be an array');
  }

  // camera
  const camera = r.camera as Record<string, unknown> | undefined;
  if (!camera || typeof camera !== 'object') {
    errors.push('camera is required');
  } else {
    if (!isVec3(camera.eye)) errors.push('camera.eye must be a valid Vec3');
    if (!isVec3(camera.target)) errors.push('camera.target must be a valid Vec3');
    if (isVec3(camera.eye) && isVec3(camera.target)) {
      const d = Math.hypot(
        camera.eye[0] - camera.target[0],
        camera.eye[1] - camera.target[1],
        camera.eye[2] - camera.target[2],
      );
      if (d < 1e-4) errors.push('camera.eye and camera.target must not coincide');
    }
    if (!isFiniteNum(camera.fov_deg, 15, 130)) errors.push('camera.fov_deg must be in [15, 130]');
    if (!isFiniteNum(camera.aspect, 0.25, 4)) errors.push('camera.aspect must be in [0.25, 4]');
    if (!isVec3(camera.spawn)) errors.push('camera.spawn must be a valid Vec3');
    if (!isFiniteNum(camera.spawn_yaw_deg, -360, 360)) errors.push('camera.spawn_yaw_deg must be in [-360, 360]');
  }

  // materials
  const materials = r.materials as Record<string, unknown> | undefined;
  const materialKeys = new Set<string>();
  const materialKeysLower = new Set<string>();
  if (!materials || typeof materials !== 'object' || Array.isArray(materials) || Object.keys(materials).length === 0) {
    errors.push('materials must be a non-empty object');
  } else {
    for (const [key, val] of Object.entries(materials)) {
      if (!ID_RE.test(key)) errors.push(`material id "${key}" is invalid`);
      if (RESERVED_NAMES.has(key.toUpperCase())) errors.push(`material id "${key}" conflicts with reserved filename`);
      if (materialKeysLower.has(key.toLowerCase())) errors.push(`material id "${key}" collides case-insensitively`);
      materialKeys.add(key);
      materialKeysLower.add(key.toLowerCase());
      const mat = val as Record<string, unknown>;
      if (!mat || typeof mat !== 'object' || typeof mat.color !== 'string' || !HEX_RE.test(mat.color)) {
        errors.push(`material "${key}" requires a #RRGGBB color`);
      }
      if (mat && !isFiniteNum(mat.roughness, 0, 1)) {
        errors.push(`material "${key}" requires roughness in [0, 1]`);
      }
    }
  }

  // lighting
  const lighting = r.lighting as Record<string, unknown> | undefined;
  if (!lighting || typeof lighting !== 'object') {
    errors.push('lighting is required');
  } else {
    if (!VALID_LIGHT_PRESETS.has(String(lighting.preset))) errors.push('lighting.preset invalid');
    if (!Array.isArray(lighting.lights) || lighting.lights.length < 1) {
      errors.push('lighting.lights must have at least 1 light');
    } else {
      const lightIds = new Set<string>();
      for (const light of lighting.lights as Record<string, unknown>[]) {
        if (!light || typeof light.id !== 'string' || !ID_RE.test(light.id)) {
          errors.push('each light must have a valid id');
        } else if (lightIds.has(light.id)) {
          errors.push(`duplicate light id "${light.id}"`);
        } else {
          lightIds.add(light.id);
        }
        if (!isVec3(light?.position)) errors.push(`light "${light?.id}" position must be a valid Vec3`);
        if (!isFiniteNum(light?.watts, 0.1, 10000)) errors.push(`light "${light?.id}" watts must be in (0, 10000]`);
      }
    }
  }

  // objects
  const objects = r.objects;
  if (!Array.isArray(objects)) {
    errors.push('objects must be an array');
  } else {
    const seen = new Set<string>();
    for (const raw of objects) {
      const obj = raw as Partial<RoomObject>;
      if (!obj || typeof obj !== 'object') {
        errors.push('object entry must be an object');
        continue;
      }
      if (typeof obj.id !== 'string' || !ID_RE.test(obj.id)) {
        errors.push(`object id "${String(obj.id)}" is invalid`);
      } else if (seen.has(obj.id)) {
        errors.push(`duplicate object id "${obj.id}"`);
      }
      if (!isVec3(obj.position)) errors.push(`object "${obj.id}" position must be Vec3`);
      if (!isPosVec3(obj.size)) errors.push(`object "${obj.id}" size must be positive Vec3`);
      if (!isFiniteNum(obj.yaw_deg, -360, 360)) errors.push(`object "${obj.id}" yaw_deg must be in [-360, 360]`);
      if (!VALID_SUPPORTS.has(String(obj.support))) errors.push(`object "${obj.id}" support is invalid`);
      if (!VALID_SOURCES.has(String(obj.source))) errors.push(`object "${obj.id}" source is invalid`);
      if (!isFiniteNum(obj.confidence, 0, 1)) errors.push(`object "${obj.id}" confidence must be in [0, 1]`);
      if (typeof obj.material_id !== 'string' || !materialKeys.has(obj.material_id)) {
        errors.push(`object "${obj.id}" references unknown material "${String(obj.material_id)}"`);
      }
      if (typeof obj.color !== 'string' || !HEX_RE.test(obj.color)) {
        errors.push(`object "${obj.id}" color must be #RRGGBB`);
      }
      if (obj.parent !== null && obj.parent !== undefined) {
        if (typeof obj.parent !== 'string' || obj.parent === obj.id || !seen.has(obj.parent)) {
          errors.push(`object "${obj.id}" parent "${String(obj.parent)}" must be declared before child`);
        }
        if (obj.support !== 'parent') {
          errors.push(`object "${obj.id}" with parent must have support="parent"`);
        }
      } else if (obj.support === 'parent') {
        errors.push(`object "${obj.id}" has support="parent" without a parent id`);
      }
      if (!obj.asset || !VALID_ASSET_KINDS.has(String(obj.asset.kind))) {
        errors.push(`object "${obj.id}" has invalid asset.kind`);
      } else if (obj.asset.kind === 'catalog') {
        if (typeof obj.asset.catalog_index !== 'number' || !Number.isInteger(obj.asset.catalog_index) || obj.asset.catalog_index < 0 || obj.asset.catalog_index >= 50) {
          errors.push(`object "${obj.id}" catalog_index must be integer in 0..49`);
        }
      }
      if (obj.interaction) {
        if (!obj.interaction.state || typeof obj.interaction.state !== 'object') {
          errors.push(`object "${obj.id}" interaction.state must be an object`);
        }
        if (!VALID_INTERACTION_KINDS.has(String(obj.interaction.kind))) {
          errors.push(`object "${obj.id}" interaction.kind invalid`);
        }
      }
      if (typeof obj.id === 'string') seen.add(obj.id);
    }
  }

  // assets & extensions
  if (!Array.isArray(r.assets)) errors.push('assets must be an array');
  else {
    for (const entry of r.assets as Record<string, unknown>[]) {
      if (!isSafeRelPath(entry?.relpath)) errors.push(`asset "${entry?.id}" relpath must be a safe relative path`);
      if (typeof entry?.sha256 !== 'string' || !SHA256_RE.test(entry.sha256)) {
        errors.push(`asset "${entry?.id}" sha256 must be 64-hex`);
      }
    }
  }
  if (!Array.isArray(r.extensions)) errors.push('extensions must be an array');
  else {
    for (const ext of r.extensions as Record<string, unknown>[]) {
      if (!isSafeRelPath(ext?.module_path)) errors.push(`extension "${ext?.id}" module_path must be safe relative path`);
    }
  }

  return { ok: errors.length === 0, errors };
}

export function cloneRoom(room: RoomDocument): RoomDocument {
  return structuredClone(room);
}

export function applyRoomPatch(
  room: RoomDocument,
  patch: RoomPatch,
): { ok: boolean; room: RoomDocument; applied_ops: number; error?: RoomError } {
  if (!patch || typeof patch !== 'object' || !Array.isArray(patch.ops)) {
    return {
      ok: false,
      room,
      applied_ops: 0,
      error: { code: 'INVALID_PATCH', message: 'Patch must include an ops array' },
    };
  }
  if (typeof patch.request_id !== 'string' || !patch.request_id.trim()) {
    return {
      ok: false,
      room,
      applied_ops: 0,
      error: { code: 'INVALID_PATCH', message: 'Patch requires a non-empty request_id' },
    };
  }
  if (room.history.request_ids.includes(patch.request_id)) {
    return { ok: true, room: cloneRoom(room), applied_ops: 0 };
  }
  if (patch.base_revision !== room.meta.revision) {
    return {
      ok: false,
      room,
      applied_ops: 0,
      error: {
        code: 'REVISION_CONFLICT',
        message: `Stale base_revision ${patch.base_revision}; current revision is ${room.meta.revision}. Inspect the latest room.json before retrying.`,
        details: { expected: room.meta.revision, received: patch.base_revision },
      },
    };
  }

  const next = cloneRoom(room);
  let applied = 0;

  for (const op of patch.ops as RoomPatchOp[]) {
    if (op.op === 'move_object') {
      const target = next.objects.find((o) => o.id === op.id);
      if (!target) return { ok: false, room, applied_ops: 0, error: { code: 'UNKNOWN_OBJECT', message: `Unknown object ${op.id}` } };
      if (op.position) target.position = [op.position[0], op.position[1], op.position[2]];
      else if (op.delta) {
        target.position = [
          +(target.position[0] + op.delta[0]).toFixed(4),
          +(target.position[1] + op.delta[1]).toFixed(4),
          +(target.position[2] + op.delta[2]).toFixed(4),
        ];
      } else {
        return { ok: false, room, applied_ops: 0, error: { code: 'INVALID_PATCH', message: 'move_object requires position or delta' } };
      }
      if (next.lighting.baked_lightmap) next.lighting.baked_lightmap.stale = true;
      applied++;
    } else if (op.op === 'rotate_object') {
      const target = next.objects.find((o) => o.id === op.id);
      if (!target) return { ok: false, room, applied_ops: 0, error: { code: 'UNKNOWN_OBJECT', message: `Unknown object ${op.id}` } };
      if (typeof op.yaw_deg === 'number') target.yaw_deg = op.yaw_deg;
      else if (typeof op.delta_deg === 'number') target.yaw_deg = +(target.yaw_deg + op.delta_deg).toFixed(2);
      else return { ok: false, room, applied_ops: 0, error: { code: 'INVALID_PATCH', message: 'rotate_object requires yaw_deg or delta_deg' } };
      if (next.lighting.baked_lightmap) next.lighting.baked_lightmap.stale = true;
      applied++;
    } else if (op.op === 'resize_object') {
      const target = next.objects.find((o) => o.id === op.id);
      if (!target) return { ok: false, room, applied_ops: 0, error: { code: 'UNKNOWN_OBJECT', message: `Unknown object ${op.id}` } };
      target.size = [op.size[0], op.size[1], op.size[2]];
      if (next.lighting.baked_lightmap) next.lighting.baked_lightmap.stale = true;
      applied++;
    } else if (op.op === 'recolor_object') {
      const target = next.objects.find((o) => o.id === op.id);
      if (!target) return { ok: false, room, applied_ops: 0, error: { code: 'UNKNOWN_OBJECT', message: `Unknown object ${op.id}` } };
      target.color = op.color;
      if (op.material_id && next.materials[op.material_id]) target.material_id = op.material_id;
      else if (next.materials[target.material_id]) next.materials[target.material_id].color = op.color;
      applied++;
    } else if (op.op === 'replace_asset') {
      const target = next.objects.find((o) => o.id === op.id);
      if (!target) return { ok: false, room, applied_ops: 0, error: { code: 'UNKNOWN_OBJECT', message: `Unknown object ${op.id}` } };
      target.asset = structuredClone(op.asset);
      if (op.size) target.size = [op.size[0], op.size[1], op.size[2]];
      if (next.lighting.baked_lightmap) next.lighting.baked_lightmap.stale = true;
      applied++;
    } else if (op.op === 'add_object') {
      if (next.objects.some((o) => o.id === op.object.id)) {
        return { ok: false, room, applied_ops: 0, error: { code: 'INVALID_PATCH', message: `Duplicate object id ${op.object.id}` } };
      }
      next.objects.push(structuredClone(op.object));
      if (next.lighting.baked_lightmap) next.lighting.baked_lightmap.stale = true;
      applied++;
    } else if (op.op === 'remove_object') {
      const target = next.objects.find((o) => o.id === op.id);
      if (!target) return { ok: false, room, applied_ops: 0, error: { code: 'UNKNOWN_OBJECT', message: `Unknown object ${op.id}` } };
      if (target.locked && !op.force) {
        return { ok: false, room, applied_ops: 0, error: { code: 'LOCKED_OBJECT', message: `Object ${op.id} is locked by user keep-list` } };
      }
      const removeIds = new Set<string>([op.id]);
      let grew = true;
      while (grew) {
        grew = false;
        for (const candidate of next.objects) {
          if (candidate.parent && removeIds.has(candidate.parent) && !removeIds.has(candidate.id)) {
            if (candidate.locked && !op.force) {
              return { ok: false, room, applied_ops: 0, error: { code: 'LOCKED_OBJECT', message: `Child object ${candidate.id} is locked` } };
            }
            removeIds.add(candidate.id);
            grew = true;
          }
        }
      }
      next.objects = next.objects.filter((o) => !removeIds.has(o.id));
      if (next.lighting.baked_lightmap) next.lighting.baked_lightmap.stale = true;
      applied++;
    } else if (op.op === 'set_interaction') {
      const target = next.objects.find((o) => o.id === op.id);
      if (!target) return { ok: false, room, applied_ops: 0, error: { code: 'UNKNOWN_OBJECT', message: `Unknown object ${op.id}` } };
      if (!target.interaction) {
        target.interaction = { kind: 'custom', state: { ...op.state } };
      } else {
        target.interaction.state = { ...target.interaction.state, ...op.state };
      }
      if (target.interaction.kind === 'light' && target.interaction.light_id && typeof op.state.on === 'boolean') {
        const light = next.lighting.lights.find((l) => l.id === target.interaction?.light_id);
        if (light) light.on = op.state.on;
      }
      applied++;
    } else if (op.op === 'set_opening_state') {
      const opening = next.shell.openings.find((o) => o.id === op.id);
      if (!opening || !opening.interactive) {
        return { ok: false, room, applied_ops: 0, error: { code: 'UNKNOWN_OBJECT', message: `Unknown interactive opening ${op.id}` } };
      }
      opening.interactive.open_ratio = Math.max(0, Math.min(1, op.open_ratio));
      applied++;
    } else if (op.op === 'set_style') {
      if (!VALID_STYLES.has(op.style)) {
        return { ok: false, room, applied_ops: 0, error: { code: 'UNSUPPORTED_STYLE', message: `Unsupported style ${op.style}` } };
      }
      next.meta.style = op.style;
      next.intent.style = op.style;
      if (next.lighting.baked_lightmap && next.lighting.baked_lightmap.style !== op.style) {
        next.lighting.baked_lightmap.stale = true;
      }
      applied++;
    } else if (op.op === 'set_lighting') {
      if (op.preset) next.lighting.preset = op.preset;
      if (op.light_id) {
        const light = next.lighting.lights.find((l) => l.id === op.light_id);
        if (!light) return { ok: false, room, applied_ops: 0, error: { code: 'UNKNOWN_OBJECT', message: `Unknown light ${op.light_id}` } };
        if (typeof op.on === 'boolean') light.on = op.on;
        if (typeof op.watts === 'number') light.watts = op.watts;
      }
      applied++;
    } else if (op.op === 'set_camera') {
      next.camera = { ...next.camera, ...op.camera };
      applied++;
    } else if (op.op === 'attach_extension') {
      const idx = next.extensions.findIndex((e) => e.id === op.extension.id);
      if (idx >= 0) next.extensions[idx] = structuredClone(op.extension);
      else next.extensions.push(structuredClone(op.extension));
      applied++;
    } else {
      return { ok: false, room, applied_ops: 0, error: { code: 'INVALID_PATCH', message: 'Unsupported patch op' } };
    }
  }

  next.meta.revision = room.meta.revision + 1;
  next.meta.updated_at = new Date().toISOString();
  next.history.parent_revision = room.meta.revision;
  next.history.revision = next.meta.revision;
  next.history.request_ids.push(patch.request_id);

  const check = validateRoomDocument(next);
  if (!check.ok) {
    return {
      ok: false,
      room,
      applied_ops: 0,
      error: { code: 'INVALID_SCHEMA', message: check.errors.join('; '), details: { errors: check.errors } },
    };
  }
  return { ok: true, room: next, applied_ops: applied };
}
