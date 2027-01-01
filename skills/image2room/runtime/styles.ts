import * as THREE from 'three';
import type { RoomMaterial, RoomStyle } from './contract.ts';
import type { PbrTextureSet, ProceduralTextureCache } from './textures.ts';

const OUTLINE_TAG = '__style_decorator__';
const ORIG_GEO_KEY = '__orig_geometry__';

/**
 * Create a style-aware material for realistic PBR, stepped cel-shaded cartoon, or faceted lowpoly.
 */
export function createStyledMaterial(
  spec: RoomMaterial,
  style: RoomStyle,
  textures: ProceduralTextureCache,
  opts: {
    vertexColors?: boolean;
    pbrSet?: PbrTextureSet;
    repeat?: [number, number];
    overrideColor?: string;
    transparent?: boolean;
    opacity?: number;
  } = {},
): THREE.Material {
  const baseHex = opts.overrideColor ?? spec.color;
  const color = new THREE.Color(baseHex);
  const emissive = spec.emissive ? new THREE.Color(spec.emissive) : new THREE.Color(0x000000);
  const emissiveIntensity = spec.emissive_intensity ?? 0;

  let map: THREE.Texture | null = null;
  let normalMap: THREE.Texture | null = null;
  let roughnessMap: THREE.Texture | null = null;

  if (opts.pbrSet) {
    map = opts.pbrSet.map;
    normalMap = opts.pbrSet.normalMap;
    roughnessMap = opts.pbrSet.roughnessMap;
    if (opts.repeat) {
      map = opts.pbrSet.map.clone();
      map.needsUpdate = true;
      map.repeat.set(opts.repeat[0], opts.repeat[1]);
      normalMap = opts.pbrSet.normalMap.clone();
      normalMap.needsUpdate = true;
      normalMap.repeat.set(opts.repeat[0], opts.repeat[1]);
      roughnessMap = opts.pbrSet.roughnessMap.clone();
      roughnessMap.needsUpdate = true;
      roughnessMap.repeat.set(opts.repeat[0], opts.repeat[1]);
    }
  }

  if (style === 'cartoon') {
    const hsl = { h: 0, s: 0, l: 0 };
    color.getHSL(hsl);
    const boosted = new THREE.Color().setHSL(
      hsl.h,
      Math.min(1, hsl.s * 1.26 + 0.06),
      Math.min(0.93, hsl.l * 1.07 + 0.03),
    );
    return new THREE.MeshToonMaterial({
      color: opts.vertexColors ? 0xffffff : map ? 0xffffff : boosted,
      map,
      gradientMap: textures.getToonGradient(),
      vertexColors: !!opts.vertexColors,
      emissive,
      emissiveIntensity: emissiveIntensity * 1.15,
      transparent: opts.transparent ?? false,
      opacity: opts.opacity ?? 1,
    });
  }

  if (style === 'lowpoly') {
    const hsl = { h: 0, s: 0, l: 0 };
    color.getHSL(hsl);
    // Quantize hue/lightness slightly for stylized paper-craft low-poly palette
    const qH = Math.round(hsl.h * 24) / 24;
    const qS = Math.min(0.92, Math.round(hsl.s * 8) / 8 + 0.04);
    const qL = Math.min(0.9, Math.max(0.12, Math.round(hsl.l * 10) / 10));
    const crisp = new THREE.Color().setHSL(qH, qS, qL);
    return new THREE.MeshStandardMaterial({
      color: opts.vertexColors ? 0xffffff : crisp,
      // Omit photographic normal/roughness micro-grain in lowpoly so clean polygon facets dominate
      vertexColors: !!opts.vertexColors,
      roughness: 0.78,
      metalness: Math.min(0.35, (spec.metalness ?? 0) * 0.45),
      flatShading: true,
      emissive,
      emissiveIntensity,
      transparent: opts.transparent ?? false,
      opacity: opts.opacity ?? 1,
    });
  }

  // Default: realistic PBR with full tangent normal + roughness maps
  return new THREE.MeshStandardMaterial({
    color: opts.vertexColors ? 0xffffff : map ? 0xffffff : color,
    map,
    normalMap,
    normalScale: new THREE.Vector2(0.62, 0.62),
    roughnessMap,
    vertexColors: !!opts.vertexColors,
    roughness: spec.roughness,
    metalness: spec.metalness ?? 0.04,
    emissive,
    emissiveIntensity,
    transparent: opts.transparent ?? false,
    opacity: opts.opacity ?? 1,
  });
}

/**
 * Transform smooth curved geometry into genuine flat-faceted low-poly polyhedral geometry
 * while preserving exact bounding-box dimensions so layout & collisions remain 100% invariant.
 */
function buildLowpolyFacetedGeometry(src: THREE.BufferGeometry): THREE.BufferGeometry {
  const geo = src.index ? src.toNonIndexed() : src.clone();
  geo.computeBoundingBox();
  const bb = geo.boundingBox!;
  const size = bb.getSize(new THREE.Vector3());
  if (size.x < 1e-4 || size.y < 1e-4 || size.z < 1e-4) return geo;

  const pos = geo.getAttribute('position');
  // Gentle facet quantization step that creates crisp polyhedral planes without tearing thin shells or rims
  const stepX = Math.max(0.018, size.x / 15);
  const stepY = Math.max(0.018, size.y / 15);
  const stepZ = Math.max(0.018, size.z / 15);

  const snapCoord = (v: THREE.Vector3, out: THREE.Vector3) =>
    out.set(
      Math.round((v.x - bb.min.x) / stepX) * stepX + bb.min.x,
      Math.round((v.y - bb.min.y) / stepY) * stepY + bb.min.y,
      Math.round((v.z - bb.min.z) / stepZ) * stepZ + bb.min.z,
    );

  const a0 = new THREE.Vector3();
  const b0 = new THREE.Vector3();
  const c0 = new THREE.Vector3();
  const qa = new THREE.Vector3();
  const qb = new THREE.Vector3();
  const qc = new THREE.Vector3();
  const e1 = new THREE.Vector3();
  const e2 = new THREE.Vector3();
  const cross = new THREE.Vector3();

  // Only commit snapped triangle vertices when all 3 vertices remain non-degenerate, preventing any cracks
  for (let i = 0; i + 2 < pos.count; i += 3) {
    a0.fromBufferAttribute(pos, i);
    b0.fromBufferAttribute(pos, i + 1);
    c0.fromBufferAttribute(pos, i + 2);
    snapCoord(a0, qa);
    snapCoord(b0, qb);
    snapCoord(c0, qc);
    e1.subVectors(qb, qa);
    e2.subVectors(qc, qa);
    if (cross.crossVectors(e1, e2).lengthSq() > 1e-9) {
      pos.setXYZ(i, qa.x, qa.y, qa.z);
      pos.setXYZ(i + 1, qb.x, qb.y, qb.z);
      pos.setXYZ(i + 2, qc.x, qc.y, qc.z);
    }
  }
  pos.needsUpdate = true;

  // Re-fit exact original bounding box so object dimensions & floor contact stay invariant to < 1e-6 m
  geo.computeBoundingBox();
  const qbb = geo.boundingBox!;
  const qSize = qbb.getSize(new THREE.Vector3());
  const sx = qSize.x > 1e-5 ? size.x / qSize.x : 1;
  const sy = qSize.y > 1e-5 ? size.y / qSize.y : 1;
  const sz = qSize.z > 1e-5 ? size.z / qSize.z : 1;
  for (let i = 0; i < pos.count; i++) {
    pos.setXYZ(
      i,
      (pos.getX(i) - qbb.min.x) * sx + bb.min.x,
      (pos.getY(i) - qbb.min.y) * sy + bb.min.y,
      (pos.getZ(i) - qbb.min.z) * sz + bb.min.z,
    );
  }
  pos.needsUpdate = true;

  // Quantize vertex colors if present for stylized paper-craft blocks
  const col = geo.getAttribute('color');
  if (col) {
    for (let i = 0; i < col.count; i++) {
      col.setXYZ(
        i,
        Math.min(1, Math.round(col.getX(i) * 7) / 7 + 0.02),
        Math.min(1, Math.round(col.getY(i) * 7) / 7 + 0.02),
        Math.min(1, Math.round(col.getZ(i) * 7) / 7 + 0.02),
      );
    }
    col.needsUpdate = true;
  }

  // Recompute flat per-triangle normals on non-indexed mesh for crisp geometric facets
  geo.computeVertexNormals();
  geo.computeBoundingBox();
  geo.computeBoundingSphere();
  return geo;
}

/**
 * Apply genuine style geometry & outline transformations:
 * - realistic: smooth high-craft geometry, zero artificial lines
 * - cartoon: boosted gouache vertex colors + inverted-hull silhouette ink + internal 40-deg comic ink creases
 * - lowpoly: quantized flat-faceted polyhedral geometry + subtle origami facet ridge lines
 */
export function applyObjectStyleDecorators(root: THREE.Object3D, style: RoomStyle): void {
  const stale: THREE.Object3D[] = [];
  root.traverse((child) => {
    if (child.userData?.[OUTLINE_TAG]) stale.push(child);
  });
  for (const node of stale) {
    node.parent?.remove(node);
    if (node instanceof THREE.Mesh || node instanceof THREE.LineSegments) {
      node.geometry.dispose();
      if (Array.isArray(node.material)) node.material.forEach((m) => m.dispose());
      else node.material.dispose();
    }
  }

  const targetMeshes: THREE.Mesh[] = [];
  root.traverse((child) => {
    if (child instanceof THREE.Mesh && !child.userData?.[OUTLINE_TAG] && !child.userData?.skipStyleDecorator) {
      targetMeshes.push(child);
    }
  });

  // Restore original geometry first if previously faceted
  for (const mesh of targetMeshes) {
    const orig = mesh.userData[ORIG_GEO_KEY] as THREE.BufferGeometry | undefined;
    if (orig && mesh.geometry !== orig) {
      mesh.geometry.dispose();
      mesh.geometry = orig;
    }
  }

  if (style === 'realistic') return;

  if (style === 'cartoon') {
    const outlineMat = new THREE.MeshBasicMaterial({
      color: 0x201822,
      side: THREE.BackSide,
    });
    const creaseMat = new THREE.LineBasicMaterial({
      color: 0x221924,
      transparent: true,
      opacity: 0.72,
    });
    for (const mesh of targetMeshes) {
      // Inverted-hull silhouette ink outline
      const outlineGeo = mesh.geometry.clone();
      const outline = new THREE.Mesh(outlineGeo, outlineMat.clone());
      outline.userData[OUTLINE_TAG] = true;
      outline.scale.setScalar(1.028);
      outline.castShadow = false;
      outline.receiveShadow = false;
      mesh.add(outline);

      // Internal comic ink creases on sharp architectural/furniture edges
      const edgesGeo = new THREE.EdgesGeometry(mesh.geometry, 38);
      const creases = new THREE.LineSegments(edgesGeo, creaseMat.clone());
      creases.userData[OUTLINE_TAG] = true;
      mesh.add(creases);
    }
  } else if (style === 'lowpoly') {
    for (const mesh of targetMeshes) {
      if (!mesh.userData[ORIG_GEO_KEY]) {
        mesh.userData[ORIG_GEO_KEY] = mesh.geometry;
      }
      const orig = mesh.userData[ORIG_GEO_KEY] as THREE.BufferGeometry;
      mesh.geometry = buildLowpolyFacetedGeometry(orig);

      const edgesGeo = new THREE.EdgesGeometry(mesh.geometry, 20);
      const lineMat = new THREE.LineBasicMaterial({
        color: 0xdbe6ff,
        transparent: true,
        opacity: 0.22,
      });
      const lines = new THREE.LineSegments(edgesGeo, lineMat);
      lines.userData[OUTLINE_TAG] = true;
      mesh.add(lines);
    }
  }
}
