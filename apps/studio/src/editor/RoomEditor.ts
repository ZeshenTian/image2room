import * as THREE from 'three';
import { TransformControls } from 'three/examples/jsm/controls/TransformControls.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/examples/jsm/libs/meshopt_decoder.module.js';
import { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js';
import type { Furniture, ScenePatchOp, SceneSpec, Vec3 } from '../types';
import type { RoomViewer } from '../viewer/RoomViewer';

interface HistoryEntry {
  label: string;
  forward: ScenePatchOp[];
  backward: ScenePatchOp[];
}

function blenderToThreePos(pos: Vec3): THREE.Vector3 {
  return new THREE.Vector3(pos[0], pos[2], -pos[1]);
}

function threeToBlenderPos(v: THREE.Vector3): Vec3 {
  return [Number(v.x.toFixed(4)), Number((-v.z).toFixed(4)), Number(Math.max(0, v.y).toFixed(4))];
}

function tintObjectMaterials(root: THREE.Object3D, hex: string): void {
  const col = new THREE.Color(hex);
  root.traverse((obj) => {
    if (!(obj instanceof THREE.Mesh)) return;
    const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
    for (const m of mats) {
      if (m instanceof THREE.MeshStandardMaterial) {
        m.color.copy(col);
        m.needsUpdate = true;
      }
    }
  });
}

function buildProceduralObject(item: Furniture): THREE.Group {
  const group = new THREE.Group();
  group.name = item.id;
  const [w, d, h] = item.dims_local_m;
  const col = new THREE.Color(item.primary_color_hex || '#B68C5C');
  const mat = new THREE.MeshStandardMaterial({ color: col, roughness: 0.55, metalness: 0.05 });
  const darkMat = new THREE.MeshStandardMaterial({ color: '#3B3A38', roughness: 0.4, metalness: 0.35 });

  if (item.category === 'coffee_table') {
    const top = new THREE.Mesh(new THREE.BoxGeometry(w, 0.05, d), mat);
    top.position.y = h - 0.025;
    group.add(top);
    for (const sx of [-1, 1]) {
      for (const sz of [-1, 1]) {
        const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.022, 0.018, h - 0.05, 10), darkMat);
        leg.position.set(sx * (w * 0.42), (h - 0.05) * 0.5, sz * (d * 0.42));
        group.add(leg);
      }
    }
  } else if (item.category === 'floor_lamp') {
    const base = new THREE.Mesh(new THREE.CylinderGeometry(w * 0.42, w * 0.45, 0.03, 18), darkMat);
    base.position.y = 0.015;
    const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.014, 0.014, h * 0.8, 12), darkMat);
    pole.position.y = h * 0.42;
    const shade = new THREE.Mesh(new THREE.CylinderGeometry(w * 0.3, w * 0.48, h * 0.22, 20), mat);
    shade.position.y = h * 0.88;
    group.add(base, pole, shade);
  } else if (item.category === 'plant') {
    const pot = new THREE.Mesh(new THREE.CylinderGeometry(w * 0.34, w * 0.26, h * 0.36, 16), new THREE.MeshStandardMaterial({ color: '#E5E2DC', roughness: 0.6 }));
    pot.position.y = h * 0.18;
    const foliage = new THREE.Mesh(new THREE.DodecahedronGeometry(Math.min(w, d) * 0.44, 1), new THREE.MeshStandardMaterial({ color: item.primary_color_hex || '#3A6B3F', roughness: 0.55 }));
    foliage.position.y = h * 0.64;
    group.add(pot, foliage);
  } else {
    // Armchair / generic clean silhouette
    const seat = new THREE.Mesh(new THREE.BoxGeometry(w, h * 0.22, d), mat);
    seat.position.y = h * 0.38;
    const back = new THREE.Mesh(new THREE.BoxGeometry(w, h * 0.52, d * 0.22), mat);
    back.position.set(0, h * 0.72, -d * 0.39);
    group.add(seat, back);
    for (const sx of [-1, 1]) {
      for (const sz of [-1, 1]) {
        const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.02, 0.016, h * 0.28, 10), darkMat);
        leg.position.set(sx * (w * 0.4), h * 0.14, sz * (d * 0.4));
        group.add(leg);
      }
    }
  }
  return group;
}

export class RoomEditor {
  private viewer: RoomViewer;
  private transform: TransformControls;
  private boxHelper: THREE.BoxHelper | null = null;
  private raycaster = new THREE.Raycaster();
  private pointer = new THREE.Vector2();
  private enabled = false;
  private selectedId: string | null = null;
  private undoStack: HistoryEntry[] = [];
  private redoStack: HistoryEntry[] = [];
  private dragStart: { pos: Vec3; yaw: number; dims: Vec3; baseScale: THREE.Vector3 } | null = null;
  private gltfLoader = new GLTFLoader();
  private onChange: () => void;
  private customAddedCount = 0;
  private hasCollision = false;

  constructor(viewer: RoomViewer, onChange: () => void) {
    this.viewer = viewer;
    this.onChange = onChange;
    this.gltfLoader.setMeshoptDecoder(MeshoptDecoder);

    this.transform = new TransformControls(viewer.camera, viewer.canvas);
    this.transform.setSize(0.75);
    const helper = this.transform.getHelper();
    helper.visible = false;
    viewer.scene.add(helper);

    this.transform.addEventListener('dragging-changed', (ev) => {
      const dragging = Boolean((ev as unknown as { value: boolean }).value);
      this.viewer.orbit.enabled = !dragging && this.enabled;
      if (dragging) {
        this.beginTransformDrag();
      } else {
        this.commitTransformDrag();
      }
    });

    this.transform.addEventListener('objectChange', () => {
      if (!this.selectedId) return;
      const obj = this.viewer.getFurnitureMap().get(this.selectedId);
      const spec = this.viewer.getSpec();
      const item = spec?.furniture.find((f) => f.id === this.selectedId);
      if (!obj || !item) return;
      // Auto floor-snap for floor-supported items
      if ((item.support_type || 'floor') === 'floor' && obj.position.y < 0.02) {
        obj.position.y = 0;
      }
      this.boxHelper?.update();
      this.recomputeCollisions();
    });

    viewer.canvas.addEventListener('pointerdown', this.handleCanvasClick);
    viewer.onFrame(() => {
      if (this.boxHelper && this.boxHelper.visible) {
        this.boxHelper.update();
      }
    });
  }

  resetForNewRoom(): void {
    this.select(null);
    this.undoStack = [];
    this.redoStack = [];
    this.hasCollision = false;
    this.onChange();
  }

  setEnabled(enabled: boolean): void {
    this.enabled = enabled;
    this.transform.getHelper().visible = enabled && this.selectedId !== null;
    if (!enabled) {
      this.transform.detach();
      if (this.boxHelper) this.boxHelper.visible = false;
    } else if (this.selectedId) {
      const obj = this.viewer.getFurnitureMap().get(this.selectedId);
      if (obj) {
        this.transform.attach(obj);
        if (this.boxHelper) this.boxHelper.visible = true;
      }
    }
    this.onChange();
  }

  setGizmoMode(mode: 'translate' | 'rotate' | 'scale'): void {
    this.transform.setMode(mode);
    // The v1 rotation contract stores yaw only.
    this.transform.showX = this.transform.showZ = mode !== 'rotate';
    this.onChange();
  }

  getSelectedId(): string | null {
    return this.selectedId;
  }

  canUndo(): boolean {
    return this.undoStack.length > 0;
  }

  canRedo(): boolean {
    return this.redoStack.length > 0;
  }

  getHasCollision(): boolean {
    return this.hasCollision;
  }

  select(id: string | null): void {
    this.selectedId = id;
    if (this.boxHelper) {
      this.viewer.scene.remove(this.boxHelper);
      this.boxHelper.dispose();
      this.boxHelper = null;
    }
    this.transform.detach();
    this.transform.getHelper().visible = false;

    if (id && this.enabled) {
      const obj = this.viewer.getFurnitureMap().get(id);
      if (obj) {
        this.transform.attach(obj);
        this.transform.getHelper().visible = true;
        this.boxHelper = new THREE.BoxHelper(obj, 0x2563eb);
        this.viewer.scene.add(this.boxHelper);
      }
    }
    this.onChange();
  }

  private handleCanvasClick = (ev: PointerEvent): void => {
    if (!this.enabled || ev.button !== 0) return;
    if (this.transform.dragging) return;
    const rect = this.viewer.canvas.getBoundingClientRect();
    this.pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
    this.pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
    this.raycaster.setFromCamera(this.pointer, this.viewer.camera);

    const targets = Array.from(this.viewer.getFurnitureMap().values());
    const hits = this.raycaster.intersectObjects(targets, true);
    if (hits.length === 0) return;

    // Walk up hierarchy to find matching registered furniture root ID
    let cur: THREE.Object3D | null = hits[0].object;
    while (cur) {
      for (const [id, root] of this.viewer.getFurnitureMap().entries()) {
        if (cur === root) {
          this.select(id);
          return;
        }
      }
      cur = cur.parent;
    }
  };

  private beginTransformDrag(): void {
    if (!this.selectedId) return;
    const spec = this.viewer.getSpec();
    const item = spec?.furniture.find((f) => f.id === this.selectedId);
    const obj = this.viewer.getFurnitureMap().get(this.selectedId);
    if (!item || !obj) return;
    this.dragStart = {
      pos: [...item.position_world_m] as Vec3,
      yaw: item.yaw_deg,
      dims: [...item.dims_local_m] as Vec3,
      baseScale: obj.scale.clone(),
    };
  }

  private commitTransformDrag(): void {
    if (!this.selectedId || !this.dragStart) return;
    const spec = this.viewer.getSpec();
    const item = spec?.furniture.find((f) => f.id === this.selectedId);
    const obj = this.viewer.getFurnitureMap().get(this.selectedId);
    if (!item || !obj) {
      this.dragStart = null;
      return;
    }

    const forward: ScenePatchOp[] = [];
    const backward: ScenePatchOp[] = [];

    const newPos = threeToBlenderPos(obj.position);
    if (Math.hypot(newPos[0] - this.dragStart.pos[0], newPos[1] - this.dragStart.pos[1], newPos[2] - this.dragStart.pos[2]) > 0.005) {
      item.position_world_m = newPos;
      forward.push({ op: 'move', id: item.id, value: newPos });
      backward.push({ op: 'move', id: item.id, value: this.dragStart.pos });
    }

    const yaw = new THREE.Euler().setFromQuaternion(obj.quaternion, 'YXZ').y;
    const newYaw = Number(THREE.MathUtils.radToDeg(yaw).toFixed(2));
    if (Math.abs(THREE.MathUtils.euclideanModulo(newYaw - this.dragStart.yaw + 180, 360) - 180) > 0.5) {
      item.yaw_deg = newYaw;
      forward.push({ op: 'rotate', id: item.id, value: newYaw });
      backward.push({ op: 'rotate', id: item.id, value: this.dragStart.yaw });
    }

    const sx = obj.scale.x / Math.max(0.01, this.dragStart.baseScale.x);
    const sy = obj.scale.y / Math.max(0.01, this.dragStart.baseScale.y);
    const sz = obj.scale.z / Math.max(0.01, this.dragStart.baseScale.z);
    if (Math.abs(sx - 1) > 0.01 || Math.abs(sy - 1) > 0.01 || Math.abs(sz - 1) > 0.01) {
      const newDims: Vec3 = [
        Number(Math.max(0.1, this.dragStart.dims[0] * sx).toFixed(4)),
        Number(Math.max(0.1, this.dragStart.dims[1] * sz).toFixed(4)),
        Number(Math.max(0.1, this.dragStart.dims[2] * sy).toFixed(4)),
      ];
      item.dims_local_m = newDims;
      forward.push({ op: 'resize', id: item.id, value: newDims });
      backward.push({ op: 'resize', id: item.id, value: this.dragStart.dims });
    }

    if (forward.length > 0) {
      this.pushHistory('Transform', forward, backward);
    }
    this.dragStart = null;
    this.recomputeCollisions();
    this.onChange();
  }

  applyTransaction(label: string, ops: ScenePatchOp[]): void {
    const spec = this.viewer.getSpec();
    if (!spec || ops.length === 0) return;
    const backward: ScenePatchOp[] = [];
    for (const op of ops) {
      const rev = this.computeInverseOp(spec, op);
      if (rev) backward.unshift(rev);
      this.executeOp(spec, op);
    }
    this.pushHistory(label, ops, backward);
    this.recomputeCollisions();
    this.onChange();
  }

  undo(): boolean {
    const entry = this.undoStack.pop();
    const spec = this.viewer.getSpec();
    if (!entry || !spec) return false;
    for (const op of entry.backward) {
      this.executeOp(spec, op);
    }
    this.redoStack.push(entry);
    this.recomputeCollisions();
    this.onChange();
    return true;
  }

  redo(): boolean {
    const entry = this.redoStack.pop();
    const spec = this.viewer.getSpec();
    if (!entry || !spec) return false;
    for (const op of entry.forward) {
      this.executeOp(spec, op);
    }
    this.undoStack.push(entry);
    this.recomputeCollisions();
    this.onChange();
    return true;
  }

  recolorTarget(target: 'selected' | 'walls' | 'floor', hex: string): void {
    if (target === 'selected') {
      if (!this.selectedId) return;
      this.applyTransaction('Recolor', [{ op: 'recolor', id: this.selectedId, value: hex }]);
    } else {
      this.applyTransaction(`Recolor ${target}`, [{ op: 'recolor', id: target, value: hex }]);
    }
  }

  deleteSelected(): void {
    if (!this.selectedId) return;
    const id = this.selectedId;
    this.select(null);
    this.applyTransaction('Delete', [{ op: 'remove', id }]);
  }

  addCatalogPreset(kind: 'coffee_table' | 'armchair' | 'floor_lamp' | 'plant'): void {
    const spec = this.viewer.getSpec();
    if (!spec) return;
    const b = spec.room_layout.bounds;
    this.customAddedCount += 1;
    const cx = Number((0.5 * (b.x_min + b.x_max) + (this.customAddedCount % 3 - 1) * 0.25).toFixed(3));
    const cy = Number((0.5 * (b.y_min + b.y_max)).toFixed(3));
    const dimsMap: Record<typeof kind, Vec3> = {
      coffee_table: [0.95, 0.55, 0.42],
      armchair: [0.72, 0.72, 0.82],
      floor_lamp: [0.36, 0.36, 1.5],
      plant: [0.46, 0.46, 0.92],
    };
    const colMap: Record<typeof kind, string> = {
      coffee_table: '#B68C5C',
      armchair: '#D8CFC2',
      floor_lamp: '#F2EFE9',
      plant: '#3A6B3F',
    };
    const newItem: Furniture = {
      id: `${kind}_added_${this.customAddedCount}`,
      category: kind,
      position_world_m: [cx, cy, 0],
      dims_local_m: dimsMap[kind],
      yaw_deg: 0,
      primary_color_hex: colMap[kind],
      support_type: 'floor',
    };
    this.applyTransaction(`Add ${kind}`, [{ op: 'add', value: newItem }]);
    this.select(newItem.id);
  }

  async importCustomGlbFile(file: File): Promise<string> {
    const spec = this.viewer.getSpec();
    if (!spec) throw new Error('No room loaded');
    const url = URL.createObjectURL(file);
    try {
      const gltf = await this.gltfLoader.loadAsync(url);
      const root = gltf.scene;
      const box = new THREE.Box3().setFromObject(root);
      const size = box.getSize(new THREE.Vector3());
      const center = box.getCenter(new THREE.Vector3());
      const maxDim = Math.max(size.x, size.y, size.z, 0.01);
      const scale = maxDim > 2.2 ? 1.0 / maxDim : 1.0;
      root.scale.multiplyScalar(scale);
      root.position.set(-center.x * scale, -box.min.y * scale, -center.z * scale);

      const wrapper = new THREE.Group();
      this.customAddedCount += 1;
      const id = `custom_glb_${this.customAddedCount}`;
      wrapper.name = id;
      wrapper.add(root);

      const b = spec.room_layout.bounds;
      const cx = Number((0.5 * (b.x_min + b.x_max)).toFixed(3));
      const cy = Number((0.5 * (b.y_min + b.y_max)).toFixed(3));
      wrapper.position.copy(blenderToThreePos([cx, cy, 0]));
      this.viewer.roomGroup.add(wrapper);
      this.viewer.getFurnitureMap().set(id, wrapper);

      const newItem: Furniture = {
        id,
        category: 'custom_glb',
        position_world_m: [cx, cy, 0],
        dims_local_m: [
          Number(Math.max(0.2, size.x * scale).toFixed(3)),
          Number(Math.max(0.2, size.z * scale).toFixed(3)),
          Number(Math.max(0.2, size.y * scale).toFixed(3)),
        ],
        yaw_deg: 0,
        support_type: 'floor',
      };
      spec.furniture.push(newItem);
      this.pushHistory('Import GLB', [{ op: 'add', value: newItem }], [{ op: 'remove', id }]);
      this.select(id);
      return id;
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  exportSceneSpec(): void {
    const spec = this.viewer.getSpec();
    if (!spec) return;
    const blob = new Blob([JSON.stringify(spec, null, 2)], { type: 'application/json' });
    this.triggerDownload(blob, `${this.viewer.getActiveRoom()?.id || 'room'}_scene_spec.json`);
  }

  async exportGlb(): Promise<void> {
    const exporter = new GLTFExporter();
    const snapshot = this.viewer.roomGroup.clone();
    snapshot.traverse((obj) => {
      if (!(obj instanceof THREE.Mesh)) return;
      const tangent = obj.geometry.getAttribute('tangent');
      if (!tangent) return;
      // Some legacy meshes contain zero tangents at degenerate UVs. Let the
      // reader derive the optional tangent basis for just these primitives.
      for (let i = 0; i < tangent.count; i++) {
        if (Math.hypot(tangent.getX(i), tangent.getY(i), tangent.getZ(i)) > 0) continue;
        obj.geometry = obj.geometry.clone();
        obj.geometry.deleteAttribute('tangent');
        break;
      }
    });
    const binary = await new Promise<ArrayBuffer>((resolve, reject) => {
      exporter.parse(
        snapshot,
        (res) => {
          if (res instanceof ArrayBuffer) resolve(res);
          else reject(new Error('Expected binary GLB output'));
        },
        (err) => reject(err),
        { binary: true }
      );
    });
    const blob = new Blob([binary], { type: 'model/gltf-binary' });
    this.triggerDownload(blob, `${this.viewer.getActiveRoom()?.id || 'room'}_edited.glb`);
  }

  private triggerDownload(blob: Blob, filename: string): void {
    const a = document.createElement('a');
    const url = URL.createObjectURL(blob);
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  private pushHistory(label: string, forward: ScenePatchOp[], backward: ScenePatchOp[]): void {
    this.undoStack.push({ label, forward, backward });
    this.redoStack = [];
    if (this.undoStack.length > 50) this.undoStack.shift();
  }

  private computeInverseOp(spec: SceneSpec, op: ScenePatchOp): ScenePatchOp | null {
    if (op.op === 'add') return { op: 'remove', id: op.value.id };
    if (op.op === 'recolor') {
      if (op.id === 'walls') {
        const w0 = spec.surfaces['wall_0'] || spec.surfaces['wall_north'];
        return { op: 'recolor', id: 'walls', value: (w0?.color_hex as string) || '#F5F3EE' };
      }
      if (op.id === 'floor') {
        return { op: 'recolor', id: 'floor', value: (spec.surfaces['floor']?.color_hex as string) || '#B68C5C' };
      }
      const it = spec.furniture.find((f) => f.id === op.id);
      if (!it) return null;
      return { op: 'recolor', id: op.id, value: it.primary_color_hex || '#FFFFFF' };
    }
    const it = spec.furniture.find((f) => f.id === op.id);
    if (!it) return null;
    if (op.op === 'move') return { op: 'move', id: op.id, value: [...it.position_world_m] as Vec3 };
    if (op.op === 'rotate') return { op: 'rotate', id: op.id, value: it.yaw_deg };
    if (op.op === 'resize') return { op: 'resize', id: op.id, value: [...it.dims_local_m] as Vec3 };
    if (op.op === 'remove') return { op: 'add', value: JSON.parse(JSON.stringify(it)) as Furniture };
    return null;
  }

  private executeOp(spec: SceneSpec, op: ScenePatchOp): void {
    const map = this.viewer.getFurnitureMap();
    if (op.op === 'add') {
      if (!spec.furniture.some((f) => f.id === op.value.id)) {
        spec.furniture.push(JSON.parse(JSON.stringify(op.value)) as Furniture);
      }
      let obj = map.get(op.value.id);
      if (!obj) {
        obj = buildProceduralObject(op.value);
        this.viewer.roomGroup.add(obj);
        map.set(op.value.id, obj);
      }
      obj.position.copy(blenderToThreePos(op.value.position_world_m));
      obj.rotation.y = THREE.MathUtils.degToRad(op.value.yaw_deg);
      obj.visible = true;
      return;
    }

    if (op.op === 'recolor') {
      if (op.id === 'walls') {
        for (const [k, v] of Object.entries(spec.surfaces)) {
          if (k.startsWith('wall_') && v && typeof v === 'object') v.color_hex = op.value;
        }
        for (const m of this.viewer.getWallMeshes()) tintObjectMaterials(m, op.value);
        return;
      }
      if (op.id === 'floor') {
        if (spec.surfaces['floor']) spec.surfaces['floor'].color_hex = op.value;
        for (const m of this.viewer.getFloorMeshes()) tintObjectMaterials(m, op.value);
        return;
      }
      const it = spec.furniture.find((f) => f.id === op.id);
      if (it) it.primary_color_hex = op.value;
      const obj = map.get(op.id);
      if (obj) tintObjectMaterials(obj, op.value);
      return;
    }

    const it = spec.furniture.find((f) => f.id === op.id);
    const obj = map.get(op.id);
    if (op.op === 'move') {
      if (it) it.position_world_m = [...op.value] as Vec3;
      if (obj) obj.position.copy(blenderToThreePos(op.value));
    } else if (op.op === 'rotate') {
      if (it) it.yaw_deg = op.value;
      if (obj) obj.rotation.set(0, THREE.MathUtils.degToRad(op.value), 0);
    } else if (op.op === 'resize') {
      if (it && obj) {
        const old = it.dims_local_m;
        obj.scale.set(
          obj.scale.x * (op.value[0] / Math.max(0.05, old[0])),
          obj.scale.y * (op.value[2] / Math.max(0.05, old[2])),
          obj.scale.z * (op.value[1] / Math.max(0.05, old[1]))
        );
        it.dims_local_m = [...op.value] as Vec3;
      }
    } else if (op.op === 'remove') {
      spec.furniture = spec.furniture.filter((f) => f.id !== op.id);
      if (obj) {
        obj.removeFromParent();
        map.delete(op.id);
      }
      if (this.selectedId === op.id) this.select(null);
    }
    this.boxHelper?.update();
  }

  private recomputeCollisions(): void {
    const spec = this.viewer.getSpec();
    if (!spec) {
      this.hasCollision = false;
      return;
    }
    const floors = spec.furniture.filter((f) => (f.support_type || 'floor') === 'floor');
    let hit = false;
    for (let i = 0; i < floors.length && !hit; i++) {
      const a = floors[i];
      for (let j = i + 1; j < floors.length; j++) {
        const b = floors[j];
        const dx = Math.abs(a.position_world_m[0] - b.position_world_m[0]);
        const dy = Math.abs(a.position_world_m[1] - b.position_world_m[1]);
        const minX = 0.5 * (a.dims_local_m[0] + b.dims_local_m[0]) - 0.08;
        const minY = 0.5 * (a.dims_local_m[1] + b.dims_local_m[1]) - 0.08;
        if (dx < minX && dy < minY) {
          hit = true;
          break;
        }
      }
    }
    this.hasCollision = hit;
  }
}
