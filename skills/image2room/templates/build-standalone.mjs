// Package the room runtime into a single self-contained offline HTML (file:// compatible, zero external requests).
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'vite';
import { validateRoomDocument } from '../contract/validate.ts';

const here = dirname(fileURLToPath(import.meta.url));
const studioDir = resolve(here, '..');

const runtimeDir = resolve(studioDir, 'runtime');

let cachedRuntimeBundlePromise = null;

async function collectThirdPartyNotices() {
  const rootLicense = await readFile(join(studioDir, 'LICENSE'), 'utf8');
  const threeLicense = await readFile(join(studioDir, 'node_modules/three/LICENSE'), 'utf8');
  return `Image2Room\n${rootLicense.trim()}\n\nthree\n${threeLicense.trim()}\n`;
}

async function getCompiledRuntimeBundle() {
  if (!cachedRuntimeBundlePromise) {
    cachedRuntimeBundlePromise = (async () => {
      const result = await build({
        root: runtimeDir,
        base: './',
        configFile: false,
        publicDir: false,
        logLevel: 'silent',
        build: {
          write: false,
          modulePreload: false,
          assetsInlineLimit: 100_000,
          cssCodeSplit: false,
          rollupOptions: {
            output: { inlineDynamicImports: true },
          },
        },
      });

      const outputs = Array.isArray(result) ? result[0].output : result.output;
      const chunks = outputs.filter((entry) => entry.type === 'chunk');
      const styles = outputs.filter((entry) => entry.type === 'asset' && entry.fileName.endsWith('.css'));
      if (chunks.length !== 1) {
        throw new Error(`Expected 1 bundled JS chunk for standalone runtime, got ${chunks.length}`);
      }
      const script = chunks[0].code;
      const css = styles.map((s) => String(s.source)).join('\n');
      const licenseText = await collectThirdPartyNotices();
      return { script, css, licenseText };
    })();
  }
  return cachedRuntimeBundlePromise;
}

function escapeScriptTag(raw) {
  return raw.replace(/<\/script/gi, '<\\/script');
}

function escapeStyleTag(raw) {
  return raw.replace(/<\/style/gi, '<\\/style');
}

function escapeHtmlText(raw) {
  return String(raw)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

export async function buildStandaloneHtml(room, absOutPath) {
  const check = validateRoomDocument(room);
  if (!check.ok) throw new Error(check.errors.join('\n'));
  const { script, css, licenseText } = await getCompiledRuntimeBundle();
  const title = escapeHtmlText(`${room.meta.title} · Image2Room`);
  const safeCss = escapeStyleTag(css);
  const safeRoomJson = JSON.stringify(room, null, 2).replaceAll('<', '\\u003c');

  const safeLicenses = escapeScriptTag(licenseText);
  const html = `<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width,initial-scale=1" />
    <link rel="icon" href="data:," />
    <title>${title}</title>
    <style>
      html, body, #app { margin: 0; width: 100%; height: 100%; overflow: hidden; background: #1b2029; }
      ${safeCss}
    </style>
  </head>
  <body>
    <div id="app"></div>
    <script type="application/json" id="room-document">${safeRoomJson}</script>
    <script type="module">${escapeScriptTag(script)}</script>
    <script type="text/plain" id="licenses">${safeLicenses}</script>
  </body>
</html>
`;

  await mkdir(dirname(absOutPath), { recursive: true });
  await writeFile(absOutPath, html, 'utf8');
  return {
    outHtmlPath: absOutPath,
    bytes: Buffer.byteLength(html, 'utf8'),
    projectId: room.meta.project_id,
    revision: room.meta.revision,
  };
}
