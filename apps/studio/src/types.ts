export type Vec3 = [number, number, number];

export interface Furniture {
  id: string;
  category: string;
  position_world_m: Vec3;
  dims_local_m: Vec3;
  yaw_deg: number;
  primary_color_hex?: string;
  secondary_color_hex?: string;
  support_type?: string;
  [key: string]: unknown;
}

export interface SceneSpec {
  schema_version: 'scene_spec.v1';
  room_layout: {
    polygon_xy_m: [number, number][];
    bounds: { x_min: number; x_max: number; y_min: number; y_max: number; z_min: number; z_max: number };
  };
  camera: Record<string, unknown>;
  surfaces: Record<string, { material_kind?: string; color_hex?: string; [key: string]: unknown }>;
  furniture: Furniture[];
}

export type ScenePatchOp =
  | { op: 'move' | 'resize'; id: string; value: Vec3 }
  | { op: 'rotate'; id: string; value: number }
  | { op: 'recolor'; id: string; value: string }
  | { op: 'remove'; id: string }
  | { op: 'add'; value: Furniture };

export interface NLPreset {
  label: string;
  instruction: string;
  ops: ScenePatchOp[];
}

export interface RoomEntry {
  id: string;
  title: string;
  subtitle?: string;
  views?: number;
  baseUrl: string;
  source?: 'demo' | 'local';
  hasBefore?: boolean;
  metrics?: {
    glbMb?: number;
    totalBundleMb?: number;
    gate4Score?: number;
    avgFps?: number;
  };
  nlPresets?: NLPreset[];
}

export type DrawerName = 'none' | 'rooms' | 'edit' | 'nl' | 'studio';

export interface StudioState {
  backendMode: 'static' | 'local-studio';
  interactionMode: 'walk' | 'edit';
  openDrawer: DrawerName;
  activeRoomId: string;
  rooms: RoomEntry[];
  eveningMix: number; // 0 = Day, 1 = Evening
  beforeActive: boolean;
  beforeSplitPct: number;
  selectedId: string | null;
  gizmoMode: 'translate' | 'rotate' | 'scale';
  canUndo: boolean;
  canRedo: boolean;
  hasCollision: boolean;
  loading: boolean;
}
