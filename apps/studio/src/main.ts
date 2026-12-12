import './styles.css';
import type { DrawerName, RoomEntry, StudioState } from './types';
import { RoomViewer } from './viewer/RoomViewer';
import { RoomEditor } from './editor/RoomEditor';
import { NLEditorController } from './nl-edit/NLEditorController';
import { StudioClient } from './studio-client/StudioClient';
import { HudController } from './ui/HudController';

async function bootstrap() {
  const canvas = document.getElementById('studio-canvas') as HTMLCanvasElement;
  const dropOverlay = document.getElementById('drop-overlay')!;
  const viewer = new RoomViewer(canvas);
  const client = new StudioClient();

  const state: StudioState = {
    backendMode: 'static',
    interactionMode: 'walk',
    openDrawer: 'none',
    activeRoomId: '',
    rooms: [],
    eveningMix: 0,
    beforeActive: false,
    beforeSplitPct: 50,
    selectedId: null,
    gizmoMode: 'translate',
    canUndo: false,
    canRedo: false,
    hasCollision: false,
    loading: true,
  };

  let hud: HudController;
  let editor: RoomEditor;
  let nlController: NLEditorController;

  const sync = () => {
    state.selectedId = editor.getSelectedId();
    state.canUndo = editor.canUndo();
    state.canRedo = editor.canRedo();
    state.hasCollision = editor.getHasCollision();
    hud.syncUI(state);
  };

  const closeAllDrawersAndFocusCanvas = () => {
    state.openDrawer = 'none';
    sync();
    viewer.clearKeys();
    viewer.focusCanvas();
  };

  const switchRoom = async (roomId: string, cacheBust = '') => {
    const room = state.rooms.find((r) => r.id === roomId);
    if (!room) return;
    state.activeRoomId = room.id;
    state.loading = true;
    state.openDrawer = 'none';
    sync();
    try {
      await viewer.loadRoom(room, cacheBust);
      editor.resetForNewRoom();
      hud.setBeforeImageSrc(`${room.baseUrl.replace(/\/$/, '')}/before.jpg${cacheBust ? `?v=${cacheBust}` : ''}`);
      hud.setNLStatus('');
    } catch (err) {
      hud.showToast(`Load failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      state.loading = false;
      sync();
      viewer.clearKeys();
      viewer.focusCanvas();
    }
  };

  editor = new RoomEditor(viewer, sync);
  nlController = new NLEditorController(
    viewer,
    editor,
    () => state.backendMode,
    (msg) => hud.setNLStatus(msg)
  );

  hud = new HudController({
    onSelectRoom: (id) => void switchRoom(id),
    onSetMode: (mode) => {
      state.interactionMode = mode;
      state.openDrawer = mode === 'edit' ? 'edit' : 'none';
      viewer.setMode(mode);
      editor.setEnabled(mode === 'edit');
      sync();
      if (mode === 'walk') {
        viewer.clearKeys();
        viewer.focusCanvas();
      }
    },
    onToggleDrawer: (drawer: DrawerName) => {
      if (state.openDrawer === drawer) {
        closeAllDrawersAndFocusCanvas();
      } else {
        state.openDrawer = drawer;
        if (drawer === 'edit') {
          state.interactionMode = 'edit';
          viewer.setMode('edit');
          editor.setEnabled(true);
        }
        sync();
      }
    },
    onCloseDrawer: () => {
      if (state.openDrawer === 'edit' && state.interactionMode === 'edit') {
        // Closing the edit drawer returns cleanly to walkable canvas control
        state.interactionMode = 'walk';
        viewer.setMode('walk');
        editor.setEnabled(false);
      }
      closeAllDrawersAndFocusCanvas();
    },
    onToggleLighting: () => {
      state.eveningMix = state.eveningMix >= 0.5 ? 0 : 1;
      viewer.setEveningMix(state.eveningMix);
      sync();
      viewer.focusCanvas();
    },
    onSetEveningMix: (val) => {
      state.eveningMix = val;
      viewer.setEveningMix(val);
      sync();
    },
    onToggleBefore: () => {
      state.beforeActive = !state.beforeActive;
      sync();
      viewer.focusCanvas();
    },
    onSetBeforeSplit: (pct) => {
      state.beforeSplitPct = pct;
      sync();
    },
    onGizmoMode: (g) => {
      state.gizmoMode = g;
      editor.setGizmoMode(g);
      sync();
    },
    onUndo: () => {
      if (editor.undo()) hud.showToast('Undid last change');
      sync();
    },
    onRedo: () => {
      if (editor.redo()) hud.showToast('Redid change');
      sync();
    },
    onDelete: () => {
      editor.deleteSelected();
      hud.showToast('Removed object');
      sync();
    },
    onRecolor: (target, hex) => {
      editor.recolorTarget(target, hex);
      sync();
    },
    onAddPreset: (kind) => {
      editor.addCatalogPreset(kind);
      hud.showToast(`Added ${kind.replace('_', ' ')}`);
      sync();
    },
    onExportGlb: () => {
      void editor.exportGlb().then(() => hud.showToast('Exported GLB'));
    },
    onExportSpec: () => {
      editor.exportSceneSpec();
      hud.showToast('Exported scene_spec.json');
    },
    onApplyNLPreset: (preset) => {
      nlController.applyPreset(preset);
      sync();
    },
    onSubmitNL: (text) => {
      const room = state.rooms.find((r) => r.id === state.activeRoomId) || null;
      void nlController.runInstruction(text, room).then(() => sync());
    },
    onBuildRoom: (files, quality) => {
      hud.setStudioStatus('Uploading photos...');
      void client
        .submitBuild(files, quality, (msg) => hud.setStudioStatus(msg))
        .then(async (res) => {
          state.rooms = await client.loadRooms(state.backendMode);
          await switchRoom(res.room_id, String(Date.now()));
          hud.setStudioStatus('Build complete');
        })
        .catch((err) => hud.setStudioStatus(`Error: ${err instanceof Error ? err.message : String(err)}`));
    },
    onRefineSelected: () => {
      const itemId = editor.getSelectedId();
      if (!itemId) {
        hud.setStudioStatus('Select a furniture item in Edit mode first.');
        return;
      }
      hud.setStudioStatus(`Refining ${itemId}...`);
      void client
        .submitRefine(state.activeRoomId, itemId, 'meshy', (msg) => hud.setStudioStatus(msg))
        .then(async (res) => {
          state.rooms = await client.loadRooms(state.backendMode);
          await switchRoom(res.room_id, String(Date.now()));
          hud.setStudioStatus('Refinement complete');
        })
        .catch((err) => hud.setStudioStatus(`Error: ${err instanceof Error ? err.message : String(err)}`));
    },
    onRebakeRoom: () => {
      const spec = viewer.getSpec();
      if (!spec) return;
      hud.setStudioStatus('Re-baking Day & Evening lightmaps...');
      void client
        .submitRebake(state.activeRoomId, spec, (msg) => hud.setStudioStatus(msg))
        .then(async (res) => {
          state.rooms = await client.loadRooms(state.backendMode);
          await switchRoom(res.room_id, String(Date.now()));
          hud.setStudioStatus('Re-bake complete');
        })
        .catch((err) => hud.setStudioStatus(`Error: ${err instanceof Error ? err.message : String(err)}`));
    },
    onJoystick: (x, y) => viewer.setJoystick(x, y),
  });

  // Drag & drop custom .glb files onto viewport
  window.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropOverlay.hidden = false;
  });
  window.addEventListener('dragleave', (e) => {
    if (e.relatedTarget === null) dropOverlay.hidden = true;
  });
  window.addEventListener('drop', (e) => {
    e.preventDefault();
    dropOverlay.hidden = true;
    const file = Array.from(e.dataTransfer?.files || []).find((f) => f.name.toLowerCase().endsWith('.glb'));
    if (file) {
      if (state.interactionMode !== 'edit') {
        state.interactionMode = 'edit';
        state.openDrawer = 'edit';
        viewer.setMode('edit');
        editor.setEnabled(true);
      }
      void editor.importCustomGlbFile(file).then((id) => {
        hud.showToast(`Imported ${id}`);
        sync();
      });
    }
  });

  // Debug/E2E hook (never exposed in default UI)
  (window as unknown as Record<string, unknown>).__STUDIO_DEBUG__ = {
    getState: () => ({ ...state }),
    getStats: () => viewer.getGpuStats(),
    getSpec: () => viewer.getSpec(),
    selectFurniture: (id: string) => editor.select(id),
    applyOps: (ops: Parameters<RoomEditor['applyTransaction']>[1]) => {
      editor.applyTransaction('DebugOp', ops);
      sync();
    },
    undo: () => {
      const ok = editor.undo();
      sync();
      return ok;
    },
    redo: () => {
      const ok = editor.redo();
      sync();
      return ok;
    },
  };

  // Boot sequence: silent backend detection -> load rooms -> load first room
  const health = await client.detectBackend();
  state.backendMode = health.mode;
  try {
    state.rooms = await client.loadRooms(state.backendMode);
  } catch {
    state.rooms = [] as RoomEntry[];
  }
  sync();
  if (state.rooms.length > 0) {
    await switchRoom(state.rooms[0].id);
  } else {
    state.loading = false;
    sync();
  }
}

void bootstrap();
