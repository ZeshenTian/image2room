import './style.css';
import * as THREE from 'three';
import { buildRoomObjectsGraph } from './assets.ts';
import { stock } from './catalog-bridge.ts';
import {
  buildDynamicObjectColliders,
  buildShellCollisionData,
  findSafeSeatExitPosition,
  isPlayerPositionFree,
  movePlayerWithSlide,
} from './collision.ts';
import {
  RUNTIME_CONTRACT_VERSION,
  applyRoomPatch,
  cloneRoom,
  normalizeYawDeg,
  resolveWorldTransformsZUp,
  threeToZUp,
  validateRoomDocument,
  zUpToThree,
  zUpYawDegToThreeRad,
} from './contract.ts';
import type {
  CaptureResult,
  CaptureView,
  PatchResult,
  PlayerPose,
  RoomDocument,
  RoomExtensionDefinition,
  RoomPatch,
  RoomPatchOp,
  RoomRuntimeHandle,
  RoomSnapshot,
  RoomStyle,
  RuntimeCreateOptions,
  RuntimeEvent,
  RuntimeEventName,
  Vec3,
} from './contract.ts';
import { buildRoomShell } from './shell.ts';
import type { BuiltRoomShell } from './shell.ts';
import { ProceduralTextureCache } from './textures.ts';
import { createRuntimeHud } from './ui.ts';

export interface ExtendedRoomRuntimeHandle extends RoomRuntimeHandle {
  selectObject(objectId: string | null): void;
  walkStep(forwardMeters: number, strafeMeters?: number): PlayerPose;
  setPlayerPose(pose: Partial<PlayerPose>): PlayerPose;
  replaceDocument(nextRoom: RoomDocument, label?: string): PatchResult;
  getRendererInfo(): {
    unmaskedRenderer: string;
    drawCalls: number;
    triangles: number;
    geometries: number;
    textures: number;
  };
}

function wattsToPointIntensity(watts: number): number {
  return Math.max(0.2, Math.min(18, (watts / 45) * 2.4));
}

function computePolygonBounds(poly: [number, number][]) {
  let xMin = Infinity;
  let xMax = -Infinity;
  let yMin = Infinity;
  let yMax = -Infinity;
  for (const [x, y] of poly) {
    if (x < xMin) xMin = x;
    if (x > xMax) xMax = x;
    if (y < yMin) yMin = y;
    if (y > yMax) yMax = y;
  }
  return {
    xMin,
    xMax,
    yMin,
    yMax,
    cx: (xMin + xMax) * 0.5,
    cy: (yMin + yMax) * 0.5,
    w: Math.max(1, xMax - xMin),
    d: Math.max(1, yMax - yMin),
  };
}

export async function createRoomRuntime(
  container: HTMLElement,
  initialRoom: RoomDocument,
  options: RuntimeCreateOptions = {},
): Promise<ExtendedRoomRuntimeHandle> {
  const schemaCheck = validateRoomDocument(initialRoom);
  if (!schemaCheck.ok) {
    throw new Error(`INVALID_SCHEMA: ${schemaCheck.errors.join('; ')}`);
  }

  let disposed = false;
  let room = cloneRoom(initialRoom);
  if (options.style) {
    room.meta.style = options.style;
    room.intent.style = options.style;
  }

  const undoStack: RoomDocument[] = [];
  const redoStack: RoomDocument[] = [];
  const listeners = new Map<RuntimeEventName, Set<(ev: RuntimeEvent) => void>>();
  const activeExtensions: string[] = [];
  const extensionCleanups: Array<() => void> = [];
  const objectBadges = new Map<string, string>();

  let viewMode: RoomSnapshot['view_mode'] = options.initialViewMode ?? 'walk';
  let selectedObjectId: string | null = room.objects[0]?.id ?? null;
  let preSitStandingPos: Vec3 | null = null;

  const player: PlayerPose = {
    position: [...room.camera.spawn] as Vec3,
    yaw_deg: normalizeYawDeg(room.camera.spawn_yaw_deg),
    pitch_deg: -4,
    seated_object_id: null,
  };

  function emit(type: RuntimeEventName, objectId?: string, payload?: Record<string, unknown>) {
    const ev: RuntimeEvent = { type, timestamp: Date.now(), objectId, payload };
    const set = listeners.get(type);
    if (set) {
      for (const fn of set) fn(ev);
    }
  }

  function ensureAlive() {
    if (disposed) throw new Error('DISPOSED: runtime handle has already been disposed');
  }

  const heldKeys = new Set<'w' | 'a' | 's' | 'd'>();

  const hud = createRuntimeHud(container, {
    onViewChange: (m) => handle.setViewMode(m),
    onStyleChange: (s) => {
      void handle.setStyle(s);
    },
    onUndo: () => {
      handle.undo();
    },
    onRedo: () => {
      handle.redo();
    },
    onSelectObject: (id) => {
      handle.selectObject(id);
    },
    onMoveSelected: (dx, dy) => {
      if (options.readOnly || !selectedObjectId) return;
      const res = handle.applyPatch({
        base_revision: room.meta.revision,
        request_id: `ui-move-${room.meta.revision}-${Date.now()}`,
        ops: [{ op: 'move_object', id: selectedObjectId, delta: [dx, dy, 0] }],
      });
      if (!res.ok) hud.notify(res.error?.message ?? '移动失败');
    },
    onRotateSelected: (deltaDeg) => {
      if (options.readOnly || !selectedObjectId) return;
      const res = handle.applyPatch({
        base_revision: room.meta.revision,
        request_id: `ui-rot-${room.meta.revision}-${Date.now()}`,
        ops: [{ op: 'rotate_object', id: selectedObjectId, delta_deg: deltaDeg }],
      });
      if (!res.ok) hud.notify(res.error?.message ?? '旋转失败');
    },
    onRecolorSelected: (hex, materialId) => {
      if (options.readOnly || !selectedObjectId) return;
      handle.applyPatch({
        base_revision: room.meta.revision,
        request_id: `ui-color-${room.meta.revision}-${Date.now()}`,
        ops: [{ op: 'recolor_object', id: selectedObjectId, color: hex, ...(materialId ? { material_id: materialId } : {}) }],
      });
    },
    onReplaceSelected: (catalogIdx) => {
      if (options.readOnly || !selectedObjectId) return;
      const spec = stock[catalogIdx];
      if (!spec) return;
      const res = handle.applyPatch({
        base_revision: room.meta.revision,
        request_id: `ui-replace-${room.meta.revision}-${Date.now()}`,
        ops: [
          {
            op: 'replace_asset',
            id: selectedObjectId,
            asset: { kind: 'catalog', catalog_index: catalogIdx, provider: 'builtin', license: 'MIT' },
            size: [spec.w, spec.d, spec.h],
          },
        ],
      });
      if (res.ok) hud.notify(`已替换为 ${spec.name}`);
      else hud.notify(res.error?.message ?? '替换失败');
    },
    onTriggerInteraction: (id, payload) => {
      const res = handle.triggerInteraction(id, payload);
      if (!res.ok && res.error) hud.notify(res.error.message);
    },
    onStandUp: () => {
      if (player.seated_object_id) {
        handle.triggerInteraction(player.seated_object_id, { seated: false });
      }
    },
    onExportJson: () => {
      if (options.onSaveRequested) {
        void options.onSaveRequested(cloneRoom(room));
      }
      const blob = new Blob([JSON.stringify(room, null, 2)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `${room.meta.project_id}.room.json`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
      hud.notify('已保存并导出 room.json');
    },
    onImportJson: (text) => {
      try {
        const parsed = JSON.parse(text) as RoomDocument;
        const res = handle.replaceDocument(parsed, '导入 room.json');
        if (!res.ok) hud.notify(res.error?.message ?? 'JSON 校验未通过');
      } catch {
        hud.notify('JSON 格式无效，已保留当前场景');
      }
    },
    onKeyHold: (key, active) => {
      if (active) {
        if (player.seated_object_id) {
          handle.triggerInteraction(player.seated_object_id, { seated: false });
        }
        heldKeys.add(key);
      } else {
        heldKeys.delete(key);
      }
    },
    onBadgeClick: (objectId) => {
      handle.selectObject(objectId);
      emit('interact', objectId, { source: 'badge_click' });
    },
  });

  // Initialize Three.js WebGL2 Renderer
  let renderer: THREE.WebGLRenderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas: hud.canvas,
      antialias: true,
      powerPreference: 'high-performance',
      preserveDrawingBuffer: true,
    });
  } catch (err) {
    hud.dispose();
    throw new Error(`WEBGL_UNAVAILABLE: ${err instanceof Error ? err.message : String(err)}`);
  }

  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.AgXToneMapping ?? THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.08;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;

  const scene = new THREE.Scene();
  const textures = new ProceduralTextureCache();

  const perspCam = new THREE.PerspectiveCamera(62, 1.6, 0.04, 80);
  perspCam.rotation.order = 'YXZ';
  const orthoCam = new THREE.OrthographicCamera(-4, 4, 3, -3, 0.05, 60);
  let topZoom = 1.0;

  // Lighting Rig
  const ambientLight = new THREE.AmbientLight(0xffffff, 0.45);
  const hemiLight = new THREE.HemisphereLight(0xfff6ea, 0x4b443c, 0.38);
  const sunLight = new THREE.DirectionalLight(0xfff2dc, 0.8);
  sunLight.castShadow = true;
  sunLight.shadow.mapSize.set(2048, 2048);
  sunLight.shadow.bias = -0.00035;
  sunLight.shadow.normalBias = 0.016;
  sunLight.shadow.radius = 3;
  Object.assign(sunLight.shadow.camera, { left: -6, right: 6, top: 6, bottom: -6, near: 0.2, far: 22 });
  scene.add(ambientLight, hemiLight, sunLight);

  const fixtureLights = new Map<string, THREE.PointLight | THREE.SpotLight>();

  let builtShell: BuiltRoomShell | null = null;
  let builtObjects: ReturnType<typeof buildRoomObjectsGraph> | null = null;
  let shellCollision = buildShellCollisionData(room);
  let dynamicColliders = buildDynamicObjectColliders(room);

  // Ensure initial spawn is free
  if (!isPlayerPositionFree(player.position[0], player.position[1], room, shellCollision, dynamicColliders)) {
    const b = computePolygonBounds(room.shell.polygon_xy_m);
    if (isPlayerPositionFree(b.cx, b.cy, room, shellCollision, dynamicColliders)) {
      player.position = [b.cx, b.cy, 0];
    }
  }

  function syncLighting() {
    const presetBg: Record<RoomDocument['lighting']['preset'], string> = {
      daylight: '#cfd8e2',
      evening: '#1f263b',
      night: '#101624',
      lunar: '#070b14',
    };
    scene.background = new THREE.Color(presetBg[room.lighting.preset] ?? '#1f263b');

    const windowFactor = builtShell ? builtShell.getWindowLightFactor() : 0.8;
    const curStyle = room.meta.style;
    renderer.toneMappingExposure = curStyle === 'cartoon' ? 1.16 : curStyle === 'lowpoly' ? 1.06 : 1.11;
    ambientLight.color.set(room.lighting.ambient_color);
    const styleAmbientBoost = curStyle === 'cartoon' ? 1.24 : curStyle === 'lowpoly' ? 0.92 : 1.0;
    ambientLight.intensity = room.lighting.ambient_intensity * (0.75 + 0.25 * windowFactor) * styleAmbientBoost;
    hemiLight.color.set(room.lighting.sun_color);
    hemiLight.groundColor.set(room.shell.floor.color);
    hemiLight.intensity = room.lighting.ambient_intensity * (curStyle === 'realistic' ? 0.78 : 0.58);

    const sunDir = zUpToThree(room.lighting.sun_direction);
    const dirVec = new THREE.Vector3(sunDir[0], Math.max(0.25, Math.abs(sunDir[1])), sunDir[2]).normalize();
    sunLight.position.copy(dirVec.multiplyScalar(9));
    sunLight.color.set(room.lighting.sun_color);
    sunLight.intensity = room.lighting.sun_intensity * windowFactor * (curStyle === 'lowpoly' ? 1.18 : 1.0);

    const activeIds = new Set(room.lighting.lights.map((l) => l.id));
    for (const [id, l] of fixtureLights) {
      if (!activeIds.has(id)) {
        scene.remove(l);
        l.dispose();
        fixtureLights.delete(id);
      }
    }

    room.lighting.lights.forEach((spec, idx) => {
      let light = fixtureLights.get(spec.id);
      if (!light) {
        if (spec.kind === 'spot') {
          const sp = new THREE.SpotLight(spec.color, 1, 12, Math.PI / 3, 0.45, 1.4);
          light = sp;
        } else {
          const pt = new THREE.PointLight(spec.color, 1, 11, 1.45);
          light = pt;
        }
        if (idx < 4) {
          light.castShadow = true;
          light.shadow.mapSize.set(512, 512);
          light.shadow.bias = -0.0006;
        }
        scene.add(light);
        fixtureLights.set(spec.id, light);
      }
      light.color.set(spec.color);
      light.position.set(...zUpToThree(spec.position));
      light.intensity = spec.on ? wattsToPointIntensity(spec.watts) : 0;
    });
  }

  function rebuildSceneGraph() {
    if (builtShell) {
      scene.remove(builtShell.group);
      builtShell.dispose();
    }
    if (builtObjects) {
      scene.remove(builtObjects.rootGroup);
      builtObjects.dispose();
    }

    const claimedOpenings = new Set<string>();
    for (const obj of room.objects) {
      if (typeof obj.interaction?.state.opening_id === 'string') {
        claimedOpenings.add(obj.interaction.state.opening_id);
      }
    }

    builtShell = buildRoomShell(room, room.meta.style, textures, claimedOpenings);
    scene.add(builtShell.group);

    builtObjects = buildRoomObjectsGraph(room, room.meta.style, textures);
    scene.add(builtObjects.rootGroup);

    shellCollision = buildShellCollisionData(room);
    dynamicColliders = buildDynamicObjectColliders(room);
    syncLighting();
    syncSelectionHighlight();
    syncHud();
  }

  function syncSelectionHighlight() {
    if (!builtObjects) return;
    builtObjects.selectionRing.visible = false;
    if (selectedObjectId && builtObjects.nodes.has(selectedObjectId)) {
      builtObjects.nodes.get(selectedObjectId)!.setSelected(true);
    }
  }

  function syncHud() {
    hud.sync({
      room,
      viewMode,
      style: room.meta.style,
      selectedObjectId,
      seatedObjectId: player.seated_object_id,
      canUndo: undoStack.length > 0,
      canRedo: redoStack.length > 0,
      readOnly: !!options.readOnly,
    });
  }

  function configureCameraForView(
    mode: 'walk' | 'top' | 'camera' | 'reverse' | 'front',
    aspect: number,
  ): THREE.Camera {
    const b = computePolygonBounds(room.shell.polygon_xy_m);
    if (builtShell) {
      builtShell.ceilingGroup.visible = mode !== 'top';
    }

    if (mode === 'top') {
      const margin = 0.65;
      const spanW = (b.w + room.shell.wall_thickness_m * 2 + margin * 2) / topZoom;
      const spanD = (b.d + room.shell.wall_thickness_m * 2 + margin * 2) / topZoom;
      const viewW = Math.max(spanW, spanD * aspect);
      const viewH = viewW / aspect;
      orthoCam.left = -viewW * 0.5;
      orthoCam.right = viewW * 0.5;
      orthoCam.top = viewH * 0.5;
      orthoCam.bottom = -viewH * 0.5;
      const center3 = zUpToThree([b.cx, b.cy, 0]);
      orthoCam.position.set(center3[0], room.shell.height_m + 8, center3[2]);
      orthoCam.up.set(0, 0, -1); // North (+Y in Z-up = -Z in Three.js) points UP on screen
      orthoCam.lookAt(center3[0], 0, center3[2]);
      orthoCam.updateProjectionMatrix();
      return orthoCam;
    }

    perspCam.aspect = aspect;
    if (mode === 'camera' || mode === 'front') {
      const baseFovRad = THREE.MathUtils.degToRad(room.camera.fov_deg);
      const widen = aspect < room.camera.aspect ? Math.min(1.45, room.camera.aspect / aspect) : 1;
      perspCam.fov = THREE.MathUtils.clamp(
        THREE.MathUtils.radToDeg(2 * Math.atan(Math.tan(baseFovRad * 0.5) * widen)),
        35,
        102,
      );
      perspCam.position.set(...zUpToThree(room.camera.eye));
      perspCam.lookAt(...zUpToThree(room.camera.target));
      perspCam.updateProjectionMatrix();
      return perspCam;
    }

    if (mode === 'reverse') {
      // Opposite interior corner/wall looking back toward original camera zone, avoiding tall props near lens
      const margin = 0.38;
      let revX = THREE.MathUtils.clamp(2 * b.cx - room.camera.eye[0], b.xMin + margin, b.xMax - margin);
      let revY = THREE.MathUtils.clamp(2 * b.cy - room.camera.eye[1], b.yMin + margin, b.yMax - margin);
      const revZ = THREE.MathUtils.clamp(room.camera.eye[2], 1.38, room.shell.height_m - 0.38);

      const tallColliders = dynamicColliders.filter((c) => c.zMax >= 1.05);
      const clearanceFromTall = (px: number, py: number) => {
        let minClear = Infinity;
        for (const c of tallColliders) {
          const d = Math.hypot(px - c.cx, py - c.cy) - Math.max(c.halfW, c.halfD);
          if (d < minClear) minClear = d;
        }
        return minClear;
      };
      if (clearanceFromTall(revX, revY) < 0.48) {
        let bestScore = -Infinity;
        for (const ox of [-0.9, -0.5, 0, 0.5, 0.9]) {
          for (const oy of [-0.4, 0, 0.3]) {
            const cx = THREE.MathUtils.clamp(b.cx + ox, b.xMin + margin, b.xMax - margin);
            const cy = THREE.MathUtils.clamp(revY + oy, b.cy, b.yMax - margin);
            const clear = Math.min(0.95, clearanceFromTall(cx, cy));
            const distFromEye = Math.hypot(cx - room.camera.eye[0], cy - room.camera.eye[1]);
            const score = clear * 2.2 + distFromEye * 0.35;
            if (score > bestScore) {
              bestScore = score;
              revX = cx;
              revY = cy;
            }
          }
        }
      }

      const tgtX = THREE.MathUtils.clamp(room.camera.eye[0] * 0.5 + b.cx * 0.5, b.xMin + 0.2, b.xMax - 0.2);
      const tgtY = THREE.MathUtils.clamp(room.camera.eye[1] * 0.85 + b.cy * 0.15, b.yMin + 0.1, b.yMax - 0.1);
      perspCam.fov = aspect < 1 ? 82 : 66;
      perspCam.position.set(...zUpToThree([revX, revY, revZ]));
      perspCam.lookAt(...zUpToThree([tgtX, tgtY, 1.02]));
      perspCam.updateProjectionMatrix();
      return perspCam;
    }

    // Default: 'walk' first-person camera
    perspCam.fov = aspect < 0.9 ? 82 : 68;
    const eyeHeightZ = player.seated_object_id ? player.position[2] + 0.72 : player.position[2] + 1.52;
    perspCam.position.set(...zUpToThree([player.position[0], player.position[1], eyeHeightZ]));
    // yaw_deg = 0 faces +Y in Z-up => -Z in Three.js, which is rotation.y = 0 in Three.js!
    perspCam.rotation.set(
      THREE.MathUtils.degToRad(player.pitch_deg),
      zUpYawDegToThreeRad(player.yaw_deg),
      0,
      'YXZ',
    );
    perspCam.updateProjectionMatrix();
    return perspCam;
  }

  function updateBadgeProjections(activeCam: THREE.Camera, widthPx: number, heightPx: number) {
    if (objectBadges.size === 0) {
      hud.updateBadges([]);
      return;
    }
    const worldMap = resolveWorldTransformsZUp(room.objects);
    const items: Array<{ objectId: string; text: string; x: number; y: number; visible: boolean }> = [];
    const proj = new THREE.Vector3();
    for (const [objectId, text] of objectBadges) {
      const w = worldMap.get(objectId);
      if (!w) continue;
      const topZUp: Vec3 = [w.position[0], w.position[1], w.position[2] + w.size[2] + 0.22];
      proj.set(...zUpToThree(topZUp)).project(activeCam);
      const inFront = proj.z >= -1 && proj.z <= 1;
      const x = (proj.x * 0.5 + 0.5) * widthPx;
      const y = (-proj.y * 0.5 + 0.5) * heightPx;
      items.push({
        objectId,
        text,
        x,
        y,
        visible: inFront && x >= -40 && x <= widthPx + 40 && y >= -20 && y <= heightPx + 40,
      });
    }
    hud.updateBadges(items);
  }

  function getCanvasMetrics() {
    const w = Math.max(1, hud.canvas.clientWidth || container.clientWidth || 1280);
    const h = Math.max(1, hud.canvas.clientHeight || container.clientHeight || 800);
    return { w, h, aspect: w / h };
  }

  function syncRendererSize() {
    const { w, h } = getCanvasMetrics();
    renderer.setPixelRatio(Math.min(typeof devicePixelRatio === 'number' ? devicePixelRatio : 1, 2));
    renderer.setSize(w, h, false);
  }

  function renderSingleFrame() {
    if (disposed) return;
    const { w, h, aspect } = getCanvasMetrics();
    const cam = configureCameraForView(viewMode, aspect);
    renderer.render(scene, cam);
    updateBadgeProjections(cam, w, h);
  }

  // Pointer & Keyboard Controls (Look, Click-Pick, Top-View Drag-to-Move, WASD)
  const raycaster = new THREE.Raycaster();
  const floorPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
  let pointerState: {
    id: number;
    startX: number;
    startY: number;
    moved: boolean;
    draggingObjectId: string | null;
    dragStartObjPos: Vec3 | null;
    dragStartFloorHit: THREE.Vector3 | null;
  } | null = null;

  function pickObjectAtClientXY(clientX: number, clientY: number, cam: THREE.Camera): string | null {
    const rect = hud.canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const ndc = new THREE.Vector2(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -(((clientY - rect.top) / rect.height) * 2 - 1),
    );
    raycaster.setFromCamera(ndc, cam);
    const targets: THREE.Object3D[] = [];
    if (builtObjects) targets.push(builtObjects.rootGroup);
    if (builtShell) {
      for (const ctrl of builtShell.openingControls.values()) {
        targets.push(ctrl.interactiveGroup);
      }
    }
    const hits = raycaster.intersectObjects(targets, true);
    for (const hit of hits) {
      let cur: THREE.Object3D | null = hit.object;
      while (cur) {
        if (typeof cur.userData?.objectId === 'string') {
          return cur.userData.objectId;
        }
        cur = cur.parent;
      }
    }
    return null;
  }

  hud.canvas.addEventListener('pointerdown', (e) => {
    hud.canvas.focus();
    const { aspect } = getCanvasMetrics();
    const cam = configureCameraForView(viewMode, aspect);
    let draggingObjectId: string | null = null;
    let dragStartObjPos: Vec3 | null = null;
    let dragStartFloorHit: THREE.Vector3 | null = null;

    if (viewMode === 'top' && !options.readOnly) {
      const picked = pickObjectAtClientXY(e.clientX, e.clientY, cam);
      if (picked && room.objects.some((o) => o.id === picked)) {
        handle.selectObject(picked);
        const obj = room.objects.find((o) => o.id === picked)!;
        if (!obj.parent) {
          const hitPt = new THREE.Vector3();
          if (raycaster.ray.intersectPlane(floorPlane, hitPt)) {
            draggingObjectId = picked;
            dragStartObjPos = [...obj.position] as Vec3;
            dragStartFloorHit = hitPt;
          }
        }
      }
    }

    pointerState = {
      id: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      moved: false,
      draggingObjectId,
      dragStartObjPos,
      dragStartFloorHit,
    };
    try {
      hud.canvas.setPointerCapture(e.pointerId);
    } catch {
      /* synthetic event without active pointerId */
    }
  });

  hud.canvas.addEventListener('pointermove', (e) => {
    if (!pointerState || pointerState.id !== e.pointerId) return;
    const dx = e.clientX - pointerState.startX;
    const dy = e.clientY - pointerState.startY;
    if (Math.hypot(dx, dy) > 4) pointerState.moved = true;

    if (pointerState.draggingObjectId && pointerState.dragStartObjPos && pointerState.dragStartFloorHit && viewMode === 'top') {
      const rect = hud.canvas.getBoundingClientRect();
      const { aspect } = getCanvasMetrics();
      const cam = configureCameraForView('top', aspect);
      const ndc = new THREE.Vector2(
        ((e.clientX - rect.left) / rect.width) * 2 - 1,
        -(((e.clientY - rect.top) / rect.height) * 2 - 1),
      );
      raycaster.setFromCamera(ndc, cam);
      const curHit = new THREE.Vector3();
      if (raycaster.ray.intersectPlane(floorPlane, curHit)) {
        const deltaThree: Vec3 = [
          curHit.x - pointerState.dragStartFloorHit.x,
          0,
          curHit.z - pointerState.dragStartFloorHit.z,
        ];
        const deltaZUp = threeToZUp(deltaThree);
        const node = builtObjects?.nodes.get(pointerState.draggingObjectId);
        if (node) {
          const previewPos: Vec3 = [
            +(pointerState.dragStartObjPos[0] + deltaZUp[0]).toFixed(3),
            +(pointerState.dragStartObjPos[1] + deltaZUp[1]).toFixed(3),
            pointerState.dragStartObjPos[2],
          ];
          node.group.position.set(...zUpToThree(previewPos));
          node.setSelected(true);
          renderSingleFrame();
        }
      }
      return;
    }

    if (viewMode === 'walk') {
      player.yaw_deg = normalizeYawDeg(player.yaw_deg - e.movementX * 0.22);
      player.pitch_deg = THREE.MathUtils.clamp(player.pitch_deg - e.movementY * 0.18, -75, 75);
      renderSingleFrame();
    }
  });

  const finishPointer = (e: PointerEvent) => {
    if (!pointerState || pointerState.id !== e.pointerId) return;
    const st = pointerState;
    pointerState = null;

    if (st.draggingObjectId && st.dragStartObjPos && st.moved) {
      const node = builtObjects?.nodes.get(st.draggingObjectId);
      if (node) {
        const endZUp = threeToZUp([node.group.position.x, node.group.position.y, node.group.position.z]);
        const nextPos: Vec3 = [+endZUp[0].toFixed(3), +endZUp[1].toFixed(3), st.dragStartObjPos[2]];
        handle.applyPatch({
          base_revision: room.meta.revision,
          request_id: `drag-${st.draggingObjectId}-${room.meta.revision}-${Date.now()}`,
          ops: [{ op: 'move_object', id: st.draggingObjectId, position: nextPos }],
        });
      }
      return;
    }

    if (!st.moved) {
      const { aspect } = getCanvasMetrics();
      const cam = configureCameraForView(viewMode, aspect);
      const picked = pickObjectAtClientXY(e.clientX, e.clientY, cam);
      if (picked) {
        if (room.objects.some((o) => o.id === picked)) {
          handle.selectObject(picked);
        } else if (builtShell?.openingControls.has(picked)) {
          handle.triggerInteraction(picked);
        }
      }
    }
  };
  hud.canvas.addEventListener('pointerup', finishPointer);
  hud.canvas.addEventListener('pointercancel', finishPointer);

  hud.canvas.addEventListener('dblclick', (e) => {
    const { aspect } = getCanvasMetrics();
    const cam = configureCameraForView(viewMode, aspect);
    const picked = pickObjectAtClientXY(e.clientX, e.clientY, cam);
    if (picked) handle.triggerInteraction(picked);
  });

  hud.canvas.addEventListener(
    'wheel',
    (e) => {
      if (viewMode === 'top') {
        e.preventDefault();
        topZoom = THREE.MathUtils.clamp(topZoom * (e.deltaY > 0 ? 0.92 : 1.08), 0.55, 2.8);
        renderSingleFrame();
      }
    },
    { passive: false },
  );

  const onKeyDown = (e: KeyboardEvent) => {
    if (disposed) return;
    const tag = (e.target as HTMLElement | null)?.tagName;
    if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;

    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') {
      e.preventDefault();
      if (e.shiftKey) handle.redo();
      else handle.undo();
      return;
    }
    if (e.key === 'Escape' || (e.key === ' ' && player.seated_object_id)) {
      if (player.seated_object_id) {
        e.preventDefault();
        handle.triggerInteraction(player.seated_object_id, { seated: false });
      }
      return;
    }
    const lower = e.key.toLowerCase();
    if (lower === 'w' || e.key === 'ArrowUp') heldKeys.add('w');
    else if (lower === 's' || e.key === 'ArrowDown') heldKeys.add('s');
    else if (lower === 'a' || e.key === 'ArrowLeft') heldKeys.add('a');
    else if (lower === 'd' || e.key === 'ArrowRight') heldKeys.add('d');
    else if (lower === 'e' && selectedObjectId) handle.triggerInteraction(selectedObjectId);

    if (player.seated_object_id && heldKeys.size > 0) {
      handle.triggerInteraction(player.seated_object_id, { seated: false });
    }
  };

  const onKeyUp = (e: KeyboardEvent) => {
    const lower = e.key.toLowerCase();
    if (lower === 'w' || e.key === 'ArrowUp') heldKeys.delete('w');
    else if (lower === 's' || e.key === 'ArrowDown') heldKeys.delete('s');
    else if (lower === 'a' || e.key === 'ArrowLeft') heldKeys.delete('a');
    else if (lower === 'd' || e.key === 'ArrowRight') heldKeys.delete('d');
  };

  const onBlur = () => heldKeys.clear();
  window.addEventListener('keydown', onKeyDown);
  window.addEventListener('keyup', onKeyUp);
  window.addEventListener('blur', onBlur);

  function stepWalkMovement(forwardMeters: number, strafeMeters = 0): PlayerPose {
    if (Math.abs(forwardMeters) < 1e-6 && Math.abs(strafeMeters) < 1e-6) return structuredClone(player);
    if (player.seated_object_id) {
      handle.triggerInteraction(player.seated_object_id, { seated: false });
    }
    // In Z-up: yaw_deg = 0 faces +Y => forward = (-sin(yaw), cos(yaw)), right = (cos(yaw), sin(yaw))
    const rad = (player.yaw_deg * Math.PI) / 180;
    const fwdX = -Math.sin(rad);
    const fwdY = Math.cos(rad);
    const rightX = Math.cos(rad);
    const rightY = Math.sin(rad);
    const dx = fwdX * forwardMeters + rightX * strafeMeters;
    const dy = fwdY * forwardMeters + rightY * strafeMeters;
    player.position = movePlayerWithSlide(player.position, dx, dy, room, shellCollision, dynamicColliders);
    renderSingleFrame();
    return structuredClone(player);
  }

  let prevTime = performance.now();
  renderer.setAnimationLoop((now) => {
    if (disposed) return;
    const dt = Math.min(0.05, Math.max(0.001, (now - prevTime) / 1000));
    prevTime = now;
    if (viewMode === 'walk' && heldKeys.size > 0) {
      const f = Number(heldKeys.has('w')) - Number(heldKeys.has('s'));
      const r = Number(heldKeys.has('d')) - Number(heldKeys.has('a'));
      if (f !== 0 || r !== 0) {
        const len = Math.hypot(f, r);
        const speed = 2.05 * dt;
        stepWalkMovement((f / len) * speed, (r / len) * speed);
      }
    }
  });

  const resizeObs = new ResizeObserver(() => {
    if (disposed) return;
    syncRendererSize();
    renderSingleFrame();
  });
  resizeObs.observe(hud.rootEl);

  function applyStateSyncFromRoom(prevRoom: RoomDocument, nextRoom: RoomDocument) {
    const structuralChange =
      prevRoom.meta.style !== nextRoom.meta.style ||
      prevRoom.objects.length !== nextRoom.objects.length ||
      prevRoom.objects.some((o, idx) => {
        const n = nextRoom.objects[idx];
        return (
          !n ||
          o.id !== n.id ||
          o.color !== n.color ||
          o.material_id !== n.material_id ||
          JSON.stringify(o.size) !== JSON.stringify(n.size) ||
          JSON.stringify(o.asset) !== JSON.stringify(n.asset)
        );
      });

    room = nextRoom;
    if (structuralChange || !builtObjects || !builtShell) {
      rebuildSceneGraph();
    } else {
      for (const obj of room.objects) {
        const node = builtObjects.nodes.get(obj.id);
        if (node) {
          node.updateTransform(obj);
          node.updateInteraction(obj, room);
        }
      }
      for (const op of room.shell.openings) {
        if (op.interactive && builtShell.openingControls.has(op.id)) {
          builtShell.openingControls.get(op.id)!.setOpenRatio(op.interactive.open_ratio);
        }
      }
      shellCollision = buildShellCollisionData(room);
      dynamicColliders = buildDynamicObjectColliders(room);
      syncLighting();
      syncSelectionHighlight();
      syncHud();
    }
    renderSingleFrame();
  }

  const handle: ExtendedRoomRuntimeHandle = {
    contractVersion: RUNTIME_CONTRACT_VERSION,

    getSnapshot(): RoomSnapshot {
      ensureAlive();
      return {
        contract_version: RUNTIME_CONTRACT_VERSION,
        revision: room.meta.revision,
        style: room.meta.style,
        view_mode: viewMode,
        selected_object_id: selectedObjectId,
        player: structuredClone(player),
        room: cloneRoom(room),
        active_extensions: [...activeExtensions],
      };
    },

    applyPatch(patch: RoomPatch): PatchResult {
      ensureAlive();
      const res = applyRoomPatch(room, patch);
      if (res.ok && res.applied_ops > 0) {
        const prev = cloneRoom(room);
        undoStack.push(prev);
        if (undoStack.length > 80) undoStack.shift();
        redoStack.length = 0;
        applyStateSyncFromRoom(prev, res.room);
        emit('patch', undefined, { revision: room.meta.revision, applied_ops: res.applied_ops });
      }
      return {
        ok: res.ok,
        revision: room.meta.revision,
        room: cloneRoom(room),
        applied_ops: res.applied_ops,
        error: res.error,
      };
    },

    undo(): PatchResult {
      ensureAlive();
      const prev = undoStack.pop();
      if (!prev) {
        return {
          ok: false,
          revision: room.meta.revision,
          room: cloneRoom(room),
          applied_ops: 0,
          error: { code: 'INVALID_PATCH', message: '没有可撤销的操作' },
        };
      }
      const cur = cloneRoom(room);
      redoStack.push(cur);
      applyStateSyncFromRoom(cur, prev);
      emit('patch', undefined, { revision: room.meta.revision, undo: true });
      return { ok: true, revision: room.meta.revision, room: cloneRoom(room), applied_ops: 1 };
    },

    redo(): PatchResult {
      ensureAlive();
      const next = redoStack.pop();
      if (!next) {
        return {
          ok: false,
          revision: room.meta.revision,
          room: cloneRoom(room),
          applied_ops: 0,
          error: { code: 'INVALID_PATCH', message: '没有可重做的操作' },
        };
      }
      const cur = cloneRoom(room);
      undoStack.push(cur);
      applyStateSyncFromRoom(cur, next);
      emit('patch', undefined, { revision: room.meta.revision, redo: true });
      return { ok: true, revision: room.meta.revision, room: cloneRoom(room), applied_ops: 1 };
    },

    async setStyle(style: RoomStyle): Promise<void> {
      ensureAlive();
      const res = handle.applyPatch({
        base_revision: room.meta.revision,
        request_id: `style-${room.meta.revision}-${style}-${Date.now()}`,
        ops: [{ op: 'set_style', style }],
      });
      if (!res.ok) {
        throw new Error(res.error?.message ?? `Failed to switch style to ${style}`);
      }
      emit('style_change', undefined, { style });
    },

    setViewMode(mode): void {
      ensureAlive();
      viewMode = mode;
      heldKeys.clear();
      syncHud();
      renderSingleFrame();
      emit('view_change', undefined, { mode });
    },

    selectObject(objectId: string | null): void {
      ensureAlive();
      selectedObjectId = objectId;
      syncSelectionHighlight();
      syncHud();
      renderSingleFrame();
      emit('select', objectId ?? undefined, { selectedObjectId });
    },

    triggerInteraction(objectId, payload = {}) {
      ensureAlive();
      const obj = room.objects.find((o) => o.id === objectId);

      // Support triggering shell-owned interactive openings directly by opening ID
      if (!obj) {
        const opening = room.shell.openings.find((o) => o.id === objectId);
        if (opening?.interactive) {
          const linkedObj = room.objects.find((o) => o.interaction?.state.opening_id === opening.id);
          if (linkedObj) {
            return handle.triggerInteraction(linkedObj.id, payload);
          }
          const curRatio = opening.interactive.open_ratio;
          const nextRatio =
            typeof payload.open_ratio === 'number'
              ? Math.max(0, Math.min(1, payload.open_ratio))
              : curRatio > 0.5
                ? 0
                : 1;
          const res = handle.applyPatch({
            base_revision: room.meta.revision,
            request_id: `interact-opening-${room.meta.revision}-${objectId}-${Date.now()}`,
            ops: [{ op: 'set_opening_state', id: opening.id, open_ratio: nextRatio }],
          });
          if (!res.ok) return { ok: false, error: res.error };
          const state = { open_ratio: nextRatio, type: opening.interactive.type };
          emit('interact', objectId, state);
          return { ok: true, state };
        }
        return { ok: false, error: { code: 'UNKNOWN_OBJECT', message: `Unknown object ${objectId}` } };
      }

      if (!obj.interaction) {
        // Allow registered extensions targeted at this object to receive interaction triggers even without built-in interaction
        if (Object.keys(payload).length > 0 || objectBadges.has(objectId)) {
          emit('interact', objectId, payload);
          return { ok: true, state: { ...payload } };
        }
        return { ok: false, error: { code: 'INVALID_PATCH', message: `Object ${objectId} is not interactive` } };
      }

      // Forward extension-specific payloads (e.g. Pomodoro actions) without unintentionally toggling built-in drawer/light state
      const builtInKeys = new Set(['on', 'open_ratio', 'seated']);
      const payloadKeys = Object.keys(payload);
      if (payloadKeys.length > 0 && !payloadKeys.some((k) => builtInKeys.has(k)) && obj.interaction.kind !== 'custom') {
        emit('interact', objectId, payload);
        return { ok: true, state: { ...obj.interaction.state, ...payload } };
      }

      const nextState: Record<string, unknown> = { ...obj.interaction.state };
      const ops: RoomPatchOp[] = [];

      if (obj.interaction.kind === 'light') {
        const nextOn = typeof payload.on === 'boolean' ? payload.on : !nextState.on;
        nextState.on = nextOn;
        ops.push({ op: 'set_interaction', id: objectId, state: nextState });
        // Also sync any fixture-linked light if light_id wasn't explicitly set
        for (const l of room.lighting.lights) {
          if (l.fixture_object_id === objectId && l.id !== obj.interaction.light_id) {
            ops.push({ op: 'set_lighting', light_id: l.id, on: nextOn });
          }
        }
      } else if (
        obj.interaction.kind === 'curtain' ||
        obj.interaction.kind === 'door' ||
        obj.interaction.kind === 'drawer'
      ) {
        const curRatio = typeof nextState.open_ratio === 'number' ? nextState.open_ratio : 0;
        const nextRatio =
          typeof payload.open_ratio === 'number'
            ? Math.max(0, Math.min(1, payload.open_ratio))
            : curRatio > 0.5
              ? 0
              : 1;
        nextState.open_ratio = nextRatio;
        ops.push({ op: 'set_interaction', id: objectId, state: nextState });
        if (typeof nextState.opening_id === 'string') {
          const linkedOp = room.shell.openings.find((o) => o.id === nextState.opening_id);
          if (linkedOp?.interactive) {
            ops.push({ op: 'set_opening_state', id: linkedOp.id, open_ratio: nextRatio });
          }
        }
      } else if (obj.interaction.kind === 'seat') {
        const currentlySeatedHere = player.seated_object_id === objectId;
        const nextSeated = typeof payload.seated === 'boolean' ? payload.seated : !currentlySeatedHere;

        // Unseat any previously occupied seat if transferring directly
        if (nextSeated && player.seated_object_id && player.seated_object_id !== objectId) {
          const prevSeat = room.objects.find((o) => o.id === player.seated_object_id);
          if (prevSeat?.interaction) {
            ops.push({
              op: 'set_interaction',
              id: prevSeat.id,
              state: { ...prevSeat.interaction.state, seated: false },
            });
          }
        }

        nextState.seated = nextSeated;
        ops.push({ op: 'set_interaction', id: objectId, state: nextState });

        const worldMap = resolveWorldTransformsZUp(room.objects);
        const seatWorld = worldMap.get(objectId);
        if (seatWorld) {
          const rad = (seatWorld.yaw_deg * Math.PI) / 180;
          const c = Math.cos(rad);
          const s = Math.sin(rad);

          if (nextSeated) {
            if (!player.seated_object_id) {
              preSitStandingPos = [...player.position] as Vec3;
            }
            const off = obj.interaction.seat_offset ?? [0, 0.05, 0.45];
            player.position = [
              seatWorld.position[0] + off[0] * c - off[1] * s,
              seatWorld.position[1] + off[0] * s + off[1] * c,
              seatWorld.position[2] + off[2],
            ];
            player.yaw_deg = normalizeYawDeg(seatWorld.yaw_deg);
            player.pitch_deg = -4;
            player.seated_object_id = objectId;
          } else {
            const exitOff = obj.interaction.exit_offset ?? [0, seatWorld.size[1] * 0.5 + 0.45, 0];
            const preferredWorld: Vec3 = [
              seatWorld.position[0] + exitOff[0] * c - exitOff[1] * s,
              seatWorld.position[1] + exitOff[0] * s + exitOff[1] * c,
              0,
            ];
            player.seated_object_id = null;
            player.position = findSafeSeatExitPosition(
              objectId,
              preferredWorld,
              preSitStandingPos,
              room,
              shellCollision,
              dynamicColliders,
            );
            preSitStandingPos = null;
          }
        }
      } else {
        Object.assign(nextState, payload);
        ops.push({ op: 'set_interaction', id: objectId, state: nextState });
      }

      const patchRes = handle.applyPatch({
        base_revision: room.meta.revision,
        request_id: `interact-${room.meta.revision}-${objectId}-${Date.now()}`,
        ops,
      });
      if (!patchRes.ok) {
        return { ok: false, error: patchRes.error };
      }
      emit('interact', objectId, nextState);
      return { ok: true, state: nextState };
    },

    async capture(view: CaptureView, captureOpts = {}): Promise<CaptureResult> {
      ensureAlive();
      const prevSize = renderer.getSize(new THREE.Vector2());
      const prevPr = renderer.getPixelRatio();
      const targetW = captureOpts.width ?? Math.max(640, Math.round(prevSize.x || 1280));
      const targetH = captureOpts.height ?? Math.max(400, Math.round(prevSize.y || 800));
      const ringWasVisible = builtObjects?.selectionRing.visible ?? false;
      if (builtObjects && view !== 'current') {
        builtObjects.selectionRing.visible = false;
      }

      renderer.setPixelRatio(1);
      renderer.setSize(targetW, targetH, false);
      const camMode = view === 'current' ? viewMode : view;
      const cam = configureCameraForView(camMode, targetW / targetH);
      renderer.render(scene, cam);
      const dataUrl = hud.canvas.toDataURL('image/png');

      // Restore interactive viewport state
      if (builtObjects) builtObjects.selectionRing.visible = ringWasVisible;
      renderer.setPixelRatio(prevPr);
      renderer.setSize(Math.max(1, prevSize.x), Math.max(1, prevSize.y), false);
      renderSingleFrame();

      return {
        view,
        width: targetW,
        height: targetH,
        dataUrl,
      };
    },

    registerExtension(ext: RoomExtensionDefinition): void {
      ensureAlive();
      if (activeExtensions.includes(ext.id)) return;
      activeExtensions.push(ext.id);
      try {
        const cleanup = ext.mount({
          getRoom: () => cloneRoom(room),
          getObject: (id) => {
            const found = room.objects.find((o) => o.id === id);
            return found ? structuredClone(found) : undefined;
          },
          applyPatch: (ops, reqId) =>
            handle.applyPatch({
              base_revision: room.meta.revision,
              request_id: reqId ?? `ext-${ext.id}-${room.meta.revision}-${Date.now()}`,
              ops,
            }),
          emit: (name, payload) =>
            emit('extension_event', ext.targetObjectId, {
              extensionId: ext.id,
              name,
              ...(payload ?? {}),
            }),
          on: handle.on,
          setObjectBadge: (objectId, text) => {
            if (text === null || text === '') objectBadges.delete(objectId);
            else objectBadges.set(objectId, text);
            renderSingleFrame();
          },
        });
        if (typeof cleanup === 'function') extensionCleanups.push(cleanup);
      } catch (err) {
        emit('error', ext.targetObjectId, {
          code: 'EXTENSION_ERROR',
          message: err instanceof Error ? err.message : String(err),
        });
      }
      renderSingleFrame();
    },

    on(event, listener) {
      let set = listeners.get(event);
      if (!set) {
        set = new Set();
        listeners.set(event, set);
      }
      set.add(listener);
      return () => set!.delete(listener);
    },

    walkStep(forwardMeters: number, strafeMeters = 0): PlayerPose {
      ensureAlive();
      return stepWalkMovement(forwardMeters, strafeMeters);
    },

    setPlayerPose(pose: Partial<PlayerPose>): PlayerPose {
      ensureAlive();
      if (pose.position) player.position = [pose.position[0], pose.position[1], pose.position[2]];
      if (typeof pose.yaw_deg === 'number') player.yaw_deg = normalizeYawDeg(pose.yaw_deg);
      if (typeof pose.pitch_deg === 'number') player.pitch_deg = THREE.MathUtils.clamp(pose.pitch_deg, -80, 80);
      if (pose.seated_object_id !== undefined) player.seated_object_id = pose.seated_object_id;
      syncHud();
      renderSingleFrame();
      return structuredClone(player);
    },

    replaceDocument(nextRoom: RoomDocument, label = '导入场景'): PatchResult {
      ensureAlive();
      const valid = validateRoomDocument(nextRoom);
      if (!valid.ok) {
        return {
          ok: false,
          revision: room.meta.revision,
          room: cloneRoom(room),
          applied_ops: 0,
          error: { code: 'INVALID_SCHEMA', message: valid.errors.join('; ') },
        };
      }
      const prev = cloneRoom(room);
      undoStack.push(prev);
      redoStack.length = 0;
      const incoming = cloneRoom(nextRoom);
      player.seated_object_id = null;
      selectedObjectId = incoming.objects[0]?.id ?? null;
      applyStateSyncFromRoom(prev, incoming);
      hud.notify(`${label}成功（可撤销）`);
      emit('patch', undefined, { revision: room.meta.revision, replaced: true });
      return { ok: true, revision: room.meta.revision, room: cloneRoom(room), applied_ops: 1 };
    },

    getRendererInfo() {
      ensureAlive();
      const gl = renderer.getContext();
      const dbg = gl.getExtension('WEBGL_debug_renderer_info');
      const unmaskedRenderer = dbg ? String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL)) : String(gl.getParameter(gl.RENDERER));
      return {
        unmaskedRenderer,
        drawCalls: renderer.info.render.calls,
        triangles: renderer.info.render.triangles,
        geometries: renderer.info.memory.geometries,
        textures: renderer.info.memory.textures,
      };
    },

    dispose(): void {
      if (disposed) return;
      disposed = true;
      renderer.setAnimationLoop(null);
      resizeObs.disconnect();
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
      window.removeEventListener('blur', onBlur);
      for (const fn of extensionCleanups) {
        try {
          fn();
        } catch {
          /* ignore extension cleanup error */
        }
      }
      extensionCleanups.length = 0;
      listeners.clear();
      for (const l of fixtureLights.values()) l.dispose();
      fixtureLights.clear();
      sunLight.dispose();
      builtShell?.dispose();
      builtObjects?.dispose();
      textures.dispose();
      renderer.dispose();
      hud.dispose();
    },
  };

  rebuildSceneGraph();
  syncRendererSize();
  renderSingleFrame();

  if (options.extensions) {
    for (const ext of options.extensions) {
      handle.registerExtension(ext);
    }
  }

  emit('ready', undefined, { revision: room.meta.revision });
  return handle;
}
