import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';

const cli = resolve('skills/image2room/room.mjs');
const photo = resolve('apps/studio/public/demos/modern-living/before.jpg');

test('build a room from another working directory and reopen the exported JSON', async t => {
  const cwd = await mkdtemp(join(tmpdir(), 'image2room skill '));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const run = (...args) => spawnSync(process.execPath, ['--experimental-strip-types', cli, ...args],
    { cwd, encoding: 'utf8', timeout: 60000 });
  const demo = run('--demo');
  assert.equal(demo.status, 0, demo.stderr);
  const { html, json } = JSON.parse(demo.stdout);
  const room = JSON.parse(await readFile(json));
  assert.equal(room.diagnostics.walkability.ok, true);
  assert.ok(room.objects.some(item => item.id === 'reading_lamp' && item.interaction.kind === 'light'));
  assert.equal(room.intent.source.image_sha256, undefined);
  const page = await readFile(html, 'utf8');
  assert.doesNotMatch(page, /<script[^>]*\ssrc=/i);
  assert.deepEqual(JSON.parse(page.match(/id="room-document">([\s\S]*?)<\/script>/)[1]), room);

  const layout = JSON.parse(await readFile('docs/living-layout.json'));
  layout.title = 'Room </script> & window';
  await writeFile(join(cwd, 'layout.json'), JSON.stringify(layout));
  const build = run('layout.json', 'living', '--photo', photo);
  assert.equal(build.status, 0, build.stderr);
  const scene = JSON.parse(await readFile(JSON.parse(build.stdout).json));
  assert.equal(scene.intent.source.image_sha256, createHash('sha256').update(await readFile(photo)).digest('hex'));
  assert.deepEqual(scene.objects.map(item => item.id), layout.objects.map(item => item.id));
  assert.ok(!(await readFile(JSON.parse(build.stdout).html, 'utf8')).includes(layout.title));
  assert.match(run(json, 'living').stderr, /EEXIST/);
  scene.objects.find(obj => obj.id === 'chair').position[0] -= 0.1;
  await writeFile(join(cwd, 'edited.json'), JSON.stringify(scene));
  const edit = run('edited.json', 'new room');
  assert.equal(edit.status, 0, edit.stderr);
  assert.deepEqual(JSON.parse(await readFile(JSON.parse(edit.stdout).json)).objects, scene.objects);

  layout.objects.push(layout.objects[0]);
  await writeFile(join(cwd, 'bad.json'), JSON.stringify(layout));
  assert.match(run('bad.json', 'bad').stderr, /duplicate object id/);
});
