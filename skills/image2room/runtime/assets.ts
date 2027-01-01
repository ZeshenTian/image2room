import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';

import { prop, stock } from './catalog-bridge.ts';
import {
  FURNITURE_PLUS_Z_FRONT_OFFSET_RAD,
  zUpSizeToThree,
  zUpToThree,
  zUpYawDegToThreeRad,
} from './contract.ts';
import type { PrimitiveShape, RoomDocument, RoomMaterial, RoomObject, RoomStyle } from './contract.ts';
import { buildCurtainRig, buildHingedDoorRig } from './shell.ts';
import { applyObjectStyleDecorators, createStyledMaterial } from './styles.ts';
import type { ProceduralTextureCache } from './textures.ts';

export interface BuiltObjectNode {
  id: string;
  group: THREE.Group;
  visualRoot: THREE.Group;
  contactShadow?: THREE.Mesh;
  updateTransform(obj: RoomObject): void;
  updateInteraction(obj: RoomObject, room: RoomDocument): void;
  setSelected(selected: boolean): void;
  dispose(): void;
}

function makeBottomCenterPrimitive(shape: PrimitiveShape | undefined, tw: number, th: number, td: number): THREE.BufferGeometry {
  let geo: THREE.BufferGeometry;
  if (shape === 'sphere') {
    geo = new THREE.SphereGeometry(0.5, 22, 16);
    geo.scale(tw, th, td);
  } else if (shape === 'cylinder') {
    geo = new THREE.CylinderGeometry(0.5, 0.5, 1, 26);
    geo.scale(tw, th, td);
  } else if (shape === 'round_box') {
    const r = Math.min(tw, th, td) * 0.16;
    geo = new RoundedBoxGeometry(tw, th, td, 3, Math.max(0.008, r));
  } else {
    geo = new THREE.BoxGeometry(tw, th, td);
  }
  geo.translate(0, th * 0.5, 0);
  return geo;
}

function buildCraftedPrimitiveLamp(
  tw: number,
  th: number,
  td: number,
  shadeColor: string,
  matSpec: RoomMaterial,
  style: RoomStyle,
  textures: ProceduralTextureCache,
): { group: THREE.Group; emissiveMeshes: THREE.Mesh[] } {
  const g = new THREE.Group();
  const r = Math.min(tw, td) * 0.5;
  const stemMat = createStyledMaterial({ color: '#c69a4b', roughness: 0.3, metalness: 0.72 }, style, textures);
  const shadeMat = createStyledMaterial(
    {
      ...matSpec,
      color: shadeColor,
      emissive: shadeColor,
      emissive_intensity: 0.45,
    },
    style,
    textures,
  );
  const bulbMat = new THREE.MeshStandardMaterial({
    color: 0xfff5dc,
    emissive: new THREE.Color(0xffd28a),
    emissiveIntensity: 1.4,
    roughness: 0.3,
  });

  const base = new THREE.Mesh(new THREE.CylinderGeometry(r * 0.62, r * 0.7, th * 0.08, 20), stemMat);
  base.position.y = th * 0.04;
  const stem = new THREE.Mesh(new THREE.CylinderGeometry(r * 0.09, r * 0.11, th * 0.58, 14), stemMat);
  stem.position.y = th * 0.33;
  const shade = new THREE.Mesh(new THREE.CylinderGeometry(r * 0.64, r * 0.96, th * 0.42, 24, 1, false), shadeMat);
  shade.position.y = th * 0.77;
  const bulb = new THREE.Mesh(new THREE.SphereGeometry(r * 0.24, 14, 12), bulbMat);
  bulb.position.y = th * 0.65;

  for (const m of [base, stem, shade, bulb]) {
    m.castShadow = true;
    m.receiveShadow = true;
    g.add(m);
  }
  return { group: g, emissiveMeshes: [shade, bulb] };
}

function buildSlidingDrawerOverlay(
  tw: number,
  th: number,
  td: number,
  color: string,
  style: RoomStyle,
  textures: ProceduralTextureCache,
): { group: THREE.Group; setRatio: (r: number) => void; maxPull: number } {
  const holder = new THREE.Group();
  const drawerW = Math.min(tw * 0.42, 0.52);
  const drawerH = Math.min(th * 0.22, 0.16);
  const drawerD = Math.min(td * 0.72, 0.48);
  const yCenter = Math.max(drawerH * 0.8, th - drawerH * 0.95);
  const xOffset = tw > 1.1 ? tw * 0.26 : 0;

  // Inner dark shadow recess on the furniture front (-Z in canonical Three.js object frame)
  const cavity = new THREE.Mesh(
    new THREE.BoxGeometry(drawerW * 0.96, drawerH * 0.9, 0.02),
    new THREE.MeshBasicMaterial({ color: 0x18120e }),
  );
  cavity.position.set(xOffset, yCenter, -td * 0.5 + 0.004);
  cavity.userData.skipStyleDecorator = true;
  holder.add(cavity);

  const trayGroup = new THREE.Group();
  trayGroup.position.set(xOffset, yCenter, -td * 0.5);
  holder.add(trayGroup);

  const boxWoodMat = createStyledMaterial({ color: '#c89b6e', roughness: 0.65 }, style, textures);
  const frontMat = createStyledMaterial({ color, roughness: 0.52 }, style, textures);
  const knobMat = createStyledMaterial({ color: '#d8ad5c', roughness: 0.28, metalness: 0.76 }, style, textures);

  // Drawer tray sides & bottom sitting behind the front face (+Z inside furniture, slides toward -Z)
  const bottom = new THREE.Mesh(new THREE.BoxGeometry(drawerW * 0.92, 0.016, drawerD), boxWoodMat);
  bottom.position.set(0, -drawerH * 0.4, drawerD * 0.5);
  trayGroup.add(bottom);
  for (const sx of [-1, 1]) {
    const wall = new THREE.Mesh(new THREE.BoxGeometry(0.016, drawerH * 0.78, drawerD), boxWoodMat);
    wall.position.set(sx * drawerW * 0.45, -0.01, drawerD * 0.5);
    trayGroup.add(wall);
  }

  const frontFace = new THREE.Mesh(new THREE.BoxGeometry(drawerW, drawerH, 0.024), frontMat);
  frontFace.position.set(0, 0, -0.012);
  frontFace.castShadow = true;
  frontFace.receiveShadow = true;
  trayGroup.add(frontFace);

  const knob = new THREE.Mesh(new THREE.SphereGeometry(0.018, 12, 10), knobMat);
  knob.position.set(0, 0, -0.032);
  trayGroup.add(knob);

  const maxPull = Math.min(0.32, td * 0.45);
  const setRatio = (r: number) => {
    const clamped = Math.max(0, Math.min(1, r));
    trayGroup.position.z = -td * 0.5 - clamped * maxPull;
    cavity.visible = clamped > 0.01;
  };
  setRatio(0);

  return { group: holder, setRatio, maxPull };
}

function buildPlaceholderProxy(
  tw: number,
  th: number,
  td: number,
  color: string,
  isGlbPending = false,
): THREE.Group {
  const proxy = new THREE.Group();
  const boxGeo = new THREE.BoxGeometry(tw, th, td);
  boxGeo.translate(0, th * 0.5, 0);
  const fillMat = new THREE.MeshStandardMaterial({
    color: new THREE.Color(color),
    roughness: 0.72,
    transparent: true,
    opacity: isGlbPending ? 0.35 : 0.48,
  });
  const fill = new THREE.Mesh(boxGeo, fillMat);
  fill.userData.skipStyleDecorator = true;
  proxy.add(fill);

  const edges = new THREE.LineSegments(
    new THREE.EdgesGeometry(boxGeo),
    new THREE.LineBasicMaterial({ color: 0xf4b94c }),
  );
  edges.userData.skipStyleDecorator = true;
  proxy.add(edges);
  return proxy;
}

export function buildRoomObjectsGraph(
  room: RoomDocument,
  style: RoomStyle,
  textures: ProceduralTextureCache,
): {
  rootGroup: THREE.Group;
  nodes: Map<string, BuiltObjectNode>;
  selectionRing: THREE.Mesh;
  dispose(): void;
} {
  const rootGroup = new THREE.Group();
  rootGroup.name = 'room_objects';
  const nodes = new Map<string, BuiltObjectNode>();

  const shadowTex = textures.getContactShadowTexture();
  const shadowGeo = new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2);

  // Crisp selection highlight ring on floor/object base
  const ringCanvas = document.createElement('canvas');
  ringCanvas.width = 128;
  ringCanvas.height = 128;
  const rctx = ringCanvas.getContext('2d')!;
  rctx.strokeStyle = '#1f6f54';
  rctx.lineWidth = 8;
  rctx.strokeRect(10, 10, 108, 108);
  rctx.fillStyle = 'rgba(31, 111, 84, 0.10)';
  rctx.fillRect(10, 10, 108, 108);
  const ringTex = new THREE.CanvasTexture(ringCanvas);
  ringTex.colorSpace = THREE.SRGBColorSpace;
  const selectionRing = new THREE.Mesh(
    new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2),
    new THREE.MeshBasicMaterial({ map: ringTex, transparent: true, depthWrite: false }),
  );
  selectionRing.visible = false;
  selectionRing.renderOrder = 4;
  rootGroup.add(selectionRing);

  for (const obj of room.objects) {
    const group = new THREE.Group();
    group.name = obj.id;
    group.userData.objectId = obj.id;

    const visualRoot = new THREE.Group();
    visualRoot.name = `${obj.id}__visual`;
    group.add(visualRoot);

    const [tw, th, td] = zUpSizeToThree(obj.size);
    const matSpec: RoomMaterial = room.materials[obj.material_id] ?? { color: obj.color, roughness: 0.78 };

    let curtainCtrl: ReturnType<typeof buildCurtainRig> | null = null;
    let doorCtrl: ReturnType<typeof buildHingedDoorRig> | null = null;
    let drawerCtrl: ReturnType<typeof buildSlidingDrawerOverlay> | null = null;
    const emissiveLampMeshes: THREE.Mesh[] = [];

    if (obj.interaction?.kind === 'curtain' || obj.category === 'curtain') {
      const linkedOpening = room.shell.openings.find((o) => o.id === obj.interaction?.state.opening_id);
      const effectiveW = Math.max(tw, (linkedOpening?.width_m ?? tw) + 0.36);
      const ratio = typeof obj.interaction?.state.open_ratio === 'number' ? obj.interaction.state.open_ratio : 0.7;
      curtainCtrl = buildCurtainRig(effectiveW, th, ratio, obj.color, style, textures, obj.id);
      visualRoot.add(curtainCtrl.group);
    } else if (obj.interaction?.kind === 'door' || obj.category === 'door') {
      const linkedOpening = room.shell.openings.find((o) => o.id === obj.interaction?.state.opening_id);
      const hinge = linkedOpening?.interactive?.hinge ?? 'left';
      const ratio = typeof obj.interaction?.state.open_ratio === 'number' ? obj.interaction.state.open_ratio : 0;
      // In canonical object frame, local -Z is +Y front (into room), so swingTowardPositiveZ = false swings into room!
      doorCtrl = buildHingedDoorRig(tw, th, Math.max(0.045, td), hinge, ratio, obj.color, style, textures, obj.id, false);
      visualRoot.add(doorCtrl.group);
    } else if (obj.asset.kind === 'catalog' && typeof obj.asset.catalog_index === 'number') {
      const k = obj.asset.catalog_index;
      const spec = stock[k] ?? { w: tw, d: td, h: th };
      const mesh: THREE.Mesh = prop(k, obj.color);
      mesh.material = createStyledMaterial(matSpec, style, textures, { vertexColors: true });
      mesh.castShadow = true;
      mesh.receiveShadow = true;

      // Built-in catalog meshes have +Z front; rotate child by Math.PI so parent group keeps canonical -Z (+Y in Z-up) front
      const holder = new THREE.Group();
      holder.rotation.y = FURNITURE_PLUS_Z_FRONT_OFFSET_RAD;
      holder.scale.set(
        spec.w > 1e-4 ? tw / spec.w : 1,
        spec.h > 1e-4 ? th / spec.h : 1,
        spec.d > 1e-4 ? td / spec.d : 1,
      );
      holder.add(mesh);
      visualRoot.add(holder);

      if (obj.category === 'lamp' || obj.interaction?.kind === 'light') {
        const bulb = new THREE.Mesh(
          new THREE.SphereGeometry(Math.min(tw, td) * 0.18, 12, 10),
          new THREE.MeshStandardMaterial({
            color: 0xfff3d6,
            emissive: new THREE.Color(0xffcf84),
            emissiveIntensity: 1.2,
          }),
        );
        bulb.position.set(0, th * 0.78, 0);
        bulb.userData.skipStyleDecorator = true;
        visualRoot.add(bulb);
        emissiveLampMeshes.push(bulb);
      }
    } else if (obj.asset.kind === 'composite' && Array.isArray(obj.asset.recipe)) {
      for (const part of obj.asset.recipe) {
        const [rawPw, ph, rawPd] = zUpSizeToThree(part.size);
        // Clamp horizontal sub-part footprint within declared obj.size so flush-against-wall composites never poke into walls
        const pw = Math.min(tw, rawPw);
        const pd = Math.min(td, rawPd);
        const geo = makeBottomCenterPrimitive(part.shape, pw, ph, pd);
        const pMat = createStyledMaterial(
          {
            color: part.color,
            roughness: part.roughness ?? matSpec.roughness,
            metalness: part.metalness ?? matSpec.metalness,
          },
          style,
          textures,
        );
        const pMesh = new THREE.Mesh(geo, pMat);
        const [rawX, py, rawZ] = zUpToThree(part.position);
        const maxOffX = Math.max(0, (tw - pw) * 0.5);
        const maxOffZ = Math.max(0, (td - pd) * 0.5);
        pMesh.position.set(
          THREE.MathUtils.clamp(rawX, -maxOffX, maxOffX),
          py,
          THREE.MathUtils.clamp(rawZ, -maxOffZ, maxOffZ),
        );
        pMesh.rotation.y = zUpYawDegToThreeRad(part.yaw_deg ?? 0);
        pMesh.castShadow = true;
        pMesh.receiveShadow = true;
        visualRoot.add(pMesh);
      }
    } else if (obj.asset.kind === 'placeholder') {
      visualRoot.add(buildPlaceholderProxy(tw, th, td, obj.color, false));
    } else {
      // Primitive asset (with crafted lamp geometry for lamp primitives)
      if (obj.category === 'lamp' || obj.interaction?.kind === 'light') {
        const lampBuilt = buildCraftedPrimitiveLamp(tw, th, td, obj.color, matSpec, style, textures);
        visualRoot.add(lampBuilt.group);
        emissiveLampMeshes.push(...lampBuilt.emissiveMeshes);
      } else {
        const geo = makeBottomCenterPrimitive(obj.asset.shape ?? 'box', tw, th, td);
        const mat = createStyledMaterial(matSpec, style, textures, { overrideColor: obj.color });
        const mesh = new THREE.Mesh(geo, mat);
        mesh.castShadow = true;
        mesh.receiveShadow = true;
        visualRoot.add(mesh);
      }
    }

    if (obj.interaction?.kind === 'drawer') {
      drawerCtrl = buildSlidingDrawerOverlay(tw, th, td, obj.color, style, textures);
      visualRoot.add(drawerCtrl.group);
    }

    // Tag all visual descendants with objectId for raycast picking
    visualRoot.traverse((child) => {
      child.userData.objectId = obj.id;
    });

    applyObjectStyleDecorators(visualRoot, style);

    // Contact shadow pad for floor-standing furniture (excluding thin rugs & doors/curtains)
    let contactShadow: THREE.Mesh | undefined;
    if (
      obj.support === 'floor' &&
      obj.category !== 'rug' &&
      obj.category !== 'curtain' &&
      obj.category !== 'door' &&
      th > 0.08
    ) {
      contactShadow = new THREE.Mesh(
        shadowGeo,
        new THREE.MeshBasicMaterial({ map: shadowTex, transparent: true, depthWrite: false }),
      );
      contactShadow.position.set(0, 0.004, 0);
      contactShadow.scale.set(tw * 1.28, 1, td * 1.28);
      contactShadow.userData.skipStyleDecorator = true;
      contactShadow.userData.objectId = obj.id;
      group.add(contactShadow);
    }

    const updateTransform = (nextObj: RoomObject) => {
      group.position.set(...zUpToThree(nextObj.position));
      group.rotation.set(0, zUpYawDegToThreeRad(nextObj.yaw_deg), 0);
    };

    const updateInteraction = (nextObj: RoomObject, currentRoom: RoomDocument) => {
      if (curtainCtrl && nextObj.interaction?.kind === 'curtain') {
        const r = typeof nextObj.interaction.state.open_ratio === 'number' ? nextObj.interaction.state.open_ratio : 0.7;
        curtainCtrl.setRatio(r);
      }
      if (doorCtrl && nextObj.interaction?.kind === 'door') {
        const r = typeof nextObj.interaction.state.open_ratio === 'number' ? nextObj.interaction.state.open_ratio : 0;
        doorCtrl.setRatio(r);
      }
      if (drawerCtrl && nextObj.interaction?.kind === 'drawer') {
        const r = typeof nextObj.interaction.state.open_ratio === 'number' ? nextObj.interaction.state.open_ratio : 0;
        drawerCtrl.setRatio(r);
      }
      if (emissiveLampMeshes.length > 0) {
        const linkedLight = currentRoom.lighting.lights.find(
          (l) => l.id === nextObj.interaction?.light_id || l.fixture_object_id === nextObj.id,
        );
        const isOn =
          typeof nextObj.interaction?.state.on === 'boolean'
            ? nextObj.interaction.state.on
            : linkedLight
              ? linkedLight.on
              : true;
        for (const m of emissiveLampMeshes) {
          const mat = m.material;
          if (mat instanceof THREE.MeshStandardMaterial || mat instanceof THREE.MeshToonMaterial) {
            mat.emissiveIntensity = isOn ? 0.95 : 0.0;
            mat.needsUpdate = true;
          }
        }
      }
    };

    updateTransform(obj);
    updateInteraction(obj, room);

    // Attach to parent object's canonical group if hierarchical, otherwise to rootGroup
    if (obj.parent && nodes.has(obj.parent)) {
      nodes.get(obj.parent)!.group.add(group);
    } else {
      rootGroup.add(group);
    }

    nodes.set(obj.id, {
      id: obj.id,
      group,
      visualRoot,
      contactShadow,
      updateTransform,
      updateInteraction,
      setSelected(selected: boolean) {
        if (!selected) return;
        group.updateWorldMatrix(true, false);
        const worldPos = group.getWorldPosition(new THREE.Vector3());
        const worldQuat = group.getWorldQuaternion(new THREE.Quaternion());
        const euler = new THREE.Euler().setFromQuaternion(worldQuat, 'YXZ');
        selectionRing.visible = true;
        selectionRing.position.set(worldPos.x, Math.max(0.012, worldPos.y + 0.008), worldPos.z);
        selectionRing.rotation.set(0, euler.y, 0);
        selectionRing.scale.set(tw + 0.16, 1, td + 0.16);
      },
      dispose() {
        const geos = new Set<THREE.BufferGeometry>();
        const mats = new Set<THREE.Material>();
        visualRoot.traverse((c) => {
          if (c instanceof THREE.Mesh || c instanceof THREE.LineSegments) {
            geos.add(c.geometry);
            if (Array.isArray(c.material)) c.material.forEach((m) => mats.add(m));
            else mats.add(c.material);
          }
        });
        for (const g of geos) g.dispose();
        for (const m of mats) m.dispose();
      },
    });
  }

  return {
    rootGroup,
    nodes,
    selectionRing,
    dispose() {
      for (const node of nodes.values()) node.dispose();
      shadowGeo.dispose();
      selectionRing.geometry.dispose();
      (selectionRing.material as THREE.MeshBasicMaterial).map?.dispose();
      (selectionRing.material as THREE.Material).dispose();
    },
  };
}
