export const ROOM_SCHEMA_VERSION = 'room-agent.v1' as const;
export const RUNTIME_CONTRACT_VERSION = '1.0.0' as const;

export type Vec2 = [number, number];
export type Vec3 = [number, number, number];
export type RoomMode = 'create' | 'restore';
export type RoomStyle = 'realistic' | 'cartoon' | 'lowpoly';
export type RoomProfile = 'fast' | 'quality';
export type InputKind = 'image+text' | 'image' | 'text';
export type SupportType = 'floor' | 'wall' | 'ceiling' | 'parent' | 'free';
export type ObjectSource = 'visible' | 'inferred' | 'user_requested';
export type RelationPredicate = 'near' | 'against' | 'facing' | 'on' | 'under';
export type InteractionKind = 'light' | 'curtain' | 'door' | 'drawer' | 'seat' | 'custom';
export type OpeningKind = 'window' | 'door' | 'balcony_door';
export type WallLabel = 'north' | 'south' | 'east' | 'west' | 'custom';
export type PrimitiveShape = 'box' | 'round_box' | 'sphere' | 'cylinder';

export interface RoomMeta {
  project_id: string;
  title: string;
  revision: number;
  seed: number;
  created_at: string;
  updated_at: string;
  generator: string;
  profile: RoomProfile;
  style: RoomStyle;
  mode: RoomMode;
}

export interface RoomIntentSource {
  image_relpath?: string;
  image_sha256?: string;
  image_dimensions?: [number, number];
  license?: string;
  observation_origin: 'host_vision' | 'text_only' | 'imported_observation';
}

export interface SpatialRelation {
  subject: string;
  predicate: RelationPredicate;
  target: string;
  wall?: WallLabel;
  distance_m?: number;
}

export interface RoomUnknown {
  zone: string;
  description: string;
  strategy: string;
}

export interface RoomIntent {
  input_kind: InputKind;
  prompt: string;
  mode: RoomMode;
  style: RoomStyle;
  source: RoomIntentSource;
  keep: string[];
  changes: string[];
  relations: SpatialRelation[];
  unknowns: RoomUnknown[];
  provenance_summary: string;
}

export interface RoomWall {
  id: string;
  index: number;
  label: WallLabel;
  material_id: string;
  color: string;
}

export interface RoomOpening {
  id: string;
  kind: OpeningKind;
  wall_index: number;
  u_center_m: number;
  width_m: number;
  z_min_m: number;
  height_m: number;
  backdrop?: 'day_garden' | 'evening_city' | 'twilight_trees' | 'earth_lunar' | 'courtyard';
  interactive?: {
    type: 'curtain' | 'door';
    open_ratio: number;
    hinge?: 'left' | 'right';
  };
}

export interface RoomShell {
  polygon_xy_m: Vec2[];
  height_m: number;
  wall_thickness_m: number;
  walls: RoomWall[];
  floor: {
    material_id: string;
    color: string;
    pattern?: 'herringbone_oak' | 'plank_wood' | 'carpet' | 'tile' | 'concrete' | 'lunar_slate';
  };
  ceiling: {
    material_id: string;
    color: string;
  };
  openings: RoomOpening[];
}

export interface RoomCamera {
  eye: Vec3;
  target: Vec3;
  fov_deg: number;
  aspect: number;
  spawn: Vec3;
  spawn_yaw_deg: number;
}

export interface RoomLight {
  id: string;
  kind: 'point' | 'spot' | 'area';
  position: Vec3;
  color: string;
  watts: number;
  radius_m: number;
  on: boolean;
  fixture_object_id?: string;
}

export interface RoomLighting {
  preset: 'daylight' | 'evening' | 'night' | 'lunar';
  ambient_color: string;
  ambient_intensity: number;
  sun_direction: Vec3;
  sun_color: string;
  sun_intensity: number;
  baked_lightmap?: {
    path: string;
    revision: number;
    stale: boolean;
    style: RoomStyle;
  };
  lights: RoomLight[];
}

export interface RoomMaterial {
  color: string;
  roughness: number;
  metalness?: number;
  pattern?: string;
  emissive?: string;
  emissive_intensity?: number;
  swatch?: [number, number, number, number];
  repeat?: number;
}

export interface CompositePart {
  shape: PrimitiveShape;
  position: Vec3;
  size: Vec3;
  color: string;
  yaw_deg?: number;
  roughness?: number;
  metalness?: number;
}

export interface ObjectAssetRef {
  kind: 'catalog' | 'composite' | 'primitive' | 'glb' | 'placeholder';
  catalog_index?: number;
  shape?: PrimitiveShape;
  recipe?: CompositePart[];
  glb_relpath?: string;
  glb_sha256?: string;
  provider?: 'builtin' | 'local' | 'meshy' | 'tripo';
  license?: string;
  fallback_reason?: string;
}

export interface ObjectInteraction {
  kind: InteractionKind;
  state: Record<string, unknown>;
  seat_offset?: Vec3;
  exit_offset?: Vec3;
  light_id?: string;
  extension_id?: string;
}

export interface RoomObject {
  id: string;
  name: string;
  category: string;
  position: Vec3;
  size: Vec3;
  yaw_deg: number;
  parent: string | null;
  support: SupportType;
  source: ObjectSource;
  confidence: number;
  locked: boolean;
  collider: {
    enabled: boolean;
    shape?: 'box' | 'none';
    dynamic?: boolean;
  };
  material_id: string;
  color: string;
  asset: ObjectAssetRef;
  interaction?: ObjectInteraction;
  tags?: string[];
}

export interface AssetManifestEntry {
  id: string;
  relpath: string;
  sha256: string;
  kind: 'glb' | 'texture' | 'lightmap' | 'photo';
  license: string;
  source: string;
  bytes: number;
}

export interface RoomExtensionRef {
  id: string;
  module_path: string;
  target_object_id?: string;
  config?: Record<string, unknown>;
  preserved: true;
}

export interface DiagnosticIssue {
  id: string;
  code: string;
  severity: 'hard' | 'warning' | 'unknown';
  message: string;
  object_ids: string[];
  suggested_action?: string;
  certainty: number;
}

export interface RoomDocument {
  schema_version: typeof ROOM_SCHEMA_VERSION;
  units: 'metres';
  axes: 'right-handed Z-up';
  pivot: 'bottom-center';
  meta: RoomMeta;
  intent: RoomIntent;
  shell: RoomShell;
  camera: RoomCamera;
  lighting: RoomLighting;
  materials: Record<string, RoomMaterial>;
  objects: RoomObject[];
  assets: AssetManifestEntry[];
  extensions: RoomExtensionRef[];
  diagnostics: {
    checked_at?: string;
    ok: boolean;
    hard_failures: DiagnosticIssue[];
    warnings: DiagnosticIssue[];
    unknowns: DiagnosticIssue[];
  };
  history: {
    revision: number;
    request_ids: string[];
    parent_revision: number | null;
  };
}

export type RoomErrorCode =
  | 'INVALID_SCHEMA'
  | 'INVALID_PATCH'
  | 'REVISION_CONFLICT'
  | 'UNKNOWN_OBJECT'
  | 'LOCKED_OBJECT'
  | 'UNSUPPORTED_STYLE'
  | 'WEBGL_UNAVAILABLE'
  | 'ASSET_LOAD_FAILED'
  | 'EXTENSION_ERROR'
  | 'DISPOSED';

export interface RoomError {
  code: RoomErrorCode;
  message: string;
  details?: Record<string, unknown>;
}

export type RoomPatchOp =
  | { op: 'move_object'; id: string; position?: Vec3; delta?: Vec3 }
  | { op: 'rotate_object'; id: string; yaw_deg?: number; delta_deg?: number }
  | { op: 'resize_object'; id: string; size: Vec3 }
  | { op: 'recolor_object'; id: string; color: string; material_id?: string }
  | { op: 'replace_asset'; id: string; asset: ObjectAssetRef; size?: Vec3 }
  | { op: 'add_object'; object: RoomObject }
  | { op: 'remove_object'; id: string; force?: boolean }
  | { op: 'set_interaction'; id: string; state: Record<string, unknown> }
  | { op: 'set_opening_state'; id: string; open_ratio: number }
  | { op: 'set_style'; style: RoomStyle }
  | { op: 'set_lighting'; preset?: RoomLighting['preset']; light_id?: string; on?: boolean; watts?: number }
  | { op: 'set_camera'; camera: Partial<RoomCamera> }
  | { op: 'attach_extension'; extension: RoomExtensionRef };

export interface RoomPatch {
  base_revision: number;
  request_id: string;
  ops: RoomPatchOp[];
}

export interface PatchResult {
  ok: boolean;
  revision: number;
  room: RoomDocument;
  applied_ops: number;
  error?: RoomError;
}

export interface PlayerPose {
  position: Vec3;
  yaw_deg: number;
  pitch_deg: number;
  seated_object_id: string | null;
}

export interface RoomSnapshot {
  contract_version: typeof RUNTIME_CONTRACT_VERSION;
  revision: number;
  style: RoomStyle;
  view_mode: 'walk' | 'top' | 'camera' | 'reverse';
  selected_object_id: string | null;
  player: PlayerPose;
  room: RoomDocument;
  active_extensions: string[];
}

export type CaptureView = 'front' | 'top' | 'reverse' | 'current';

export interface CaptureResult {
  view: CaptureView;
  width: number;
  height: number;
  dataUrl: string;
}

export type RuntimeEventName =
  | 'ready'
  | 'select'
  | 'patch'
  | 'interact'
  | 'style_change'
  | 'view_change'
  | 'extension_event'
  | 'error';

export interface RuntimeEvent {
  type: RuntimeEventName;
  timestamp: number;
  objectId?: string;
  payload?: Record<string, unknown>;
}

export interface RoomExtensionContext {
  getRoom(): RoomDocument;
  getObject(id: string): RoomObject | undefined;
  applyPatch(ops: RoomPatchOp[], requestId?: string): PatchResult;
  emit(name: string, payload?: Record<string, unknown>): void;
  on(event: RuntimeEventName, listener: (ev: RuntimeEvent) => void): () => void;
  setObjectBadge?(objectId: string, text: string | null): void;
}

export interface RoomExtensionDefinition {
  id: string;
  name: string;
  targetObjectId?: string;
  mount(ctx: RoomExtensionContext): void | (() => void);
}

export interface RuntimeCreateOptions {
  initialViewMode?: 'walk' | 'top' | 'camera';
  style?: RoomStyle;
  assetBaseUrl?: string;
  extensions?: RoomExtensionDefinition[];
  readOnly?: boolean;
  onSaveRequested?: (room: RoomDocument) => void | Promise<void>;
}

export interface RoomRuntimeHandle {
  readonly contractVersion: typeof RUNTIME_CONTRACT_VERSION;
  getSnapshot(): RoomSnapshot;
  applyPatch(patch: RoomPatch): PatchResult;
  undo(): PatchResult;
  redo(): PatchResult;
  setStyle(style: RoomStyle): Promise<void>;
  setViewMode(mode: 'walk' | 'top' | 'camera' | 'reverse'): void;
  triggerInteraction(objectId: string, payload?: Record<string, unknown>): { ok: boolean; state?: Record<string, unknown>; error?: RoomError };
  capture(view: CaptureView, options?: { width?: number; height?: number }): Promise<CaptureResult>;
  registerExtension(ext: RoomExtensionDefinition): void;
  on(event: RuntimeEventName, listener: (ev: RuntimeEvent) => void): () => void;
  dispose(): void;
}

export interface RoomRuntimeModule {
  readonly contractVersion: typeof RUNTIME_CONTRACT_VERSION;
  create(container: HTMLElement, room: RoomDocument, options?: RuntimeCreateOptions): Promise<RoomRuntimeHandle>;
}
