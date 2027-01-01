import type { DrawerName, Furniture, NLPreset, RoomEntry, StudioState } from '../types';

export interface HudCallbacks {
  onSelectRoom: (id: string) => void;
  onSelectItem: (id: string | null) => void;
  onPosition: (axis: 0 | 1, value: number) => void;
  onSetMode: (mode: 'walk' | 'edit') => void;
  onToggleDrawer: (drawer: DrawerName) => void;
  onCloseDrawer: () => void;
  onToggleLighting: () => void;
  onSetEveningMix: (val: number) => void;
  onToggleBefore: () => void;
  onSetBeforeSplit: (pct: number) => void;
  onGizmoMode: (mode: 'translate' | 'rotate' | 'scale') => void;
  onUndo: () => void;
  onRedo: () => void;
  onDelete: () => void;
  onRecolor: (target: 'selected' | 'walls' | 'floor', hex: string) => void;
  onAddPreset: (kind: 'coffee_table' | 'armchair' | 'floor_lamp' | 'plant') => void;
  onExportGlb: () => void;
  onExportSpec: () => void;
  onApplyNLPreset: (preset: NLPreset) => void;
  onSubmitNL: (text: string) => void;
  onBuildRoom: (files: FileList, quality: string) => void;
  onRefineSelected: () => void;
  onRebakeRoom: () => void;
  onJoystick: (x: number, y: number) => void;
}

export class HudController {
  private root = document.getElementById('app')!;
  private btnRooms = document.getElementById('btn-rooms') as HTMLButtonElement;
  private activeRoomLabel = document.getElementById('active-room-label')!;
  private btnWalk = document.getElementById('btn-mode-walk') as HTMLButtonElement;
  private btnEdit = document.getElementById('btn-mode-edit') as HTMLButtonElement;
  private btnLighting = document.getElementById('btn-lighting') as HTMLButtonElement;
  private lightingLabel = document.getElementById('lighting-label')!;
  private btnBefore = document.getElementById('btn-before') as HTMLButtonElement;
  private btnNL = document.getElementById('btn-nl') as HTMLButtonElement;
  private btnStudio = document.getElementById('btn-studio') as HTMLButtonElement;

  private panelRooms = document.getElementById('panel-rooms')!;
  private panelEdit = document.getElementById('panel-edit')!;
  private panelNL = document.getElementById('panel-nl')!;
  private panelStudio = document.getElementById('panel-studio')!;

  private roomsList = document.getElementById('rooms-list')!;
  private lightMixSlider = document.getElementById('light-mix-slider') as HTMLInputElement;
  private lightMixVal = document.getElementById('light-mix-val')!;

  private beforeLayer = document.getElementById('before-layer')!;
  private beforeImage = document.getElementById('before-image') as HTMLImageElement;
  private beforeDivider = document.getElementById('before-divider')!;
  private beforeControls = document.getElementById('before-controls')!;
  private beforeSlider = document.getElementById('before-slider') as HTMLInputElement;

  private itemSelect = document.getElementById('selected-item') as HTMLSelectElement;
  private positionFields = ['position-x', 'position-y'].map(id => document.getElementById(id) as HTMLInputElement);
  private btnUndo = document.getElementById('btn-undo') as HTMLButtonElement;
  private btnRedo = document.getElementById('btn-redo') as HTMLButtonElement;
  private btnDelete = document.getElementById('btn-delete-item') as HTMLButtonElement;
  private colorTarget = document.getElementById('color-target') as HTMLSelectElement;
  private colorPicker = document.getElementById('color-picker') as HTMLInputElement;

  private nlPresetsWrap = document.getElementById('nl-presets')!;
  private nlForm = document.getElementById('nl-form') as HTMLFormElement;
  private nlInput = document.getElementById('nl-input') as HTMLInputElement;
  private nlStatus = document.getElementById('nl-status')!;

  private studioStaticHint = document.getElementById('studio-static-hint')!;
  private studioLocalBody = document.getElementById('studio-local-body')!;
  private studioJobStatus = document.getElementById('studio-job-status')!;
  private buildForm = document.getElementById('build-form') as HTMLFormElement;
  private buildFiles = document.getElementById('build-files') as HTMLInputElement;
  private buildQuality = document.getElementById('build-quality') as HTMLSelectElement;

  private loadingPill = document.getElementById('loading-pill')!;
  private collisionPill = document.getElementById('collision-pill')!;
  private toastPill = document.getElementById('toast-pill')!;
  private toastTimer = 0;

  private lastRoomsKey = '';
  private lastPresetsRoomId = '';
  private cb: HudCallbacks;

  constructor(cb: HudCallbacks) {
    this.cb = cb;
    this.bindEvents();
    this.bindMobileJoystick();
  }

  setBeforeImageSrc(url: string | null): void {
    if (url) this.beforeImage.src = url;
    else this.beforeImage.removeAttribute('src');
  }

  setNLStatus(msg: string): void {
    this.nlStatus.textContent = msg;
  }

  setStudioStatus(msg: string): void {
    this.studioJobStatus.textContent = msg;
  }

  showToast(msg: string): void {
    this.toastPill.textContent = msg;
    this.toastPill.hidden = false;
    window.clearTimeout(this.toastTimer);
    this.toastTimer = window.setTimeout(() => {
      this.toastPill.hidden = true;
    }, 2400);
  }

  /** Single centralized UI synchronization function from StudioState. */
  syncUI(state: StudioState, furniture: Furniture[]): void {
    this.root.dataset.mode = state.interactionMode;
    this.root.dataset.backend = state.backendMode;

    const activeRoom = state.rooms.find((r) => r.id === state.activeRoomId) || state.rooms[0];
    this.activeRoomLabel.textContent = activeRoom ? activeRoom.title : 'Rooms';

    this.btnWalk.classList.toggle('is-active', state.interactionMode === 'walk');
    this.btnEdit.classList.toggle('is-active', state.interactionMode === 'edit');

    const isEve = state.eveningMix >= 0.5;
    this.btnLighting.classList.toggle('is-active', isEve);
    this.btnLighting.setAttribute('aria-pressed', String(isEve));
    this.lightingLabel.textContent = isEve ? 'Evening' : 'Day';
    const pct = Math.round(state.eveningMix * 100);
    this.lightMixSlider.value = String(pct);
    this.lightMixVal.textContent = `${pct}%`;

    this.btnBefore.disabled = activeRoom?.hasBefore === false;
    this.btnBefore.classList.toggle('is-active', state.beforeActive);
    this.btnBefore.setAttribute('aria-pressed', String(state.beforeActive));
    this.beforeLayer.hidden = !state.beforeActive;
    this.beforeControls.hidden = !state.beforeActive;
    this.beforeSlider.value = String(state.beforeSplitPct);
    this.beforeLayer.style.clipPath = `inset(0 ${100 - state.beforeSplitPct}% 0 0)`;
    this.beforeDivider.style.left = `${state.beforeSplitPct}%`;

    this.panelRooms.hidden = state.openDrawer !== 'rooms';
    this.panelEdit.hidden = state.openDrawer !== 'edit';
    this.panelNL.hidden = state.openDrawer !== 'nl';
    this.panelStudio.hidden = state.openDrawer !== 'studio';

    this.btnRooms.setAttribute('aria-expanded', String(state.openDrawer === 'rooms'));
    this.btnNL.setAttribute('aria-expanded', String(state.openDrawer === 'nl'));
    this.btnStudio.setAttribute('aria-expanded', String(state.openDrawer === 'studio'));
    this.btnNL.classList.toggle('is-active', state.openDrawer === 'nl');
    this.btnStudio.classList.toggle('is-active', state.openDrawer === 'studio');

    const options = this.itemSelect.options;
    if (options.length !== furniture.length + 1 || furniture.some((f, i) => options[i + 1].value !== f.id)) {
      this.itemSelect.replaceChildren(new Option('Select an item', ''), ...furniture.map(f => new Option(f.id, f.id)));
    }
    const selected = furniture.find(f => f.id === state.selectedId);
    this.itemSelect.value = selected?.id ?? '';
    this.positionFields.forEach((field, axis) => {
      field.disabled = !selected;
      field.value = selected ? String(selected.position_world_m[axis]) : '';
    });
    this.btnUndo.disabled = !state.canUndo;
    this.btnRedo.disabled = !state.canRedo;
    this.btnDelete.disabled = !state.selectedId;

    document.querySelectorAll<HTMLButtonElement>('[data-gizmo]').forEach((b) => {
      b.classList.toggle('is-active', b.dataset.gizmo === state.gizmoMode);
    });

    this.studioStaticHint.hidden = state.backendMode === 'local-studio';
    this.studioLocalBody.hidden = state.backendMode !== 'local-studio';
    this.loadingPill.hidden = !state.loading;
    this.collisionPill.hidden = !state.hasCollision;

    this.renderRoomsList(state.rooms, state.activeRoomId);
    if (activeRoom && activeRoom.id !== this.lastPresetsRoomId) {
      this.renderNLPresets(activeRoom);
      this.lastPresetsRoomId = activeRoom.id;
    }
  }

  private renderRoomsList(rooms: RoomEntry[], activeId: string): void {
    const key = rooms.map((r) => `${r.id}:${r.id === activeId}`).join('|');
    if (key === this.lastRoomsKey) return;
    this.lastRoomsKey = key;
    this.roomsList.innerHTML = '';
    for (const r of rooms) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `room-item${r.id === activeId ? ' is-active' : ''}`;
      btn.dataset.roomId = r.id;
      const meta = r.metrics?.glbMb ? `${r.metrics.glbMb.toFixed(1)} MB` : r.source === 'local' ? 'Local' : '';
      const title = document.createElement('span');
      title.textContent = r.title;
      const detail = document.createElement('span');
      detail.className = 'room-meta';
      detail.textContent = meta;
      btn.append(title, detail);
      btn.addEventListener('click', () => this.cb.onSelectRoom(r.id));
      this.roomsList.appendChild(btn);
    }
  }

  private renderNLPresets(room: RoomEntry): void {
    this.nlPresetsWrap.innerHTML = '';
    for (const p of room.nlPresets || []) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'chip-btn';
      btn.textContent = p.label;
      btn.addEventListener('click', () => this.cb.onApplyNLPreset(p));
      this.nlPresetsWrap.appendChild(btn);
    }
  }

  private bindEvents(): void {
    this.itemSelect.addEventListener('change', () => this.cb.onSelectItem(this.itemSelect.value || null));
    this.positionFields.forEach((field, axis) => {
      field.addEventListener('change', () => this.cb.onPosition(axis === 0 ? 0 : 1, field.valueAsNumber));
      field.addEventListener('keydown', e => {
        if (e.key === 'Enter') field.blur();
      });
    });
    this.btnRooms.addEventListener('click', () => this.cb.onToggleDrawer('rooms'));
    this.btnWalk.addEventListener('click', () => this.cb.onSetMode('walk'));
    this.btnEdit.addEventListener('click', () => this.cb.onSetMode('edit'));
    this.btnLighting.addEventListener('click', () => this.cb.onToggleLighting());
    this.btnBefore.addEventListener('click', () => this.cb.onToggleBefore());
    this.btnNL.addEventListener('click', () => this.cb.onToggleDrawer('nl'));
    this.btnStudio.addEventListener('click', () => this.cb.onToggleDrawer('studio'));

    document.querySelectorAll<HTMLButtonElement>('[data-close-panel]').forEach((btn) => {
      btn.addEventListener('click', () => this.cb.onCloseDrawer());
    });

    this.lightMixSlider.addEventListener('input', () => {
      this.cb.onSetEveningMix(Number(this.lightMixSlider.value) / 100);
    });
    this.beforeSlider.addEventListener('input', () => {
      this.cb.onSetBeforeSplit(Number(this.beforeSlider.value));
    });

    document.querySelectorAll<HTMLButtonElement>('[data-gizmo]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const g = btn.dataset.gizmo as 'translate' | 'rotate' | 'scale';
        this.cb.onGizmoMode(g);
      });
    });

    this.btnUndo.addEventListener('click', () => this.cb.onUndo());
    this.btnRedo.addEventListener('click', () => this.cb.onRedo());
    this.btnDelete.addEventListener('click', () => this.cb.onDelete());

    this.colorPicker.addEventListener('input', () => {
      const tgt = this.colorTarget.value as 'selected' | 'walls' | 'floor';
      this.cb.onRecolor(tgt, this.colorPicker.value);
    });
    document.querySelectorAll<HTMLButtonElement>('.swatch').forEach((sw) => {
      sw.addEventListener('click', () => {
        const hex = sw.dataset.hex || '#F5F3EE';
        this.colorPicker.value = hex;
        const tgt = this.colorTarget.value as 'selected' | 'walls' | 'floor';
        this.cb.onRecolor(tgt, hex);
      });
    });

    document.querySelectorAll<HTMLButtonElement>('[data-add-preset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const kind = btn.dataset.addPreset as 'coffee_table' | 'armchair' | 'floor_lamp' | 'plant';
        this.cb.onAddPreset(kind);
      });
    });

    document.getElementById('btn-export-glb')?.addEventListener('click', () => this.cb.onExportGlb());
    document.getElementById('btn-export-spec')?.addEventListener('click', () => this.cb.onExportSpec());

    this.nlForm.addEventListener('submit', (e) => {
      e.preventDefault();
      this.cb.onSubmitNL(this.nlInput.value);
    });

    this.buildForm.addEventListener('submit', (e) => {
      e.preventDefault();
      if (this.buildFiles.files && this.buildFiles.files.length > 0) {
        this.cb.onBuildRoom(this.buildFiles.files, this.buildQuality.value);
      }
    });
    document.getElementById('btn-refine-selected')?.addEventListener('click', () => this.cb.onRefineSelected());
    document.getElementById('btn-rebake-room')?.addEventListener('click', () => this.cb.onRebakeRoom());

    window.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        this.cb.onCloseDrawer();
      }
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') {
        const tag = (document.activeElement?.tagName || '').toLowerCase();
        if (tag !== 'input' && tag !== 'textarea') {
          e.preventDefault();
          if (e.shiftKey) this.cb.onRedo();
          else this.cb.onUndo();
        }
      }
    });
  }

  private bindMobileJoystick(): void {
    const pad = document.getElementById('mobile-joystick');
    const knob = document.getElementById('joystick-knob');
    if (!pad || !knob) return;
    let pointerId: number | null = null;
    const maxR = 32;

    const update = (clientX: number, clientY: number) => {
      const rect = pad.getBoundingClientRect();
      const cx = rect.left + rect.width * 0.5;
      const cy = rect.top + rect.height * 0.5;
      let dx = clientX - cx;
      let dy = clientY - cy;
      const dist = Math.hypot(dx, dy);
      if (dist > maxR) {
        dx = (dx / dist) * maxR;
        dy = (dy / dist) * maxR;
      }
      knob.style.transform = `translate(${dx}px, ${dy}px)`;
      this.cb.onJoystick(dx / maxR, dy / maxR);
    };

    pad.addEventListener('pointerdown', (e) => {
      pointerId = e.pointerId;
      pad.setPointerCapture(pointerId);
      update(e.clientX, e.clientY);
    });
    pad.addEventListener('pointermove', (e) => {
      if (pointerId !== e.pointerId) return;
      update(e.clientX, e.clientY);
    });
    const reset = (e: PointerEvent) => {
      if (pointerId !== e.pointerId) return;
      pointerId = null;
      knob.style.transform = 'translate(0px, 0px)';
      this.cb.onJoystick(0, 0);
    };
    pad.addEventListener('pointerup', reset);
    pad.addEventListener('pointercancel', reset);
  }
}
