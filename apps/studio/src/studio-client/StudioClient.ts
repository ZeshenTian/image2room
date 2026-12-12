import type { RoomEntry, SceneSpec } from '../types';

export interface HealthStatus {
  mode: 'static' | 'local-studio';
  blenderVersion?: string | null;
  providers?: { meshy?: boolean; tripo?: boolean; vlm_ready?: boolean };
}

export class StudioClient {
  async detectBackend(): Promise<HealthStatus> {
    const host = window.location.hostname;
    const isLocalHost = host === 'localhost' || host === '127.0.0.1' || host === '[::1]';
    if (!isLocalHost && !window.location.search.includes('studio=1')) {
      return { mode: 'static' };
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 1100);
    try {
      const resp = await fetch('/api/health', {
        signal: controller.signal,
        headers: { Accept: 'application/json' },
      });
      if (!resp.ok) return { mode: 'static' };
      const ctype = resp.headers.get('content-type') || '';
      if (!ctype.includes('application/json')) return { mode: 'static' };
      const data = (await resp.json()) as { ok?: boolean; mode?: string; blender?: { version?: string }; providers?: HealthStatus['providers'] };
      if (data.ok && data.mode === 'local-studio') {
        return { mode: 'local-studio', blenderVersion: data.blender?.version ?? null, providers: data.providers };
      }
      return { mode: 'static' };
    } catch {
      return { mode: 'static' };
    } finally {
      window.clearTimeout(timer);
    }
  }

  async loadRooms(mode: 'static' | 'local-studio'): Promise<RoomEntry[]> {
    if (mode === 'local-studio') {
      try {
        const resp = await fetch('/api/rooms');
        if (resp.ok) {
          const data = (await resp.json()) as { rooms?: RoomEntry[] };
          if (data.rooms && data.rooms.length > 0) return data.rooms;
        }
      } catch {
        // Fallback to static manifest
      }
    }
    const resp = await fetch('./demos/rooms.json');
    if (!resp.ok) throw new Error('Unable to load demo rooms manifest');
    const data = (await resp.json()) as { rooms: RoomEntry[] };
    return data.rooms;
  }

  async submitBuild(files: FileList, quality: string, onProgress: (msg: string) => void): Promise<{ room_id: string; baseUrl: string }> {
    const form = new FormData();
    Array.from(files).forEach((f) => form.append('files', f));
    form.append('quality', quality);
    form.append('geometry', files.length > 1 ? 'metric' : 'lite');
    form.append('name', files[0]?.name.replace(/\.[^.]+$/, '') || 'my-room');

    const resp = await fetch('/api/build', { method: 'POST', body: form });
    if (!resp.ok) throw new Error(`Build request failed (${resp.status})`);
    const { job_id } = (await resp.json()) as { job_id: string };
    return this.watchJob(job_id, onProgress);
  }

  async submitRefine(roomId: string, itemId: string, provider: string, onProgress: (msg: string) => void): Promise<{ room_id: string; baseUrl: string }> {
    const resp = await fetch(`/api/rooms/${encodeURIComponent(roomId)}/refine`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ item_id: itemId, provider }),
    });
    if (!resp.ok) throw new Error(`Refine request failed (${resp.status})`);
    const { job_id } = (await resp.json()) as { job_id: string };
    return this.watchJob(job_id, onProgress);
  }

  async submitRebake(roomId: string, spec: SceneSpec, onProgress: (msg: string) => void): Promise<{ room_id: string; baseUrl: string }> {
    const resp = await fetch(`/api/rooms/${encodeURIComponent(roomId)}/rebake`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scene_spec: spec }),
    });
    if (!resp.ok) throw new Error(`Rebake request failed (${resp.status})`);
    const { job_id } = (await resp.json()) as { job_id: string };
    return this.watchJob(job_id, onProgress);
  }

  private watchJob(jobId: string, onProgress: (msg: string) => void): Promise<{ room_id: string; baseUrl: string }> {
    return new Promise((resolve, reject) => {
      const es = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
      const handleMsg = (raw: string) => {
        try {
          const ev = JSON.parse(raw) as { stage: string; message: string; result?: { room_id: string; baseUrl: string }; error?: string };
          onProgress(ev.message || ev.stage);
          if (ev.stage === 'completed' && ev.result) {
            es.close();
            resolve(ev.result);
          } else if (ev.stage === 'failed') {
            es.close();
            reject(new Error(ev.error || ev.message || 'Job failed'));
          }
        } catch {
          // ignore malformed heartbeat
        }
      };
      for (const stage of ['queued', 'triage', 'building', 'refining', 'baking', 'completed', 'failed']) {
        es.addEventListener(stage, (ev) => handleMsg((ev as MessageEvent<string>).data));
      }
      es.onerror = () => {
        es.close();
        reject(new Error('Lost connection to Local Studio job stream'));
      };
    });
  }
}
