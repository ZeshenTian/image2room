import { validateRoomDocument } from './contract.ts';
import type { RoomDocument, RoomExtensionDefinition } from './contract.ts';
import { create } from './index.ts';
import type { ExtendedRoomRuntimeHandle } from './runtime.ts';

declare global {
  interface Window {
    __IMAGE2ROOM_RUNTIME__?: ExtendedRoomRuntimeHandle;
    __IMAGE2ROOM_EXTENSIONS__?: RoomExtensionDefinition[];
    __IMAGE2ROOM_STORAGE_KEY__?: string;
    __IMAGE2ROOM_RESET_SAVE__?: () => void;
  }
}

async function bootStandalone() {
  const container = document.getElementById('app') ?? document.body;
  const scriptEl = document.getElementById('room-document');
  if (!scriptEl || !scriptEl.textContent) {
    throw new Error('Missing embedded <script type="application/json" id="room-document">');
  }
  const baseRoom = JSON.parse(scriptEl.textContent) as RoomDocument;
  const storageKey = `image2room.agent.v1.${baseRoom.meta.project_id}.${baseRoom.diagnostics.checked_at}`;
  window.__IMAGE2ROOM_STORAGE_KEY__ = storageKey;

  let activeRoom = baseRoom;
  try {
    const saved = localStorage.getItem(storageKey);
    if (saved) {
      const parsed = JSON.parse(saved) as RoomDocument;
      if (validateRoomDocument(parsed).ok && parsed.meta.project_id === baseRoom.meta.project_id) {
        activeRoom = parsed;
      }
    }
  } catch {
    /* localStorage disabled or corrupted; fall back cleanly to embedded room.json */
  }

  document.title = `${activeRoom.meta.title} · Image2Room`;

  const initialExtensions: RoomExtensionDefinition[] = [...(window.__IMAGE2ROOM_EXTENSIONS__ ?? [])];
  const runtime = (await create(container, activeRoom, {
    extensions: initialExtensions,
    onSaveRequested: (roomToSave) => {
      try {
        localStorage.setItem(storageKey, JSON.stringify(roomToSave));
      } catch {
        /* ignore storage quota error */
      }
    },
  })) as ExtendedRoomRuntimeHandle;

  runtime.on('patch', () => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(runtime.getSnapshot().room));
    } catch {
      /* ignore storage error in strict file:// sandboxes */
    }
  });

  window.__IMAGE2ROOM_RUNTIME__ = runtime;
  window.__IMAGE2ROOM_RESET_SAVE__ = () => {
    try {
      localStorage.removeItem(storageKey);
    } catch {
      /* ignore */
    }
    runtime.replaceDocument(baseRoom, '恢复初始房间');
  };
}

bootStandalone().catch((err) => {
  console.error(err);
  const el = document.getElementById('app') ?? document.body;
  el.textContent = `无法加载房间：${err instanceof Error ? err.message : String(err)}`;
});
