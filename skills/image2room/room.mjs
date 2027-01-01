import { createHash, randomUUID } from 'node:crypto';
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { buildRoomFromPlan } from './core/planner.ts';
import { checkRoom } from './core/solver.ts';
import { validateRoomDocument } from './contract/validate.ts';

const here = dirname(fileURLToPath(import.meta.url));
const usage = 'room.mjs --demo | <layout.json|room.json> <new-directory> [--photo room.jpg]';

async function fromLayout(layout, photo) {
  const { title, room_size_m: size, objects, mode = photo ? 'restore' : 'create', style = 'realistic' } = layout;
  if (!title?.trim() || !Array.isArray(size) || size.length !== 3 ||
      !size.every(n => Number.isFinite(n) && n > 0 && n <= 50) || !Array.isArray(objects)) {
    throw new Error('Expected title, room_size_m in metres (up to 50 each) and objects. See reading-room.json.');
  }
  const source = photo ? {
    observation_origin: 'host_vision',
    image_sha256: createHash('sha256').update(await readFile(photo)).digest('hex'),
  } : { observation_origin: 'text_only' };
  return buildRoomFromPlan({
    project_id: 'room_' + randomUUID(), title, mode, style, profile: 'fast', seed: 42,
    intent: {
      input_kind: photo ? 'image' : 'text', prompt: title, mode, style, source,
      keep: layout.keep ?? [], changes: layout.changes ?? [], relations: layout.relations ?? [],
      unknowns: layout.unknowns ?? [], provenance_summary: layout.provenance_summary ?? title,
    },
    observation: layout,
  });
}

async function main() {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: { demo: { type: 'boolean' }, photo: { type: 'string' }, help: { type: 'boolean' } },
  });
  if (values.help) return console.log(usage);
  if (values.demo ? positionals.length || values.photo : positionals.length !== 2) throw new Error(usage);
  const input = JSON.parse(await readFile(values.demo ? join(here, 'reading-room.json') : positionals[0], 'utf8'));
  if (input.schema_version && values.photo) throw new Error('Use --photo with a new layout only.');
  const { room, solverActions } = input.schema_version
    ? { room: input, solverActions: [] }
    : await fromLayout(input, values.photo);
  const validation = validateRoomDocument(room);
  if (!validation.ok) throw new Error(validation.errors.join('\n'));
  const report = checkRoom(room);
  if (!report.ok) throw new Error(JSON.stringify(report.hard_failures, null, 2));
  room.diagnostics = { ...report, checked_at: new Date().toISOString() };
  const { buildStandaloneHtml } = await import('./templates/build-standalone.mjs');
  let out;
  if (values.demo) {
    await mkdir('artifacts', { recursive: true });
    out = await mkdtemp(resolve('artifacts/reading-room-'));
  } else {
    out = resolve(positionals[1]);
    await mkdir(dirname(out), { recursive: true });
    await mkdir(out);
  }
  const html = join(out, 'index.html');
  const json = join(out, 'room.json');
  await writeFile(json, JSON.stringify(room, null, 2) + '\n');
  await buildStandaloneHtml(room, html);
  console.log(JSON.stringify({ html, json, solverActions, warnings: report.warnings }, null, 2));
}

main().catch(error => {
  console.error(error.code === 'ERR_MODULE_NOT_FOUND' ? 'Install dependencies with npm ci in the skill directory.' : error.message);
  process.exitCode = 1;
});
