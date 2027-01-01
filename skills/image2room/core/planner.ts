import { ROOM_SCHEMA_VERSION } from '../contract/types.ts';
import type {
  RoomDocument,
  RoomIntent,
  RoomLight,
  RoomMaterial,
  RoomMode,
  RoomObject,
  RoomOpening,
  RoomProfile,
  RoomStyle,
  SpatialRelation,
  Vec2,
  Vec3,
} from '../contract/types.ts';
import { buildCompositeRecipe, matchCatalogItem } from './catalog.ts';
import { validateRoomDocument } from '../contract/validate.ts';

import { solveRoomLayout } from './solver.ts';

export interface HostObservationInput {
  title?: string;
  room_size_m?: [number, number, number]; // [width, depth, height]
  style?: RoomStyle;
  mode?: RoomMode;
  floor_color?: string;
  floor_pattern?: RoomDocument['shell']['floor']['pattern'];
  wall_color?: string;
  ceiling_color?: string;
  lighting_preset?: RoomDocument['lighting']['preset'];

  keep?: string[];
  changes?: string[];
  unknowns?: Array<{ zone: string; description: string; strategy: string }>;
  openings?: RoomOpening[];
  relations?: SpatialRelation[];
  objects?: Array<{
    id: string;
    name: string;
    category: string;
    position: Vec3;
    size: Vec3;
    yaw_deg?: number;
    parent?: string | null;
    support?: RoomObject['support'];
    source?: RoomObject['source'];
    confidence?: number;
    locked?: boolean;
    color?: string;
    catalog_index?: number;
    composite_kind?: string;
    interaction?: RoomObject['interaction'];
    tags?: string[];
  }>;
  provenance_summary?: string;
}

export interface RoomPlan {
  project_id: string;
  title: string;
  mode: RoomMode;
  style: RoomStyle;
  profile: RoomProfile;
  seed: number;
  intent: RoomIntent;
  observation: HostObservationInput;
}

export function buildRoomFromPlan(plan: RoomPlan): { room: RoomDocument; solverActions: string[] } {
  const obs = plan.observation;
  const [rw, rd, rh] = obs.room_size_m ?? [4.6, 4.2, 2.8];
  const poly: Vec2[] = [
    [-rw / 2, -rd / 2],
    [rw / 2, -rd / 2],
    [rw / 2, rd / 2],
    [-rw / 2, rd / 2],
  ];
  const wallColor = obs.wall_color ?? '#eae4da';
  const floorColor = obs.floor_color ?? '#b78855';
  const ceilingColor = obs.ceiling_color ?? '#f3efe8';
  const preset = obs.lighting_preset ?? 'daylight';

  const materials: Record<string, RoomMaterial> = {
    wall_main: { color: wallColor, roughness: 0.88 },
    floor_main: { color: floorColor, roughness: 0.62, pattern: obs.floor_pattern ?? 'herringbone_oak' },
    ceiling_main: { color: ceilingColor, roughness: 0.94 },
  };

  const objects: RoomObject[] = [];
  const lights: RoomLight[] = [];
  const keepSet = new Set(plan.intent.keep);

  for (const raw of obs.objects ?? []) {
    const color = raw.color ?? '#c8b8a4';
    const matId = `mat_${raw.id}`;
    materials[matId] = {
      color,
      roughness: raw.category === 'lamp' ? 0.45 : raw.category === 'rug' ? 0.95 : 0.76,
      metalness: raw.category === 'lamp' ? 0.45 : 0.05,
    };

    let asset: RoomObject['asset'];
    if (typeof raw.catalog_index === 'number') {
      asset = { kind: 'catalog', catalog_index: raw.catalog_index, provider: 'builtin', license: 'MIT' };
    } else if (raw.composite_kind) {
      asset = {
        kind: 'composite',
        provider: 'builtin',
        license: 'MIT',
        recipe: buildCompositeRecipe(raw.composite_kind, raw.size, color),
      };
    } else {
      const matched = matchCatalogItem(`${raw.name} ${raw.category}`, raw.category);
      if (matched && raw.parent == null && raw.category !== 'curtain' && raw.category !== 'door' && raw.category !== 'wall_art') {
        asset = { kind: 'catalog', catalog_index: matched.index, provider: 'builtin', license: 'MIT' };
      } else {
        asset = {
          kind: 'primitive',
          shape: raw.category === 'lamp' ? 'cylinder' : 'round_box',
          provider: 'builtin',
          license: 'MIT',
        };
      }
    }

    const isCollider = raw.parent == null && !['rug', 'curtain', 'wall_art', 'decor'].includes(raw.category);
    const obj: RoomObject = {
      id: raw.id,
      name: raw.name,
      category: raw.category,
      position: [raw.position[0], raw.position[1], raw.position[2]],
      size: [raw.size[0], raw.size[1], raw.size[2]],
      yaw_deg: raw.yaw_deg ?? 0,
      parent: raw.parent ?? null,
      support: raw.support ?? (raw.parent ? 'parent' : 'floor'),
      source: raw.source ?? 'inferred',
      confidence: raw.confidence ?? 0.9,
      locked: raw.locked ?? keepSet.has(raw.id),
      collider: { enabled: isCollider, shape: isCollider ? 'box' : 'none', dynamic: raw.interaction?.kind === 'door' || raw.interaction?.kind === 'drawer' },
      material_id: matId,
      color,
      asset,
      interaction: raw.interaction,
      tags: raw.tags,
    };
    objects.push(obj);

    if (obj.interaction?.kind === 'light') {
      const lid = obj.interaction.light_id || `light_${obj.id}`;
      obj.interaction.light_id = lid;
      const pos: Vec3 = obj.parent
        ? [0, 0, Math.min(rh - 0.3, 1.5)]
        : [obj.position[0], obj.position[1], Math.min(rh - 0.2, obj.position[2] + obj.size[2] * 0.92)];
      lights.push({
        id: lid,
        kind: 'point',
        position: pos,
        color: preset === 'lunar' ? '#ffcf82' : '#ffd59c',
        watts: preset === 'evening' ? 70 : 55,
        radius_m: 0.22,
        on: obj.interaction.state.on !== false,
        fixture_object_id: obj.id,
      });
    }
  }

  // Always include a room overhead light
  lights.push({
    id: 'ceiling_main_light',
    kind: 'point',
    position: [0, 0, Math.max(2.0, rh - 0.25)],
    color: preset === 'evening' ? '#ffe0b4' : preset === 'lunar' ? '#dbeaff' : '#fff7ea',
    watts: preset === 'evening' ? 85 : preset === 'lunar' ? 65 : 115,
    radius_m: 0.35,
    on: true,
  });

  // Fix light positions for parented lamps (e.g. bedside lamp on nightstand, bar lamp on bar counter)
  const objById = new Map(objects.map((o) => [o.id, o]));
  for (const light of lights) {
    if (!light.fixture_object_id) continue;
    const fx = objById.get(light.fixture_object_id);
    if (fx && fx.parent) {
      const p = objById.get(fx.parent);
      if (p) {
        const rad = (p.yaw_deg * Math.PI) / 180;
        const wx = p.position[0] + fx.position[0] * Math.cos(rad) - fx.position[1] * Math.sin(rad);
        const wy = p.position[1] + fx.position[0] * Math.sin(rad) + fx.position[1] * Math.cos(rad);
        const wz = p.position[2] + fx.position[2] + fx.size[2] * 0.85;
        light.position = [+wx.toFixed(3), +wy.toFixed(3), +wz.toFixed(3)];
      }
    }
  }

  const now = new Date().toISOString();
  const lightingCfg =
    preset === 'evening'
      ? { ambient_color: '#52607b', ambient_intensity: 0.42, sun_direction: [-0.35, 0.72, 0.35] as Vec3, sun_color: '#f4a96d', sun_intensity: 0.55 }
      : preset === 'lunar'
        ? { ambient_color: '#4b618d', ambient_intensity: 0.48, sun_direction: [0.2, 0.8, 0.4] as Vec3, sun_color: '#8cc2ff', sun_intensity: 0.65 }
        : preset === 'night'
          ? { ambient_color: '#34415c', ambient_intensity: 0.34, sun_direction: [-0.2, 0.6, 0.4] as Vec3, sun_color: '#8aa4d6', sun_intensity: 0.3 }
          : { ambient_color: '#f5efe7', ambient_intensity: 0.64, sun_direction: [-0.3, -0.7, 0.65] as Vec3, sun_color: '#fff5e4', sun_intensity: 1.15 };

  const draft: RoomDocument = {
    schema_version: ROOM_SCHEMA_VERSION,
    units: 'metres',
    axes: 'right-handed Z-up',
    pivot: 'bottom-center',
    meta: {
      project_id: plan.project_id,
      title: plan.title,
      revision: 1,
      seed: plan.seed,
      created_at: now,
      updated_at: now,
      generator: 'image2room-agent-cli',
      profile: plan.profile,
      style: plan.style,
      mode: plan.mode,
    },
    intent: plan.intent,
    shell: {
      polygon_xy_m: poly,
      height_m: rh,
      wall_thickness_m: 0.14,
      walls: [
        { id: 'wall_south', index: 0, label: 'south', material_id: 'wall_main', color: wallColor },
        { id: 'wall_east', index: 1, label: 'east', material_id: 'wall_main', color: wallColor },
        { id: 'wall_north', index: 2, label: 'north', material_id: 'wall_main', color: wallColor },
        { id: 'wall_west', index: 3, label: 'west', material_id: 'wall_main', color: wallColor },
      ],
      floor: { material_id: 'floor_main', color: floorColor, pattern: obs.floor_pattern ?? 'herringbone_oak' },
      ceiling: { material_id: 'ceiling_main', color: ceilingColor },
      openings: obs.openings ?? [],
    },
    camera: {
      eye: [-0.35, -rd / 2 + 0.55, 1.4],
      target: [0.15, rd / 2 - 0.6, 1.05],
      fov_deg: 62,
      aspect: 1.5,
      spawn: [-0.25, -rd / 2 + 0.85, 0],
      spawn_yaw_deg: 0,
    },
    lighting: {
      preset,
      ...lightingCfg,
      lights,
    },
    materials,
    objects,
    assets: [],
    extensions: [],
    diagnostics: { ok: true, hard_failures: [], warnings: [], unknowns: [] },
    history: { revision: 1, request_ids: ['init-build'], parent_revision: null },
  };

  const validation = validateRoomDocument(draft);
  if (!validation.ok) throw new Error(validation.errors.join('\n'));
  const solved = solveRoomLayout(draft);
  return { room: solved.room, solverActions: solved.actions };
}
