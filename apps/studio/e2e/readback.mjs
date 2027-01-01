/** Load the actual files in a second browser context with no Studio code or cached scene. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { REPO_ROOT } from './servers.mjs';
import { validateBytes } from '../../../engine/node_tools/node_modules/gltf-validator/module.mjs';

const modules = new Set([
  'build/three.module.js', 'build/three.core.js',
  'examples/jsm/loaders/GLTFLoader.js', 'examples/jsm/utils/BufferGeometryUtils.js',
  'examples/jsm/utils/SkeletonUtils.js', 'examples/jsm/libs/meshopt_decoder.module.js',
]);

export async function checkDownloads(browser, jsonPath, glbPath, originalGlb, expected, targetId, deltaX) {
  const actual = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));
  assert.deepEqual(actual, expected, 'The JSON download must preserve the edit, IDs and all other v1 fields');
  execFileSync(path.join(REPO_ROOT, '.venv/bin/python'), ['-c',
    'import sys; from packages.schema.models import Scene; Scene.model_validate_json(sys.stdin.buffer.read())'],
  { cwd: REPO_ROOT, input: fs.readFileSync(jsonPath) });
  const { issues } = await validateBytes(new Uint8Array(fs.readFileSync(glbPath)));
  assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages.filter(m => m.severity === 0).slice(0, 5)));

  const page = await browser.newPage();
  const unexpected = [];
  try {
    // Only serve the independent viewer and its local Three.js modules. Any external
    // texture, buffer or request back to the editor is a failed self-contained export.
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      const key = url.pathname.slice(1);
      if (url.origin === 'http://127.0.0.1') {
        if (!key) return route.fulfill({ contentType: 'text/html', body:
          '<link rel="icon" href="data:,"><script type="importmap">{"imports":{"three":"/build/three.module.js"}}</script><input type="file" multiple>' });
        if (modules.has(key)) return route.fulfill({ path: path.join(REPO_ROOT, 'engine/node_tools/node_modules/three', key) });
      }
      unexpected.push(url.protocol);
      return route.abort();
    });
    await page.goto('http://127.0.0.1/');
    await page.setInputFiles('input', [originalGlb, glbPath]);
    const result = await page.evaluate(async ({ items, id }) => {
      const THREE = await import('three');
      const { GLTFLoader } = await import('/examples/jsm/loaders/GLTFLoader.js');
      const { MeshoptDecoder } = await import('/examples/jsm/libs/meshopt_decoder.module.js');
      const [original, edited] = document.querySelector('input').files;
      const loader = new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
      const before = await loader.parseAsync(await original.arrayBuffer(), '');
      const after = await loader.parseAsync(await edited.arrayBuffer(), '');
      const bounds = (root) => {
        root.updateMatrixWorld(true);
        const node = root.getObjectByName(id);
        const box = new THREE.Box3().setFromObject(node, true);
        if (box.isEmpty()) throw Error('The selected object has no geometry');
        return [...box.min.toArray(), ...box.max.toArray()];
      };
      function stats(root) {
        let vertices = 0, meshes = 0, colorMaps = 0;
        root.traverse(obj => {
          if (!obj.isMesh) return;
          meshes++;
          vertices += obj.geometry.getAttribute('position').count;
          const materials = Array.isArray(obj.material) ? obj.material : [obj.material];
          for (const m of materials) {
            if (m.map) colorMaps++;
            for (const tex of [m.map, m.normalMap, m.roughnessMap, m.metalnessMap, m.emissiveMap]) {
              if (tex && !(tex.image?.width && tex.image?.height)) throw Error('Missing material image');
            }
          }
        });
        return { vertices, meshes, colorMaps };
      }
      const originalBox = bounds(before.scene);
      const editedBox = bounds(after.scene);
      const poses = items.map(item => {
        const obj = after.scene.getObjectByName(item.id);
        if (!obj || !stats(obj).vertices) throw Error('Missing geometry for ' + item.id);
        const p = obj.getWorldPosition(new THREE.Vector3());
        const axis = new THREE.Vector3(1, 0, 0).applyQuaternion(obj.getWorldQuaternion(new THREE.Quaternion()));
        const yaw = THREE.MathUtils.radToDeg(Math.atan2(-axis.z, axis.x));
        const pos = [p.x, -p.z, p.y];
        return { id: item.id, position: pos, yaw,
          errorM: Math.hypot(...pos.map((v, i) => v - item.position_world_m[i])),
          errorDeg: Math.abs(THREE.MathUtils.euclideanModulo(yaw - item.yaw_deg + 180, 360) - 180) };
      });
      return { original: stats(before.scene), exported: stats(after.scene), poses,
        boundsShift: editedBox.map((v, i) => v - originalBox[i]) };
    }, { items: actual.furniture, id: targetId });
    assert.deepEqual(unexpected, []);
    assert(result.exported.vertices > 0 && result.exported.meshes >= result.original.meshes, 'Missing mesh');
    assert(result.exported.colorMaps >= result.original.colorMaps, 'Missing color map');
    for (const pose of result.poses) {
      assert(pose.errorM < 0.01 && pose.errorDeg < 0.1, JSON.stringify(pose));
    }
    result.boundsShift.forEach((v, i) => assert(Math.abs(v - (i % 3 === 0 ? deltaX : 0)) < 0.01,
      'The geometry did not move with its anchor: ' + result.boundsShift));
    return { ...result, validation: { errors: issues.numErrors, warnings: issues.numWarnings,
      codes: [...new Set(issues.messages.filter(m => m.severity === 1).map(m => m.code))] } };
  } finally {
    await page.close();
  }
}
