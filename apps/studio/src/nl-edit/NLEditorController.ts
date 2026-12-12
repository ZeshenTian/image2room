import type { NLPreset, RoomEntry, ScenePatchOp, SceneSpec } from '../types';
import type { RoomEditor } from '../editor/RoomEditor';
import type { RoomViewer } from '../viewer/RoomViewer';

const COLOR_KEYWORDS: Record<string, string> = {
  sage: '#C9D4C0',
  olive: '#6B7B4F',
  green: '#3E6B48',
  terracotta: '#B85D3B',
  blue: '#2B5B84',
  navy: '#1E3557',
  beige: '#E8DFD1',
  cream: '#F2ECE1',
  white: '#F5F3EE',
  charcoal: '#3B3B3D',
  grey: '#9A9EA3',
  gray: '#9A9EA3',
  oak: '#B68C5C',
  walnut: '#6E4F37',
  blush: '#D9B8B8',
};

function parseLocalHeuristicOps(text: string, spec: SceneSpec): { ops: ScenePatchOp[]; summary: string } | null {
  const q = text.toLowerCase();
  const ops: ScenePatchOp[] = [];
  let matchedHex: string | null = null;
  for (const [name, hex] of Object.entries(COLOR_KEYWORDS)) {
    if (q.includes(name)) {
      matchedHex = hex;
      break;
    }
  }
  const hexMatch = text.match(/#[0-9a-fA-F]{6}/);
  if (hexMatch) matchedHex = hexMatch[0];

  if (matchedHex && (q.includes('wall') || q.includes('walls'))) {
    ops.push({ op: 'recolor', id: 'walls', value: matchedHex });
  }
  if (matchedHex && q.includes('floor')) {
    ops.push({ op: 'recolor', id: 'floor', value: matchedHex });
  }
  for (const it of spec.furniture) {
    const tokens = [it.id.toLowerCase(), it.category.toLowerCase().replace('_', ' ')];
    if (tokens.some((tok) => tok.length > 2 && q.includes(tok))) {
      if (matchedHex && !q.includes('wall') && !q.includes('floor')) {
        ops.push({ op: 'recolor', id: it.id, value: matchedHex });
      }
      if (q.includes('turn') || q.includes('rotate') || q.includes('spin')) {
        ops.push({ op: 'rotate', id: it.id, value: Number(((it.yaw_deg + 35) % 360).toFixed(1)) });
      }
      if (q.includes('remove') || q.includes('delete')) {
        ops.push({ op: 'remove', id: it.id });
      }
      break;
    }
  }
  if (q.includes('add') && q.includes('table')) {
    const b = spec.room_layout.bounds;
    ops.push({
      op: 'add',
      value: {
        id: `coffee_table_ai_${Date.now() % 1000}`,
        category: 'coffee_table',
        position_world_m: [Number((0.5 * (b.x_min + b.x_max)).toFixed(3)), Number((0.5 * (b.y_min + b.y_max)).toFixed(3)), 0],
        dims_local_m: [0.95, 0.55, 0.42],
        yaw_deg: 0,
        primary_color_hex: matchedHex || '#B68C5C',
        support_type: 'floor',
      },
    });
  } else if (q.includes('add') && q.includes('plant')) {
    const b = spec.room_layout.bounds;
    ops.push({
      op: 'add',
      value: {
        id: `plant_ai_${Date.now() % 1000}`,
        category: 'plant',
        position_world_m: [Number((b.x_min + 0.55).toFixed(3)), Number((b.y_max - 0.65).toFixed(3)), 0],
        dims_local_m: [0.46, 0.46, 0.96],
        yaw_deg: 0,
        primary_color_hex: '#3A6B3F',
        support_type: 'floor',
      },
    });
  }

  if (ops.length === 0) return null;
  return { ops, summary: `Applied ${ops.length} room edit(s).` };
}

export class NLEditorController {
  private viewer: RoomViewer;
  private editor: RoomEditor;
  private getBackendMode: () => 'static' | 'local-studio';
  private onStatus: (msg: string) => void;

  constructor(
    viewer: RoomViewer,
    editor: RoomEditor,
    getBackendMode: () => 'static' | 'local-studio',
    onStatus: (msg: string) => void
  ) {
    this.viewer = viewer;
    this.editor = editor;
    this.getBackendMode = getBackendMode;
    this.onStatus = onStatus;
  }

  applyPreset(preset: NLPreset): void {
    this.editor.applyTransaction(`AI: ${preset.label}`, preset.ops);
    this.onStatus(`Applied "${preset.label}" (${preset.ops.length} ops) — Undo available.`);
  }

  async runInstruction(instruction: string, room: RoomEntry | null): Promise<boolean> {
    const trimmed = instruction.trim();
    const spec = this.viewer.getSpec();
    if (!trimmed || !spec || !room) return false;

    if (this.getBackendMode() === 'local-studio') {
      this.onStatus('Translating instruction via Local Studio...');
      try {
        const resp = await fetch(`/api/rooms/${encodeURIComponent(room.id)}/nl-edit`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ instruction: trimmed, scene_spec: spec }),
        });
        if (resp.ok) {
          const data = (await resp.json()) as { ops: ScenePatchOp[]; summary?: string; warnings?: string[] };
          if (Array.isArray(data.ops) && data.ops.length > 0) {
            this.editor.applyTransaction('AI Edit', data.ops);
            const warn = data.warnings?.length ? ` (${data.warnings[0]})` : '';
            this.onStatus((data.summary || `Applied ${data.ops.length} ops.`) + warn);
            return true;
          }
        }
      } catch {
        // Fall through cleanly to local deterministic interpreter
      }
    }

    // Check matching room preset or local deterministic interpreter (zero network required)
    const presetMatch = (room.nlPresets || []).find(
      (p) => p.instruction.toLowerCase() === trimmed.toLowerCase() || p.label.toLowerCase() === trimmed.toLowerCase()
    );
    if (presetMatch) {
      this.applyPreset(presetMatch);
      return true;
    }

    const parsed = parseLocalHeuristicOps(trimmed, spec);
    if (parsed) {
      this.editor.applyTransaction('AI Edit', parsed.ops);
      this.onStatus(`${parsed.summary} (Undo available)`);
      return true;
    }

    this.onStatus('Try a preset chip above, or specify a color/object (e.g. "Make walls sage green" or "Add coffee table").');
    return false;
  }
}
