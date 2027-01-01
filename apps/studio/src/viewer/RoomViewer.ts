import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/examples/jsm/libs/meshopt_decoder.module.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { computeBoundsTree, disposeBoundsTree, acceleratedRaycast } from 'three-mesh-bvh';
import type { RoomEntry, SceneSpec } from '../types';

(THREE.BufferGeometry.prototype as unknown as Record<string, unknown>).computeBoundsTree = computeBoundsTree;
(THREE.BufferGeometry.prototype as unknown as Record<string, unknown>).disposeBoundsTree = disposeBoundsTree;
THREE.Mesh.prototype.raycast = acceleratedRaycast;

export interface CameraMeta {
  camera_main?: {
    pos: [number, number, number];
    fwd: [number, number, number];
    fov_v_deg?: number;
  };
  camera_position_three?: [number, number, number];
  camera_quaternion_three?: [number, number, number, number];
  fov_deg?: number;
}

export class RoomViewer {
  readonly canvas: HTMLCanvasElement;
  readonly renderer: THREE.WebGLRenderer;
  readonly scene: THREE.Scene;
  readonly camera: THREE.PerspectiveCamera;
  readonly orbit: OrbitControls;
  readonly roomGroup: THREE.Group;

  private ambient: THREE.AmbientLight;
  private gltfLoader = new GLTFLoader();
  private texLoader = new THREE.TextureLoader();
  private dayLightmap: THREE.Texture | null = null;
  private eveningLightmap: THREE.Texture | null = null;
  private eveningUniforms: Array<{ value: number }> = [];
  private lightmappedMats: THREE.MeshStandardMaterial[] = [];
  private backdropMats: THREE.MeshStandardMaterial[] = [];

  private mode: 'walk' | 'edit' = 'walk';
  private eveningMix = 0;
  private keys = new Set<string>();
  private yaw = 0;
  private pitch = 0;
  private draggingLook = false;
  private lastPointer = { x: 0, y: 0 };
  private joystickVec = { x: 0, y: 0 };

  private activeSpec: SceneSpec | null = null;
  private activeRoom: RoomEntry | null = null;
  private walkBounds = { xMin: -1.6, xMax: 1.6, zMin: -4.1, zMax: -0.2 };
  private wallMeshes: THREE.Mesh[] = [];
  private floorMeshes: THREE.Mesh[] = [];
  private furnitureRoots = new Map<string, THREE.Object3D>();
  private raycaster = new THREE.Raycaster();
  private fpsWindow: number[] = [];
  private lastFrameTs = performance.now();
  private rafId = 0;
  private onFrameCallbacks: Array<(dt: number) => void> = [];

  constructor(canvas: HTMLCanvasElement) {
    this.canvas = canvas;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(window.innerWidth, window.innerHeight, false);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.05;

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color('#eef1f4');
    const pmrem = new THREE.PMREMGenerator(this.renderer);
    this.scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    this.scene.environmentIntensity = 0.28;
    pmrem.dispose();
    this.gltfLoader.setMeshoptDecoder(MeshoptDecoder);
    this.roomGroup = new THREE.Group();
    this.roomGroup.name = 'LoadedRoom';
    this.scene.add(this.roomGroup);

    this.ambient = new THREE.AmbientLight(0xffffff, 0.22);
    this.scene.add(this.ambient);

    this.camera = new THREE.PerspectiveCamera(54, window.innerWidth / Math.max(1, window.innerHeight), 0.05, 80);
    this.camera.rotation.order = 'YXZ';
    this.camera.position.set(0, 1.45, -0.8);

    this.orbit = new OrbitControls(this.camera, canvas);
    this.orbit.enableDamping = true;
    this.orbit.dampingFactor = 0.08;
    this.orbit.enabled = false;
    this.orbit.maxDistance = 12;
    this.orbit.minDistance = 0.5;

    this.bindInput();
    window.addEventListener('resize', this.handleResize);
    this.startLoop();
  }

  onFrame(cb: (dt: number) => void): void {
    this.onFrameCallbacks.push(cb);
  }

  getSpec(): SceneSpec | null {
    return this.activeSpec;
  }

  setSpec(spec: SceneSpec): void {
    this.activeSpec = spec;
  }

  getActiveRoom(): RoomEntry | null {
    return this.activeRoom;
  }

  getFurnitureMap(): Map<string, THREE.Object3D> {
    return this.furnitureRoots;
  }

  getWallMeshes(): THREE.Mesh[] {
    return this.wallMeshes;
  }

  getFloorMeshes(): THREE.Mesh[] {
    return this.floorMeshes;
  }

  setJoystick(x: number, y: number): void {
    this.joystickVec.x = x;
    this.joystickVec.y = y;
  }

  clearKeys(): void {
    this.keys.clear();
  }

  focusCanvas(): void {
    const active = document.activeElement as HTMLElement | null;
    if (active && active !== this.canvas && typeof active.blur === 'function') {
      active.blur();
    }
    this.canvas.focus({ preventScroll: true });
  }

  setMode(mode: 'walk' | 'edit'): void {
    this.mode = mode;
    this.keys.clear();
    if (mode === 'edit') {
      const forward = new THREE.Vector3(0, 0, -1).applyQuaternion(this.camera.quaternion);
      this.orbit.target.copy(this.camera.position).addScaledVector(forward, 2.2);
      this.orbit.enabled = true;
      this.orbit.update();
    } else {
      this.orbit.enabled = false;
      const e = new THREE.Euler().setFromQuaternion(this.camera.quaternion, 'YXZ');
      this.yaw = e.y;
      this.pitch = THREE.MathUtils.clamp(e.x, -1.2, 1.2);
      this.focusCanvas();
    }
  }

  setEveningMix(t: number): void {
    this.eveningMix = THREE.MathUtils.clamp(t, 0, 1);
    for (const u of this.eveningUniforms) {
      u.value = this.eveningMix;
    }
    const bgDay = new THREE.Color('#eef1f4');
    const bgEve = new THREE.Color('#141926');
    this.scene.background = bgDay.lerp(bgEve, this.eveningMix);
    const ambDay = new THREE.Color('#ffffff');
    const ambEve = new THREE.Color('#ffbe78');
    this.ambient.color.copy(ambDay.lerp(ambEve, this.eveningMix));
    this.ambient.intensity = THREE.MathUtils.lerp(0.24, 0.14, this.eveningMix);
    this.scene.environmentIntensity = THREE.MathUtils.lerp(0.28, 0.10, this.eveningMix);
    this.renderer.toneMappingExposure = THREE.MathUtils.lerp(1.05, 0.88, this.eveningMix);
    const winDay = new THREE.Color('#ffffff');
    const winEve = new THREE.Color('#1b2640');
    for (const m of this.backdropMats) {
      m.emissive.copy(winDay).lerp(winEve, this.eveningMix);
      m.emissiveIntensity = THREE.MathUtils.lerp(1.0, 0.35, this.eveningMix);
      m.needsUpdate = true;
    }
  }

  getGpuStats() {
    const gl = this.renderer.getContext();
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    const rendererStr = ext ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)) : String(gl.getParameter(gl.RENDERER));
    const vendorStr = ext ? String(gl.getParameter(ext.UNMASKED_VENDOR_WEBGL)) : String(gl.getParameter(gl.VENDOR));
    const isSoftware = /swiftshader|llvmpipe|software|mesa offscreen/i.test(rendererStr);
    const avgMs = this.fpsWindow.length
      ? this.fpsWindow.reduce((a, b) => a + b, 0) / this.fpsWindow.length
      : 16.67;
    return {
      vendor: vendorStr,
      renderer: rendererStr,
      isSoftware,
      avgFps: Number((1000 / Math.max(1, avgMs)).toFixed(2)),
      calls: this.renderer.info.render.calls,
      triangles: this.renderer.info.render.triangles,
      geometries: this.renderer.info.memory.geometries,
      textures: this.renderer.info.memory.textures,
      cameraPos: [
        Number(this.camera.position.x.toFixed(4)),
        Number(this.camera.position.y.toFixed(4)),
        Number(this.camera.position.z.toFixed(4)),
      ],
    };
  }

  async loadRoom(room: RoomEntry, cacheBust = ''): Promise<SceneSpec> {
    this.disposeRoom();
    this.activeRoom = room;
    const base = room.baseUrl.replace(/\/$/, '');
    const qs = cacheBust ? `?v=${encodeURIComponent(cacheBust)}` : '';

    const [gltf, specResp, camResp, dayTex, eveTex] = await Promise.all([
      this.gltfLoader.loadAsync(`${base}/room.glb${qs}`),
      fetch(`${base}/scene_spec.json${qs}`),
      fetch(`${base}/camera.json${qs}`).catch(() => null),
      this.loadLightmapTexture(`${base}/lightmap_day.webp${qs}`),
      this.loadLightmapTexture(`${base}/lightmap_evening.webp${qs}`).catch(() => null),
    ]);

    const spec = (await specResp.json()) as SceneSpec;
    this.activeSpec = spec;
    const camMeta: CameraMeta | null = camResp && camResp.ok ? ((await camResp.json()) as CameraMeta) : null;

    this.dayLightmap = dayTex;
    this.eveningLightmap = eveTex || dayTex;
    this.eveningUniforms = [];
    this.lightmappedMats = [];
    this.backdropMats = [];
    this.wallMeshes = [];
    this.floorMeshes = [];
    this.furnitureRoots.clear();

    const specIds = new Set(spec.furniture.map((f) => f.id));
    const root = gltf.scene;
    root.updateMatrixWorld(true);

    // Index top-level furniture nodes and bind dual UV1 lightmaps
    for (const child of root.children) {
      const cleanName = child.name.replace(/\.\d{3}$/, '');
      if (specIds.has(child.name)) {
        this.furnitureRoots.set(child.name, child);
      } else if (specIds.has(cleanName)) {
        this.furnitureRoots.set(cleanName, child);
      }
    }

    root.traverse((obj) => {
      if (!(obj instanceof THREE.Mesh)) return;
      const geom = obj.geometry as THREE.BufferGeometry & { computeBoundsTree?: () => void };
      if (geom.attributes.position && typeof geom.computeBoundsTree === 'function') {
        geom.computeBoundsTree();
      }
      const lower = obj.name.toLowerCase();
      if (lower.startsWith('wall')) this.wallMeshes.push(obj);
      if (lower.startsWith('floor')) this.floorMeshes.push(obj);
      if (!this.furnitureRoots.has(obj.name) && specIds.has(obj.name)) {
        this.furnitureRoots.set(obj.name, obj);
      }

      const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
      for (const m of mats) {
        if (!(m instanceof THREE.MeshStandardMaterial)) continue;
        if (lower.includes('window_exterior_backdrop') || m.name.toLowerCase().includes('window_backdrop')) {
          this.backdropMats.push(m);
        } else if (geom.attributes.uv1) {
          this.bindDualLightmap(m, this.dayLightmap!, this.eveningLightmap!);
          this.lightmappedMats.push(m);
        }
      }
    });

    // Meshopt quantization can center a node inside the mesh. Keep that transform
    // on the geometry and move a parent at the v1 support point instead.
    for (const item of spec.furniture) {
      const mesh = this.furnitureRoots.get(item.id);
      if (!mesh) continue;
      const pivot = new THREE.Group();
      pivot.name = item.id;
      const [x, y, z] = item.position_world_m;
      pivot.position.set(x, z, -y);
      pivot.rotation.y = THREE.MathUtils.degToRad(item.yaw_deg);
      root.add(pivot);
      mesh.name = `${item.id}__geometry`;
      pivot.attach(mesh);
      this.furnitureRoots.set(item.id, pivot);
    }
    this.roomGroup.add(root);

    // Compute walkable room bounds from scene_spec (Blender XY -> Three X, -Z)
    const b = spec.room_layout.bounds;
    const pad = 0.28;
    this.walkBounds = {
      xMin: b.x_min + pad,
      xMax: b.x_max - pad,
      zMin: -b.y_max + pad,
      zMax: -b.y_min - pad,
    };

    this.applyCameraFromMeta(camMeta, spec);
    this.setEveningMix(this.eveningMix);
    return spec;
  }

  private async loadLightmapTexture(url: string): Promise<THREE.Texture> {
    const tex = await this.texLoader.loadAsync(url);
    tex.flipY = false;
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.channel = 1;
    tex.needsUpdate = true;
    return tex;
  }

  private bindDualLightmap(mat: THREE.MeshStandardMaterial, dayTex: THREE.Texture, eveTex: THREE.Texture): void {
    mat.lightMap = dayTex;
    mat.lightMapIntensity = 1.05;
    if (dayTex === eveTex) {
      mat.needsUpdate = true;
      return;
    }
    const mixUniform = { value: this.eveningMix };
    this.eveningUniforms.push(mixUniform);
    mat.onBeforeCompile = (shader) => {
      shader.uniforms.uEveningLightMap = { value: eveTex };
      shader.uniforms.uEveningMix = mixUniform;
      shader.fragmentShader = shader.fragmentShader
        .replace(
          '#include <lightmap_pars_fragment>',
          `#include <lightmap_pars_fragment>
           uniform sampler2D uEveningLightMap;
           uniform float uEveningMix;`
        )
        .replace(
          'vec4 lightMapTexel = texture2D( lightMap, vLightMapUv );',
          `vec4 lightMapDay = texture2D( lightMap, vLightMapUv );
           vec4 lightMapEve = texture2D( uEveningLightMap, vLightMapUv );
           vec4 lightMapTexel = mix( lightMapDay, lightMapEve, uEveningMix );`
        );
    };
    mat.customProgramCacheKey = () => 'dual-lightmap-v1';
    mat.needsUpdate = true;
  }

  private applyCameraFromMeta(camMeta: CameraMeta | null, spec: SceneSpec): void {
    if (camMeta?.camera_main?.pos && camMeta?.camera_main?.fwd) {
      const [px, py, pz] = camMeta.camera_main.pos;
      const [fx, fy, fz] = camMeta.camera_main.fwd;
      this.camera.position.set(px, py, pz);
      this.camera.lookAt(px + fx * 3.0, py + fy * 3.0, pz + fz * 3.0);
      if (camMeta.camera_main.fov_v_deg) {
        this.camera.fov = THREE.MathUtils.clamp(camMeta.camera_main.fov_v_deg, 34, 72);
        this.camera.updateProjectionMatrix();
      }
    } else if (camMeta?.camera_position_three && camMeta?.camera_quaternion_three) {
      const [px, py, pz] = camMeta.camera_position_three;
      this.camera.position.set(px, py, pz);
      const [qx, qy, qz, qw] = camMeta.camera_quaternion_three;
      this.camera.quaternion.set(qx, qy, qz, qw);
      if (camMeta.fov_deg) {
        this.camera.fov = THREE.MathUtils.clamp(camMeta.fov_deg, 32, 75);
        this.camera.updateProjectionMatrix();
      }
    } else {
      const b = spec.room_layout.bounds;
      const cx = 0.5 * (b.x_min + b.x_max);
      const cy = 0.5 * (b.y_min + b.y_max);
      this.camera.position.set(cx, 1.48, -(b.y_min + 0.65));
      this.camera.lookAt(cx, 1.25, -cy);
    }
    const e = new THREE.Euler().setFromQuaternion(this.camera.quaternion, 'YXZ');
    this.yaw = e.y;
    this.pitch = THREE.MathUtils.clamp(e.x, -1.2, 1.2);
  }

  disposeRoom(): void {
    this.roomGroup.traverse((obj) => {
      if (obj instanceof THREE.Mesh) {
        const g = obj.geometry as THREE.BufferGeometry & { disposeBoundsTree?: () => void };
        if (typeof g.disposeBoundsTree === 'function') g.disposeBoundsTree();
        g.dispose();
        const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
        for (const m of mats) {
          if (m instanceof THREE.MeshStandardMaterial) {
            m.map?.dispose();
            m.normalMap?.dispose();
            m.roughnessMap?.dispose();
            m.emissiveMap?.dispose();
            m.aoMap?.dispose();
          }
          m.dispose();
        }
      }
    });
    while (this.roomGroup.children.length > 0) {
      this.roomGroup.remove(this.roomGroup.children[0]);
    }
    if (this.dayLightmap) {
      this.dayLightmap.dispose();
      this.dayLightmap = null;
    }
    if (this.eveningLightmap) {
      this.eveningLightmap.dispose();
      this.eveningLightmap = null;
    }
    this.eveningUniforms = [];
    this.lightmappedMats = [];
    this.backdropMats = [];
    this.furnitureRoots.clear();
    this.wallMeshes = [];
    this.floorMeshes = [];
  }

  private bindInput(): void {
    window.addEventListener('keydown', (e) => {
      const tag = (document.activeElement?.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
      const code = e.code;
      if (['KeyW', 'KeyA', 'KeyS', 'KeyD', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(code)) {
        this.keys.add(code);
      }
    });

    window.addEventListener('keyup', (e) => {
      this.keys.delete(e.code);
    });

    window.addEventListener('blur', () => {
      this.keys.clear();
      this.draggingLook = false;
    });

    this.canvas.addEventListener('pointerdown', (e) => {
      if (this.mode !== 'walk') return;
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      this.draggingLook = true;
      this.lastPointer = { x: e.clientX, y: e.clientY };
      this.focusCanvas();
    });

    window.addEventListener('pointermove', (e) => {
      if (!this.draggingLook || this.mode !== 'walk') return;
      const dx = e.clientX - this.lastPointer.x;
      const dy = e.clientY - this.lastPointer.y;
      this.lastPointer = { x: e.clientX, y: e.clientY };
      this.yaw -= dx * 0.0032;
      this.pitch = THREE.MathUtils.clamp(this.pitch - dy * 0.0028, -1.15, 1.15);
    });

    window.addEventListener('pointerup', () => {
      this.draggingLook = false;
    });
  }

  private stepWalk(dt: number): void {
    if (this.mode !== 'walk') return;
    this.camera.rotation.set(this.pitch, this.yaw, 0, 'YXZ');

    let fwd = 0;
    let strafe = 0;
    if (this.keys.has('KeyW') || this.keys.has('ArrowUp')) fwd += 1;
    if (this.keys.has('KeyS') || this.keys.has('ArrowDown')) fwd -= 1;
    if (this.keys.has('KeyD') || this.keys.has('ArrowRight')) strafe += 1;
    if (this.keys.has('KeyA') || this.keys.has('ArrowLeft')) strafe -= 1;

    fwd += -this.joystickVec.y;
    strafe += this.joystickVec.x;

    if (Math.abs(fwd) < 0.01 && Math.abs(strafe) < 0.01) return;

    const speed = 2.1;
    const forwardDir = new THREE.Vector3(-Math.sin(this.yaw), 0, -Math.cos(this.yaw));
    const rightDir = new THREE.Vector3(Math.cos(this.yaw), 0, -Math.sin(this.yaw));
    const move = new THREE.Vector3()
      .addScaledVector(forwardDir, fwd)
      .addScaledVector(rightDir, strafe);
    if (move.lengthSq() > 1e-6) {
      move.normalize().multiplyScalar(speed * dt);
      const next = this.camera.position.clone().add(move);

      // BVH raycast wall guard so camera cannot clip through room walls
      if (this.wallMeshes.length > 0) {
        const dir = move.clone().normalize();
        this.raycaster.set(this.camera.position, dir);
        this.raycaster.far = move.length() + 0.24;
        const hits = this.raycaster.intersectObjects(this.wallMeshes, false);
        if (hits.length > 0) {
          return;
        }
      }

      next.x = THREE.MathUtils.clamp(next.x, this.walkBounds.xMin, this.walkBounds.xMax);
      next.z = THREE.MathUtils.clamp(next.z, this.walkBounds.zMin, this.walkBounds.zMax);
      this.camera.position.copy(next);
    }
  }

  private handleResize = (): void => {
    const w = window.innerWidth;
    const h = Math.max(1, window.innerHeight);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
  };

  private startLoop(): void {
    const tick = (now: number) => {
      this.rafId = requestAnimationFrame(tick);
      const frameMs = Math.max(1, now - this.lastFrameTs);
      this.lastFrameTs = now;
      const dt = Math.min(0.05, frameMs / 1000);

      this.fpsWindow.push(frameMs);
      if (this.fpsWindow.length > 90) this.fpsWindow.shift();

      this.stepWalk(dt);
      if (this.orbit.enabled) this.orbit.update();
      for (const cb of this.onFrameCallbacks) cb(dt);
      this.renderer.render(this.scene, this.camera);
    };
    this.rafId = requestAnimationFrame(tick);
  }

  dispose(): void {
    cancelAnimationFrame(this.rafId);
    window.removeEventListener('resize', this.handleResize);
    this.disposeRoom();
    this.orbit.dispose();
    this.renderer.dispose();
  }
}
