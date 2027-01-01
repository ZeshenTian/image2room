import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

export const REPO_ROOT = fileURLToPath(new URL('../../../', import.meta.url));
export const DIST_DIR = path.join(REPO_ROOT, 'apps/studio/dist');
const { chromium } = await import(path.join(REPO_ROOT, 'engine/node_tools/node_modules/playwright/index.mjs'));

export function launchBrowser() {
  return chromium.launch({
    channel: 'chromium',
    headless: true,
    args: ['--enable-gpu', '--ignore-gpu-blocklist', ...(process.platform === 'darwin' ? ['--use-angle=metal'] : [])],
  });
}

// Let Uvicorn bind an unused loopback port. Never attach to an existing development server.
export async function startStudio(workspace) {
  const child = spawn(path.join(REPO_ROOT, '.venv/bin/image2room'),
    ['studio', '--host', '127.0.0.1', '--port', '0', '--workspace', workspace],
    { cwd: REPO_ROOT, stdio: ['ignore', 'ignore', 'pipe'] });
  try {
    const url = await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error('Local Studio startup timed out')), 60000);
      child.once('exit', code => {
        clearTimeout(timeout);
        reject(new Error(`Local Studio exited at startup (${code})`));
      });
      child.once('error', reject);
      child.stderr.setEncoding('utf8');
      child.stderr.on('data', chunk => {
        const match = chunk.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
        if (match) {
          clearTimeout(timeout);
          resolve(match[1]);
        }
      });
    });
    return { url, close: () => child.kill('SIGTERM') };
  } catch (error) {
    child.kill('SIGTERM');
    throw error;
  }
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.glb': 'model/gltf-binary',
  '.webp': 'image/webp',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.txt': 'text/plain; charset=utf-8',
};

export function startStaticServer(rootDir) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const urlPath = decodeURIComponent((req.url || '/').split('?')[0]);
      // Simulate GitHub Pages: /api/* returns 404 HTML/empty
      if (urlPath.startsWith('/api/')) {
        res.writeHead(404, { 'Content-Type': 'text/plain' });
        res.end('Not Found');
        return;
      }
      const rel = urlPath === '/' ? 'index.html' : urlPath.replace(/^\/+/, '');
      let filePath = path.join(rootDir, rel);
      if (!filePath.startsWith(rootDir + path.sep) || !fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        filePath = path.join(rootDir, 'index.html');
      }
      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, { 'Content-Type': MIME[ext] || 'application/octet-stream' });
      fs.createReadStream(filePath).pipe(res);
    });
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({ server, port: addr.port });
    });
  });
}
