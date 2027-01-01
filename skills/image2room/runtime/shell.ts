import * as THREE from 'three';
import { zUpToThree } from './contract.ts';
import type { RoomDocument, RoomMaterial, RoomOpening, RoomStyle, Vec3 } from './contract.ts';
import { applyObjectStyleDecorators, createStyledMaterial } from './styles.ts';
import type { ProceduralTextureCache } from './textures.ts';

export interface ShellOpeningControl {
  id: string;
  type: 'curtain' | 'door';
  getOpenRatio(): number;
  setOpenRatio(ratio: number): void;
  interactiveGroup: THREE.Group;
}

export interface BuiltRoomShell {
  group: THREE.Group;
  ceilingGroup: THREE.Group;
  openingControls: Map<string, ShellOpeningControl>;
  getWindowLightFactor(): number;
  dispose(): void;
}

/** Scale BoxGeometry UVs to world metres so plaster/wood textures never stretch across varying wall piers. */
function makeWorldUvBox(width: number, height: number, depth: number, uvScale = 1.6): THREE.BoxGeometry {
  const geo = new THREE.BoxGeometry(width, height, depth);
  const pos = geo.getAttribute('position');
  const norm = geo.getAttribute('normal');
  const uv = geo.getAttribute('uv');
  for (let i = 0; i < pos.count; i++) {
    const nx = Math.abs(norm.getX(i));
    const ny = Math.abs(norm.getY(i));
    const x = pos.getX(i) + width * 0.5;
    const y = pos.getY(i) + height * 0.5;
    const z = pos.getZ(i) + depth * 0.5;
    if (nx > 0.5) {
      uv.setXY(i, z / uvScale, y / uvScale);
    } else if (ny > 0.5) {
      uv.setXY(i, x / uvScale, z / uvScale);
    } else {
      uv.setXY(i, x / uvScale, y / uvScale);
    }
  }
  uv.needsUpdate = true;
  return geo;
}

/** Build a closed polygonal slab between [zBottom, zTop] in Z-up, converting all vertices once via zUpToThree. */
function makePolygonSlabGeometry(polyXY: [number, number][], zBottom: number, zTop: number, uvRepeatMeters = 1.5): THREE.BufferGeometry {
  const contour = polyXY.map(([x, y]) => new THREE.Vector2(x, y));
  const tris = THREE.ShapeUtils.triangulateShape(contour, []);
  const positions: number[] = [];
  const normals: number[] = [];
  const uvs: number[] = [];

  const pushTri = (a: Vec3, b: Vec3, c: Vec3, uvA: [number, number], uvB: [number, number], uvC: [number, number]) => {
    const pa = new THREE.Vector3(...zUpToThree(a));
    const pb = new THREE.Vector3(...zUpToThree(b));
    const pc = new THREE.Vector3(...zUpToThree(c));
    const n = new THREE.Vector3().subVectors(pb, pa).cross(new THREE.Vector3().subVectors(pc, pa)).normalize();
    for (const [p, t] of [
      [pa, uvA],
      [pb, uvB],
      [pc, uvC],
    ] as const) {
      positions.push(p.x, p.y, p.z);
      normals.push(n.x, n.y, n.z);
      uvs.push(t[0] / uvRepeatMeters, t[1] / uvRepeatMeters);
    }
  };

  for (const [i0, i1, i2] of tris) {
    const p0 = polyXY[i0];
    const p1 = polyXY[i1];
    const p2 = polyXY[i2];
    // Top face (+Z in Z-up => +Y in Three.js)
    pushTri([p0[0], p0[1], zTop], [p1[0], p1[1], zTop], [p2[0], p2[1], zTop], p0, p1, p2);
    // Bottom face (-Z in Z-up => -Y in Three.js)
    pushTri([p0[0], p0[1], zBottom], [p2[0], p2[1], zBottom], [p1[0], p1[1], zBottom], p0, p2, p1);
  }

  // Outer perimeter side faces
  for (let i = 0; i < polyXY.length; i++) {
    const a = polyXY[i];
    const b = polyXY[(i + 1) % polyXY.length];
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
    pushTri([a[0], a[1], zBottom], [b[0], b[1], zBottom], [b[0], b[1], zTop], [0, zBottom], [len, zBottom], [len, zTop]);
    pushTri([a[0], a[1], zBottom], [b[0], b[1], zTop], [a[0], a[1], zTop], [0, zBottom], [len, zTop], [0, zTop]);
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute('normal', new THREE.Float32BufferAttribute(normals, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
  return geo;
}

/** Build articulated left/right pleated curtain drapes inside a local opening frame (+X along width, +Y up, -Z into room). */
export function buildCurtainRig(
  widthM: number,
  heightM: number,
  initialRatio: number,
  drapeColor: string,
  style: RoomStyle,
  textures: ProceduralTextureCache,
  objectIdTag?: string,
): { group: THREE.Group; getRatio: () => number; setRatio: (r: number) => void } {
  const group = new THREE.Group();
  let openRatio = Math.max(0, Math.min(1, initialRatio));
  const spanW = widthM;

  const rodMat = createStyledMaterial({ color: '#4a3b32', roughness: 0.36, metalness: 0.55 }, style, textures);
  const rod = new THREE.Mesh(new THREE.CylinderGeometry(0.015, 0.015, spanW + 0.24, 14), rodMat);
  rod.rotation.z = Math.PI / 2;
  rod.position.set(0, heightM - 0.04, 0);
  rod.castShadow = true;
  group.add(rod);

  const finialMat = createStyledMaterial({ color: '#c99b4e', roughness: 0.3, metalness: 0.72 }, style, textures);
  for (const s of [-1, 1]) {
    const fin = new THREE.Mesh(new THREE.SphereGeometry(0.032, 12, 10), finialMat);
    fin.position.set(s * (spanW * 0.5 + 0.13), heightM - 0.04, 0);
    group.add(fin);
  }

  const fabricMat = createStyledMaterial(
    {
      color: drapeColor,
      roughness: 0.88,
      // Subtle translucent backlight glow on realistic drapes
      emissive: drapeColor,
      emissive_intensity: style === 'realistic' ? 0.11 : 0.04,
    },
    style,
    textures,
    { transparent: true, opacity: style === 'realistic' ? 0.91 : 0.98 },
  );

  const makePleatedPanel = () => {
    const panel = new THREE.Group();
    const pleats = 8;
    const hBody = heightM - 0.06;
    // Continuous soft fabric backing so pleats overlap seamlessly without gaps
    const sheet = new THREE.Mesh(new THREE.BoxGeometry(0.98, hBody, 0.022), fabricMat);
    sheet.position.set(0, hBody * 0.5 + 0.02, 0);
    sheet.castShadow = true;
    sheet.receiveShadow = true;
    if (objectIdTag) sheet.userData.objectId = objectIdTag;
    panel.add(sheet);

    for (let i = 0; i < pleats; i++) {
      const f = (i + 0.5) / pleats - 0.5;
      const pleatGeo = new THREE.CylinderGeometry(0.5, 0.54, hBody, 12);
      const pleat = new THREE.Mesh(pleatGeo, fabricMat);
      pleat.position.set(f, hBody * 0.5 + 0.02, (i % 2 === 0 ? 1 : -1) * 0.015);
      // Unit panel spans [-0.5..0.5]; 1.34/pleats guarantees overlapping full-bodied folds
      pleat.scale.set(1.34 / pleats, 1, 0.055);
      pleat.castShadow = true;
      pleat.receiveShadow = true;
      if (objectIdTag) pleat.userData.objectId = objectIdTag;
      panel.add(pleat);
    }
    return panel;
  };

  const leftPanel = makePleatedPanel();
  const rightPanel = makePleatedPanel();
  group.add(leftPanel, rightPanel);

  if (objectIdTag) {
    group.userData.objectId = objectIdTag;
    rod.userData.objectId = objectIdTag;
  }

  const updateLayout = (ratio: number) => {
    openRatio = Math.max(0, Math.min(1, ratio));
    const halfSpan = spanW * 0.5;
    // Closed (ratio=0): each panel covers halfSpan (0.5*spanW). Open (ratio=1): gathered to 22% width at outer edges.
    const panelW = halfSpan * (1 - openRatio * 0.76);
    const leftCenter = -halfSpan + panelW * 0.5;
    const rightCenter = halfSpan - panelW * 0.5;
    leftPanel.position.x = leftCenter;
    leftPanel.scale.x = Math.max(0.18, panelW);
    rightPanel.position.x = rightCenter;
    rightPanel.scale.x = Math.max(0.18, panelW);
  };

  updateLayout(openRatio);
  return {
    group,
    getRatio: () => openRatio,
    setRatio: updateLayout,
  };
}

/** Build articulated hinged paneled door leaf inside local frame (+X width, +Y up, swings toward -Z room interior). */
export function buildHingedDoorRig(
  widthM: number,
  heightM: number,
  thicknessM: number,
  hinge: 'left' | 'right',
  initialRatio: number,
  doorColor: string,
  style: RoomStyle,
  textures: ProceduralTextureCache,
  objectIdTag?: string,
  swingTowardPositiveZ = false,
): { group: THREE.Group; pivot: THREE.Group; getRatio: () => number; setRatio: (r: number) => void } {
  const group = new THREE.Group();
  let openRatio = Math.max(0, Math.min(1, initialRatio));
  const pivot = new THREE.Group();
  const hingeX = hinge === 'right' ? widthM * 0.5 : -widthM * 0.5;
  pivot.position.set(hingeX, 0, 0);
  group.add(pivot);

  const leafOffsetX = hinge === 'right' ? -widthM * 0.5 : widthM * 0.5;
  const woodMat = createStyledMaterial({ color: doorColor, roughness: 0.54 }, style, textures);
  const insetColor = new THREE.Color(doorColor).multiplyScalar(0.84).getStyle();
  const insetMat = createStyledMaterial({ color: '#' + new THREE.Color(insetColor).getHexString(), roughness: 0.62 }, style, textures);
  const handleMat = createStyledMaterial({ color: '#d6ac5c', roughness: 0.28, metalness: 0.78 }, style, textures);

  const slab = new THREE.Mesh(makeWorldUvBox(widthM - 0.01, heightM - 0.01, thicknessM), woodMat);
  slab.position.set(leafOffsetX, heightM * 0.5, 0);
  slab.castShadow = true;
  slab.receiveShadow = true;
  pivot.add(slab);

  // Upper & lower recessed molding panels
  for (const [py, ph] of [
    [heightM * 0.68, heightM * 0.36],
    [heightM * 0.25, heightM * 0.3],
  ]) {
    const panel = new THREE.Mesh(new THREE.BoxGeometry(widthM * 0.68, ph, thicknessM + 0.012), insetMat);
    panel.position.set(leafOffsetX, py, 0);
    pivot.add(panel);
  }

  // Dual-side lever handle opposite hinge
  const handleX = hinge === 'right' ? -widthM + 0.11 : widthM - 0.11;
  for (const side of [-1, 1]) {
    const rose = new THREE.Mesh(new THREE.CylinderGeometry(0.024, 0.024, 0.014, 14), handleMat);
    rose.rotation.x = Math.PI / 2;
    rose.position.set(handleX, Math.min(1.02, heightM * 0.48), side * (thicknessM * 0.5 + 0.008));
    pivot.add(rose);

    const lever = new THREE.Mesh(new THREE.BoxGeometry(0.11, 0.018, 0.022), handleMat);
    lever.position.set(
      handleX + (hinge === 'right' ? 0.042 : -0.042),
      Math.min(1.02, heightM * 0.48),
      side * (thicknessM * 0.5 + 0.03),
    );
    pivot.add(lever);
  }

  if (objectIdTag) {
    pivot.traverse((n) => {
      n.userData.objectId = objectIdTag;
    });
  }

  const updateSwing = (ratio: number) => {
    openRatio = Math.max(0, Math.min(1, ratio));
    // Default swings into -Z (interior of wallFrame); standalone RoomObject doors with +Z mesh offset can flip if needed
    const dirSign = (hinge === 'right' ? -1 : 1) * (swingTowardPositiveZ ? -1 : 1);
    pivot.rotation.y = dirSign * openRatio * ((82 * Math.PI) / 180);
  };
  updateSwing(openRatio);

  return {
    group,
    pivot,
    getRatio: () => openRatio,
    setRatio: updateSwing,
  };
}

export function buildRoomShell(
  room: RoomDocument,
  style: RoomStyle,
  textures: ProceduralTextureCache,
  claimedOpeningIds: Set<string>,
): BuiltRoomShell {
  const root = new THREE.Group();
  root.name = 'room_shell';
  const ceilingGroup = new THREE.Group();
  ceilingGroup.name = 'room_ceiling';
  root.add(ceilingGroup);

  const openingControls = new Map<string, ShellOpeningControl>();
  const poly = room.shell.polygon_xy_m;
  const H = room.shell.height_m;
  const wt = room.shell.wall_thickness_m;

  // 1. Floor slab (Z from -0.08 to 0.0 in Z-up)
  const floorMatSpec: RoomMaterial = room.materials[room.shell.floor.material_id] ?? {
    color: room.shell.floor.color,
    roughness: 0.62,
  };
  const floorSet = textures.getFloorSet(room.shell.floor.pattern, room.shell.floor.color, style);
  const floorMat = createStyledMaterial(floorMatSpec, style, textures, {
    pbrSet: floorSet,
    overrideColor: room.shell.floor.color,
  });
  const floorGeo = makePolygonSlabGeometry(poly, -0.08, 0.0, 1.35);
  const floorMesh = new THREE.Mesh(floorGeo, floorMat);
  floorMesh.name = 'shell_floor';
  floorMesh.receiveShadow = true;
  floorMesh.userData.skipStyleDecorator = true;
  root.add(floorMesh);

  // 2. Ceiling slab (Z from H to H + 0.08 in Z-up)
  const ceilMatSpec: RoomMaterial = room.materials[room.shell.ceiling.material_id] ?? {
    color: room.shell.ceiling.color,
    roughness: 0.92,
  };
  const ceilMat = createStyledMaterial(ceilMatSpec, style, textures, {
    overrideColor: room.shell.ceiling.color,
  });
  const ceilGeo = makePolygonSlabGeometry(poly, H, H + 0.08, 2.0);
  const ceilMesh = new THREE.Mesh(ceilGeo, ceilMat);
  ceilMesh.name = 'shell_ceiling';
  ceilMesh.castShadow = true;
  ceilMesh.receiveShadow = true;
  ceilMesh.userData.skipStyleDecorator = true;
  ceilingGroup.add(ceilMesh);

  const trimColor = room.lighting.preset === 'lunar' ? '#515d78' : '#f5f1e9';
  const trimMat = createStyledMaterial({ color: trimColor, roughness: 0.55 }, style, textures);
  const frameColor = room.lighting.preset === 'lunar' ? '#6d7a96' : '#dcd5c9';
  const frameMat = createStyledMaterial({ color: frameColor, roughness: 0.45 }, style, textures);
  const sillColor = room.lighting.preset === 'lunar' ? '#5b6782' : '#d2b48c';
  const sillMat = createStyledMaterial({ color: sillColor, roughness: 0.48 }, style, textures);
  const glassMat = new THREE.MeshPhysicalMaterial({
    color: 0xdff0ff,
    roughness: 0.08,
    metalness: 0.0,
    transmission: 0.0,
    transparent: true,
    opacity: 0.13,
    depthWrite: false,
  });

  const windowLightOverlays: Array<{ mesh: THREE.Mesh; baseOpacity: number; openingId: string }> = [];
  const aoTex = style === 'realistic' ? textures.getEdgeAoTexture() : null;
  const shaftTex =
    style === 'realistic'
      ? textures.getLightShaftTexture(room.lighting.preset === 'lunar' ? '#9bc8ff' : room.lighting.sun_color)
      : null;

  // 3. Polygonal walls, corner miter pillars, openings, frames, backdrops, and shell-owned doors/curtains
  for (let i = 0; i < poly.length; i++) {
    const pa = poly[i];
    const pb = poly[(i + 1) % poly.length];
    const dx = pb[0] - pa[0];
    const dy = pb[1] - pa[1];
    const len = Math.hypot(dx, dy);
    if (len < 1e-4) continue;
    const tx = dx / len;
    const ty = dy / len;

    const wallSpec = room.shell.walls.find((w) => w.index === i) ?? room.shell.walls[i % room.shell.walls.length];
    const wallColor = wallSpec?.color ?? '#eae4da';
    const wallMatId = wallSpec?.material_id ?? 'wall_plaster';
    const wallMatSpec: RoomMaterial = room.materials[wallMatId] ?? { color: wallColor, roughness: 0.86 };
    const wallPbr = textures.getWallSet(wallMatId, wallColor, style);
    const wallMat = createStyledMaterial(wallMatSpec, style, textures, {
      pbrSet: wallPbr,
      overrideColor: wallColor,
    });

    const wallFrame = new THREE.Group();
    wallFrame.name = wallSpec?.id ?? `wall_${i}`;
    wallFrame.position.set(...zUpToThree([pa[0], pa[1], 0]));
    wallFrame.rotation.y = Math.atan2(ty, tx);
    root.add(wallFrame);

    // Outer corner seal pillar at vertex pa so polygon corners never leak light
    const cornerCap = new THREE.Mesh(makeWorldUvBox(wt, H + 0.02, wt), wallMat);
    cornerCap.position.set(-wt * 0.5 + 0.005, H * 0.5, wt * 0.5);
    cornerCap.castShadow = true;
    cornerCap.receiveShadow = true;
    cornerCap.userData.skipStyleDecorator = true;
    wallFrame.add(cornerCap);

    // Crown molding along top interior edge
    const crown = new THREE.Mesh(new THREE.BoxGeometry(len, 0.045, 0.026), trimMat);
    crown.position.set(len * 0.5, H - 0.0225, -0.013);
    crown.userData.skipStyleDecorator = true;
    wallFrame.add(crown);

    // Realistic perimeter & vertical corner ambient occlusion (AO) contact strips
    if (aoTex) {
      const floorWallAo = new THREE.Mesh(
        new THREE.PlaneGeometry(len, 0.34),
        new THREE.MeshBasicMaterial({ map: aoTex, transparent: true, opacity: 0.55, depthWrite: false }),
      );
      floorWallAo.rotation.x = -Math.PI / 2;
      floorWallAo.rotation.z = Math.PI;
      floorWallAo.position.set(len * 0.5, 0.003, -0.17);
      floorWallAo.userData.skipStyleDecorator = true;
      wallFrame.add(floorWallAo);

      const cornerVertAo = new THREE.Mesh(
        new THREE.PlaneGeometry(0.28, H),
        new THREE.MeshBasicMaterial({ map: aoTex, transparent: true, opacity: 0.42, depthWrite: false }),
      );
      cornerVertAo.rotation.z = -Math.PI / 2;
      cornerVertAo.rotation.y = Math.PI;
      cornerVertAo.position.set(0.14, H * 0.5, -0.004);
      cornerVertAo.userData.skipStyleDecorator = true;
      wallFrame.add(cornerVertAo);
    } else if (style === 'cartoon') {
      // Hand-inked architectural corner line
      const cornerLineGeo = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(0, 0, -0.006),
        new THREE.Vector3(0, H, -0.006),
      ]);
      const cornerLine = new THREE.Line(
        cornerLineGeo,
        new THREE.LineBasicMaterial({ color: 0x221924, transparent: true, opacity: 0.75 }),
      );
      cornerLine.userData.skipStyleDecorator = true;
      wallFrame.add(cornerLine);
    }

    const wallOpenings: Array<{ op: RoomOpening; u0: number; u1: number; z0: number; z1: number }> = room.shell.openings
      .filter((o) => o.wall_index === i)
      .map((op) => {
        const u0 = Math.max(0.05, op.u_center_m - op.width_m * 0.5);
        const u1 = Math.min(len - 0.05, op.u_center_m + op.width_m * 0.5);
        const z0 = Math.max(0, op.z_min_m);
        const z1 = Math.min(H - 0.05, op.z_min_m + op.height_m);
        return { op, u0, u1, z0, z1 };
      })
      .filter((o) => o.u1 > o.u0 + 0.12 && o.z1 > o.z0 + 0.12)
      .sort((a, b) => a.u0 - b.u0);

    const addWallBox = (uStart: number, uEnd: number, zStart: number, zEnd: number) => {
      const wSpan = uEnd - uStart;
      const hSpan = zEnd - zStart;
      if (wSpan <= 0.005 || hSpan <= 0.005) return;
      const mesh = new THREE.Mesh(makeWorldUvBox(wSpan, hSpan, wt), wallMat);
      mesh.position.set(uStart + wSpan * 0.5, zStart + hSpan * 0.5, wt * 0.5);
      mesh.castShadow = true;
      mesh.receiveShadow = true;
      mesh.userData.skipStyleDecorator = true;
      wallFrame.add(mesh);
    };

    const addBaseboard = (uStart: number, uEnd: number) => {
      const wSpan = uEnd - uStart;
      if (wSpan <= 0.02) return;
      const skirt = new THREE.Mesh(new THREE.BoxGeometry(wSpan, 0.088, 0.018), trimMat);
      skirt.position.set(uStart + wSpan * 0.5, 0.044, -0.009);
      skirt.receiveShadow = true;
      skirt.userData.skipStyleDecorator = true;
      wallFrame.add(skirt);
    };

    let cursor = 0;
    for (const { op, u0, u1, z0, z1 } of wallOpenings) {
      if (u0 > cursor + 0.005) {
        addWallBox(cursor, u0, 0, H);
        addBaseboard(cursor, u0);
      }
      // Below opening (window apron)
      if (z0 > 0.01) {
        addWallBox(u0, u1, 0, z0);
        if (z0 > 0.12) addBaseboard(u0, u1);
      }
      // Above opening (lintel)
      if (z1 < H - 0.01) {
        addWallBox(u0, u1, z1, H);
      }

      const opW = u1 - u0;
      const opH = z1 - z0;
      const opCx = (u0 + u1) * 0.5;
      const opCy = (z0 + z1) * 0.5;
      const frameT = 0.042;

      // Jambs & header frame
      for (const sx of [-1, 1]) {
        const jamb = new THREE.Mesh(new THREE.BoxGeometry(frameT, opH, wt + 0.024), frameMat);
        jamb.position.set(opCx + sx * (opW * 0.5 - frameT * 0.5), opCy, wt * 0.5);
        wallFrame.add(jamb);
      }
      const header = new THREE.Mesh(new THREE.BoxGeometry(opW + 0.04, frameT, wt + 0.028), frameMat);
      header.position.set(opCx, z1 - frameT * 0.5, wt * 0.5);
      wallFrame.add(header);

      if (op.kind === 'window' || op.kind === 'balcony_door') {
        // Projecting window sill
        const sill = new THREE.Mesh(new THREE.BoxGeometry(opW + 0.09, 0.036, wt + 0.085), sillMat);
        sill.position.set(opCx, z0 + 0.018, wt * 0.5 - 0.025);
        sill.castShadow = true;
        sill.receiveShadow = true;
        wallFrame.add(sill);

        // Mullions (vertical & upper transom bar)
        const mullionCols = opW > 1.8 ? 3 : 1;
        for (let m = 1; m <= mullionCols; m++) {
          const mx = u0 + (opW * m) / (mullionCols + 1);
          const vBar = new THREE.Mesh(new THREE.BoxGeometry(0.028, opH - frameT * 2, 0.038), frameMat);
          vBar.position.set(mx, opCy, wt * 0.55);
          wallFrame.add(vBar);
        }
        const hBar = new THREE.Mesh(new THREE.BoxGeometry(opW - frameT * 2, 0.026, 0.036), frameMat);
        hBar.position.set(opCx, z0 + opH * 0.64, wt * 0.55);
        wallFrame.add(hBar);

        // Low-haze specular glazing
        const glass = new THREE.Mesh(new THREE.PlaneGeometry(opW - frameT * 2, opH - frameT * 2), glassMat);
        glass.rotation.y = Math.PI;
        glass.position.set(opCx, opCy, wt * 0.56);
        glass.userData.skipStyleDecorator = true;
        wallFrame.add(glass);

        // Enclosed 5-sided exterior backdrop diorama alcove at Z = wt + 0.42m for parallax depth & zero void leakage
        const backdropTex = textures.getBackdropTexture(op.backdrop, style);
        const backdropMat = new THREE.MeshBasicMaterial({ map: backdropTex });
        const boxW = opW + 0.85;
        const boxH = opH + 0.65;
        const boxDepth = 0.44;
        const backPlane = new THREE.Mesh(new THREE.PlaneGeometry(boxW, boxH), backdropMat);
        backPlane.rotation.y = Math.PI;
        backPlane.position.set(opCx, opCy, wt + boxDepth);
        backPlane.userData.skipStyleDecorator = true;
        wallFrame.add(backPlane);

        const alcoveMat = new THREE.MeshBasicMaterial({
          color: op.backdrop === 'earth_lunar' ? 0x070c18 : op.backdrop === 'evening_city' ? 0x242c46 : 0xcdd8e0,
          side: THREE.DoubleSide,
        });
        for (const sx of [-1, 1]) {
          const cheek = new THREE.Mesh(new THREE.PlaneGeometry(boxDepth + 0.04, boxH), alcoveMat);
          cheek.rotation.y = (sx * Math.PI) / 2;
          cheek.position.set(opCx + sx * boxW * 0.5, opCy, wt + boxDepth * 0.5);
          cheek.userData.skipStyleDecorator = true;
          wallFrame.add(cheek);
        }
        for (const sy of [-1, 1]) {
          const cap = new THREE.Mesh(new THREE.PlaneGeometry(boxW, boxDepth + 0.04), alcoveMat);
          cap.rotation.x = (sy * Math.PI) / 2;
          cap.position.set(opCx, opCy + sy * boxH * 0.5, wt + boxDepth * 0.5);
          cap.userData.skipStyleDecorator = true;
          wallFrame.add(cap);
        }

        // Realistic warm volumetric window light shaft & sunlit floor pool modulated by curtain openness
        if (shaftTex) {
          const shaftLen = Math.min(2.6, z1 * 1.15);
          const shaftGeo = new THREE.PlaneGeometry(opW * 0.94, shaftLen);
          const shaftMat = new THREE.MeshBasicMaterial({
            map: shaftTex,
            transparent: true,
            opacity: 0.36,
            blending: THREE.AdditiveBlending,
            depthWrite: false,
            side: THREE.DoubleSide,
          });
          const shaft = new THREE.Mesh(shaftGeo, shaftMat);
          shaft.position.set(opCx, z0 + opH * 0.42, -0.68);
          shaft.rotation.x = -0.62;
          shaft.userData.skipStyleDecorator = true;
          wallFrame.add(shaft);
          windowLightOverlays.push({ mesh: shaft, baseOpacity: 0.38, openingId: op.id });

          const floorPool = new THREE.Mesh(
            new THREE.PlaneGeometry(opW * 1.12, 1.45),
            new THREE.MeshBasicMaterial({
              map: shaftTex,
              transparent: true,
              opacity: 0.24,
              blending: THREE.AdditiveBlending,
              depthWrite: false,
            }),
          );
          floorPool.rotation.x = -Math.PI / 2;
          floorPool.rotation.z = Math.PI;
          floorPool.position.set(opCx, 0.005, -0.78);
          floorPool.userData.skipStyleDecorator = true;
          wallFrame.add(floorPool);
          windowLightOverlays.push({ mesh: floorPool, baseOpacity: 0.24, openingId: op.id });
        }
      } else if (op.kind === 'door') {
        // Enclosed exterior hallway/airlock vestibule behind doorway so opening the door reveals believable depth
        const hallW = opW + 0.56;
        const hallH = Math.min(H, opH + 0.28);
        const hallD = 1.05;
        const isLunar = room.lighting.preset === 'lunar';
        const hallWallMat = createStyledMaterial(
          { color: isLunar ? '#232c3f' : '#dfd8cc', roughness: 0.85 },
          style,
          textures,
        );
        const backHall = new THREE.Mesh(new THREE.PlaneGeometry(hallW, hallH), hallWallMat);
        backHall.rotation.y = Math.PI;
        backHall.position.set(opCx, hallH * 0.5, wt + hallD);
        backHall.userData.skipStyleDecorator = true;
        wallFrame.add(backHall);

        for (const sx of [-1, 1]) {
          const sideHall = new THREE.Mesh(new THREE.PlaneGeometry(hallD + 0.06, hallH), hallWallMat);
          sideHall.rotation.y = (-sx * Math.PI) / 2;
          sideHall.position.set(opCx + sx * hallW * 0.5, hallH * 0.5, wt + hallD * 0.5);
          sideHall.userData.skipStyleDecorator = true;
          wallFrame.add(sideHall);
        }
        const hallFloor = new THREE.Mesh(new THREE.PlaneGeometry(hallW, hallD + wt), floorMat);
        hallFloor.rotation.x = -Math.PI / 2;
        hallFloor.position.set(opCx, 0.001, (wt + hallD) * 0.5 + 0.005);
        hallFloor.userData.skipStyleDecorator = true;
        wallFrame.add(hallFloor);

        const hallCeil = new THREE.Mesh(new THREE.PlaneGeometry(hallW, hallD), ceilMat);
        hallCeil.rotation.x = Math.PI / 2;
        hallCeil.position.set(opCx, hallH, wt + hallD * 0.5);
        hallCeil.userData.skipStyleDecorator = true;
        wallFrame.add(hallCeil);

        // Warm corridor wall sconce / lunar airlock beacon inside vestibule
        const sconce = new THREE.Mesh(
          new THREE.BoxGeometry(0.24, 0.1, 0.03),
          new THREE.MeshBasicMaterial({ color: isLunar ? 0x70c4ff : 0xffe0a8 }),
        );
        sconce.position.set(opCx, Math.min(hallH - 0.25, 1.75), wt + hallD - 0.02);
        sconce.userData.skipStyleDecorator = true;
        wallFrame.add(sconce);

        // Architectural interior light-switch plate on the latch side of the door (back-wall human-scale detail)
        const hingeSide = op.interactive?.hinge ?? 'left';
        const switchU = hingeSide === 'left' ? u1 + 0.14 : u0 - 0.14;
        if (switchU > 0.1 && switchU < len - 0.1) {
          const plate = new THREE.Mesh(new THREE.BoxGeometry(0.084, 0.084, 0.012), trimMat);
          plate.position.set(switchU, 1.12, -0.006);
          plate.userData.skipStyleDecorator = true;
          wallFrame.add(plate);
        }
      }

      // Shell-owned interactive curtains or door leaf when no separate RoomObject claims this opening
      if (op.interactive && !claimedOpeningIds.has(op.id)) {
        if (op.interactive.type === 'curtain') {
          const curtainColor =
            room.lighting.preset === 'lunar' ? '#586987' : wallColor.toLowerCase() === '#8e7b89' ? '#583d57' : '#e5dfd2';
          const curtainH = Math.min(H - 0.08, z1 + 0.16);
          const rig = buildCurtainRig(
            opW + 0.28,
            curtainH,
            op.interactive.open_ratio,
            curtainColor,
            style,
            textures,
            op.id,
          );
          rig.group.position.set(opCx, 0, -0.075);
          wallFrame.add(rig.group);
          openingControls.set(op.id, {
            id: op.id,
            type: 'curtain',
            getOpenRatio: rig.getRatio,
            setOpenRatio: rig.setRatio,
            interactiveGroup: rig.group,
          });
        } else if (op.interactive.type === 'door') {
          const doorColor = room.lighting.preset === 'lunar' ? '#4d5b78' : '#6e472d';
          const rig = buildHingedDoorRig(
            opW - frameT * 1.4,
            opH - frameT * 0.6,
            0.052,
            op.interactive.hinge ?? 'left',
            op.interactive.open_ratio,
            doorColor,
            style,
            textures,
            op.id,
          );
          rig.group.position.set(opCx, z0, 0.03);
          wallFrame.add(rig.group);
          openingControls.set(op.id, {
            id: op.id,
            type: 'door',
            getOpenRatio: rig.getRatio,
            setOpenRatio: rig.setRatio,
            interactiveGroup: rig.group,
          });
        }
      }

      cursor = Math.max(cursor, u1);
    }

    if (cursor < len - 0.005) {
      addWallBox(cursor, len, 0, H);
      addBaseboard(cursor, len);
    }
  }

  if (style !== 'realistic') {
    for (const ctrl of openingControls.values()) {
      applyObjectStyleDecorators(ctrl.interactiveGroup, style);
    }
  }

  return {
    group: root,
    ceilingGroup,
    openingControls,
    getWindowLightFactor(): number {
      const windows = room.shell.openings.filter((o) => o.kind === 'window' || o.kind === 'balcony_door');
      if (windows.length === 0) return 0.5;
      let sum = 0;
      const perWindow = new Map<string, number>();
      for (const w of windows) {
        const linkedObj = room.objects.find(
          (o) => o.interaction?.kind === 'curtain' && o.interaction.state.opening_id === w.id,
        );
        const ratio =
          typeof linkedObj?.interaction?.state.open_ratio === 'number'
            ? linkedObj.interaction.state.open_ratio
            : w.interactive?.type === 'curtain'
              ? w.interactive.open_ratio
              : 1.0;
        const clamped = Math.max(0, Math.min(1, ratio));
        perWindow.set(w.id, clamped);
        sum += 0.28 + 0.72 * clamped;
      }
      for (const item of windowLightOverlays) {
        const r = perWindow.get(item.openingId) ?? 1;
        const mat = item.mesh.material as THREE.MeshBasicMaterial;
        mat.opacity = item.baseOpacity * (0.12 + 0.88 * r);
      }
      return sum / windows.length;
    },
    dispose(): void {
      const geos = new Set<THREE.BufferGeometry>();
      const mats = new Set<THREE.Material>();
      root.traverse((obj) => {
        if (obj instanceof THREE.Mesh || obj instanceof THREE.LineSegments) {
          geos.add(obj.geometry);
          if (Array.isArray(obj.material)) obj.material.forEach((m) => mats.add(m));
          else mats.add(obj.material);
        }
      });
      for (const g of geos) g.dispose();
      for (const m of mats) m.dispose();
    },
  };
}
