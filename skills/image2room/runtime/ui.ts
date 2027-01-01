import { stock } from './catalog-bridge.ts';
import type { RoomDocument, RoomStyle } from './contract.ts';

export interface HudCallbacks {
  onViewChange(mode: 'walk' | 'top' | 'camera' | 'reverse'): void;
  onStyleChange(style: RoomStyle): void;
  onUndo(): void;
  onRedo(): void;
  onSelectObject(id: string | null): void;
  onMoveSelected(dx: number, dy: number): void;
  onRotateSelected(deltaDeg: number): void;
  onRecolorSelected(hex: string, materialId?: string): void;
  onReplaceSelected(catalogIndex: number): void;
  onTriggerInteraction(id: string, payload?: Record<string, unknown>): void;
  onStandUp(): void;
  onExportJson(): void;
  onImportJson(text: string): void;
  onKeyHold(key: 'w' | 'a' | 's' | 'd', active: boolean): void;
  onBadgeClick(objectId: string): void;
}

export interface RuntimeHud {
  rootEl: HTMLDivElement;
  canvas: HTMLCanvasElement;
  sync(state: {
    room: RoomDocument;
    viewMode: 'walk' | 'top' | 'camera' | 'reverse';
    style: RoomStyle;
    selectedObjectId: string | null;
    seatedObjectId: string | null;
    canUndo: boolean;
    canRedo: boolean;
    readOnly: boolean;
  }): void;
  updateBadges(positions: Array<{ objectId: string; text: string; x: number; y: number; visible: boolean }>): void;
  notify(msg: string, durationMs?: number): void;
  dispose(): void;
}

const FALLBACK_MIN_CSS = `.i2r-root{position:relative;width:100%;height:100%;overflow:hidden}.i2r-canvas{display:block;width:100%;height:100%;touch-action:none}`;

export function createRuntimeHud(container: HTMLElement, callbacks: HudCallbacks): RuntimeHud {
  if (typeof document !== 'undefined' && !document.head.querySelector('style[data-i2r-fallback]')) {
    const s = document.createElement('style');
    s.dataset.i2rFallback = '1';
    s.textContent = FALLBACK_MIN_CSS;
    document.head.appendChild(s);
  }

  const rootEl = document.createElement('div');
  rootEl.className = 'i2r-root';
  container.replaceChildren(rootEl);

  const canvas = document.createElement('canvas');
  canvas.className = 'i2r-canvas';
  canvas.tabIndex = 0;
  canvas.setAttribute('aria-label', 'Image2Room 3D 房间视图');
  rootEl.appendChild(canvas);

  const badgeLayer = document.createElement('div');
  badgeLayer.className = 'i2r-badges';
  badgeLayer.dataset.role = 'badge-layer';
  rootEl.appendChild(badgeLayer);

  // Top Bar
  const topbar = document.createElement('header');
  topbar.className = 'i2r-topbar';
  topbar.dataset.role = 'topbar';
  topbar.innerHTML = `
    <div class="i2r-brand">
      <strong data-role="room-title">Image2Room</strong>
      <span class="i2r-meta" data-role="room-meta">v1</span>
    </div>
    <div class="i2r-group" role="group" aria-label="视角切换">
      <button type="button" class="i2r-btn" data-action="view-walk">漫游</button>
      <button type="button" class="i2r-btn" data-action="view-top">俯视</button>
      <button type="button" class="i2r-btn" data-action="view-camera">原机位</button>
      <button type="button" class="i2r-btn" data-action="view-reverse">反向</button>
    </div>
    <div class="i2r-group">
      <select class="i2r-select" data-role="style-select" aria-label="画面风格">
        <option value="realistic">写实</option>
        <option value="cartoon">卡通</option>
        <option value="lowpoly">低多边形</option>
      </select>
      <button type="button" class="i2r-btn" data-action="undo" aria-label="撤销">撤销</button>
      <button type="button" class="i2r-btn" data-action="redo" aria-label="重做">重做</button>
      <button type="button" class="i2r-btn" data-action="export-json" aria-label="导出 JSON">保存</button>
      <button type="button" class="i2r-btn" data-action="import-json" aria-label="导入 JSON">导入</button>
      <button type="button" class="i2r-btn is-accent" data-action="toggle-panel" aria-expanded="false">编辑</button>
      <input type="file" accept=".json,application/json" data-role="import-input" hidden />
    </div>
  `;
  rootEl.appendChild(topbar);

  // Collapsible Inspector (collapsed by default on narrow mobile screens, expanded on desktop)
  let panelOpen = typeof window !== 'undefined' ? window.innerWidth >= 760 : true;
  const inspector = document.createElement('aside');
  inspector.className = 'i2r-inspector';
  inspector.dataset.role = 'inspector';
  inspector.hidden = !panelOpen;
  inspector.innerHTML = `
    <section class="i2r-sec">
      <div class="i2r-sec-title"><span>场景交互</span></div>
      <div class="i2r-chips" data-role="interaction-list"></div>
    </section>
    <section class="i2r-sec" data-role="edit-section">
      <div class="i2r-sec-title">
        <span>物件编辑</span>
        <span data-role="lock-badge"></span>
      </div>
      <div class="i2r-row">
        <select class="i2r-select" data-role="object-select" aria-label="选择物件"></select>
        <input type="color" class="i2r-color" data-role="color-input" aria-label="修改颜色" value="#6e472d" />
      </div>
      <div class="i2r-row">
        <select class="i2r-select" data-role="material-select" aria-label="替换材质"></select>
      </div>
      <div class="i2r-row" data-role="open-ratio-row" hidden>
        <span class="i2r-meta" data-role="open-ratio-label">开合 0%</span>
        <input type="range" min="0" max="100" step="1" value="0" style="flex:1" data-role="open-ratio-slider" aria-label="开合比例" />
      </div>
      <div class="i2r-grid4">
        <button type="button" class="i2r-btn" data-action="move-x-neg">左 10cm</button>
        <button type="button" class="i2r-btn" data-action="move-x-pos">右 10cm</button>
        <button type="button" class="i2r-btn" data-action="move-y-pos">前 10cm</button>
        <button type="button" class="i2r-btn" data-action="move-y-neg">后 10cm</button>
      </div>
      <div class="i2r-row">
        <button type="button" class="i2r-btn" data-action="rot-ccw">↺ 45°</button>
        <button type="button" class="i2r-btn" data-action="rot-cw">↻ 45°</button>
      </div>
      <div class="i2r-row">
        <select class="i2r-select" data-role="catalog-replace" aria-label="替换内置家具"></select>
        <button type="button" class="i2r-btn" data-action="apply-replace">替换</button>
      </div>
    </section>
  `;
  rootEl.appendChild(inspector);

  // Populate 50 catalog options once
  const catalogSelect = inspector.querySelector('[data-role="catalog-replace"]') as HTMLSelectElement;
  stock.forEach((item, idx) => {
    const opt = document.createElement('option');
    opt.value = String(idx);
    opt.textContent = `${String(idx).padStart(2, '0')} · ${item.name}`;
    catalogSelect.appendChild(opt);
  });

  // Seated exit banner
  const seatBanner = document.createElement('div');
  seatBanner.className = 'i2r-seat-banner';
  seatBanner.dataset.role = 'seat-banner';
  seatBanner.hidden = true;
  seatBanner.innerHTML = `
    <span data-role="seat-label">已入座</span>
    <button type="button" class="i2r-btn is-active" data-action="stand-up">起身离开 (Esc)</button>
  `;
  rootEl.appendChild(seatBanner);

  // Walk Touch D-pad
  const pad = document.createElement('div');
  pad.className = 'i2r-pad';
  pad.dataset.role = 'touch-pad';
  pad.innerHTML = `
    <button type="button" data-key="w" aria-label="前进">▲</button>
    <button type="button" data-key="a" aria-label="左移">◀</button>
    <button type="button" data-key="s" aria-label="后退">▼</button>
    <button type="button" data-key="d" aria-label="右移">▶</button>
  `;
  rootEl.appendChild(pad);

  const statusEl = document.createElement('output');
  statusEl.className = 'i2r-status';
  statusEl.dataset.role = 'status';
  statusEl.setAttribute('aria-live', 'polite');
  rootEl.appendChild(statusEl);

  let statusTimer: ReturnType<typeof setTimeout> | null = null;
  const notify = (msg: string, durationMs = 2600) => {
    statusEl.textContent = msg;
    if (statusTimer) clearTimeout(statusTimer);
    if (msg && durationMs > 0) {
      statusTimer = setTimeout(() => {
        statusEl.textContent = '';
      }, durationMs);
    }
  };

  // Wire topbar & inspector events
  const q = <E extends HTMLElement>(sel: string) => rootEl.querySelector(sel) as E;
  const toggleBtn = q<HTMLButtonElement>('[data-action="toggle-panel"]');
  const syncPanelVisibility = () => {
    inspector.hidden = !panelOpen;
    toggleBtn.setAttribute('aria-expanded', String(panelOpen));
    toggleBtn.textContent = panelOpen ? '收起' : '编辑';
  };
  syncPanelVisibility();

  rootEl.addEventListener('click', (ev) => {
    const target = (ev.target as HTMLElement | null)?.closest<HTMLElement>('[data-action],[data-interact-id],[data-badge-id]');
    if (!target) return;
    if (target.dataset.badgeId) {
      callbacks.onBadgeClick(target.dataset.badgeId);
      return;
    }
    if (target.dataset.interactId) {
      callbacks.onTriggerInteraction(target.dataset.interactId);
      return;
    }
    switch (target.dataset.action) {
      case 'view-walk':
        callbacks.onViewChange('walk');
        break;
      case 'view-top':
        callbacks.onViewChange('top');
        break;
      case 'view-camera':
        callbacks.onViewChange('camera');
        break;
      case 'view-reverse':
        callbacks.onViewChange('reverse');
        break;
      case 'undo':
        callbacks.onUndo();
        break;
      case 'redo':
        callbacks.onRedo();
        break;
      case 'export-json':
        callbacks.onExportJson();
        break;
      case 'import-json':
        q<HTMLInputElement>('[data-role="import-input"]').click();
        break;
      case 'toggle-panel':
        panelOpen = !panelOpen;
        syncPanelVisibility();
        break;
      case 'move-x-neg':
        callbacks.onMoveSelected(-0.1, 0);
        break;
      case 'move-x-pos':
        callbacks.onMoveSelected(0.1, 0);
        break;
      case 'move-y-pos':
        callbacks.onMoveSelected(0, 0.1);
        break;
      case 'move-y-neg':
        callbacks.onMoveSelected(0, -0.1);
        break;
      case 'rot-ccw':
        callbacks.onRotateSelected(45);
        break;
      case 'rot-cw':
        callbacks.onRotateSelected(-45);
        break;
      case 'apply-replace':
        callbacks.onReplaceSelected(Number.parseInt(catalogSelect.value, 10));
        break;
      case 'stand-up':
        callbacks.onStandUp();
        break;
    }
  });

  q<HTMLSelectElement>('[data-role="style-select"]').addEventListener('change', (ev) => {
    callbacks.onStyleChange((ev.target as HTMLSelectElement).value as RoomStyle);
  });

  const objSelect = q<HTMLSelectElement>('[data-role="object-select"]');
  objSelect.addEventListener('change', () => {
    callbacks.onSelectObject(objSelect.value || null);
  });

  const colorInput = q<HTMLInputElement>('[data-role="color-input"]');
  colorInput.addEventListener('input', () => {
    callbacks.onRecolorSelected(colorInput.value);
  });

  const materialSelect = q<HTMLSelectElement>('[data-role="material-select"]');
  materialSelect.addEventListener('change', () => {
    if (materialSelect.value) {
      const hex = materialSelect.selectedOptions[0]?.dataset.color ?? colorInput.value;
      callbacks.onRecolorSelected(hex, materialSelect.value);
    }
  });

  const ratioSlider = q<HTMLInputElement>('[data-role="open-ratio-slider"]');
  ratioSlider.addEventListener('input', () => {
    const activeId = objSelect.value;
    if (!activeId) return;
    const ratio = Number.parseInt(ratioSlider.value, 10) / 100;
    q('[data-role="open-ratio-label"]').textContent = `开合 ${Math.round(ratio * 100)}%`;
    callbacks.onTriggerInteraction(activeId, { open_ratio: ratio });
  });

  const importInput = q<HTMLInputElement>('[data-role="import-input"]');
  importInput.addEventListener('change', async () => {
    const file = importInput.files?.[0];
    if (!file) return;
    if (file.size > 4 * 1024 * 1024) {
      notify('文件超过 4MB 上限，已拒绝导入');
      importInput.value = '';
      return;
    }
    const text = await file.text();
    callbacks.onImportJson(text);
    importInput.value = '';
  });

  // Touch & pointer handlers on D-pad
  for (const btn of pad.querySelectorAll<HTMLButtonElement>('button[data-key]')) {
    const key = btn.dataset.key as 'w' | 'a' | 's' | 'd';
    const start = (e: Event) => {
      e.preventDefault();
      callbacks.onKeyHold(key, true);
    };
    const end = (e: Event) => {
      e.preventDefault();
      callbacks.onKeyHold(key, false);
    };
    btn.addEventListener('pointerdown', start);
    btn.addEventListener('pointerup', end);
    btn.addEventListener('pointercancel', end);
    btn.addEventListener('pointerleave', end);
    btn.addEventListener('touchstart', start, { passive: false });
    btn.addEventListener('touchend', end, { passive: false });
    btn.addEventListener('touchcancel', end, { passive: false });
  }

  const badgeEls = new Map<string, HTMLButtonElement>();

  return {
    rootEl,
    canvas,
    sync(state) {
      q('[data-role="room-title"]').textContent = state.room.meta.title;
      q('[data-role="room-meta"]').textContent = `v${state.room.meta.revision} · ${state.style}`;
      q<HTMLSelectElement>('[data-role="style-select"]').value = state.style;

      for (const mode of ['walk', 'top', 'camera', 'reverse'] as const) {
        q<HTMLButtonElement>(`[data-action="view-${mode}"]`).classList.toggle('is-active', state.viewMode === mode);
      }

      q<HTMLButtonElement>('[data-action="undo"]').disabled = !state.canUndo || state.readOnly;
      q<HTMLButtonElement>('[data-action="redo"]').disabled = !state.canRedo || state.readOnly;
      q<HTMLElement>('[data-role="edit-section"]').hidden = state.readOnly;
      pad.hidden = state.viewMode !== 'walk';

      // Seat banner
      seatBanner.hidden = !state.seatedObjectId;
      if (state.seatedObjectId) {
        const seatObj = state.room.objects.find((o) => o.id === state.seatedObjectId);
        q('[data-role="seat-label"]').textContent = `已坐下：${seatObj?.name ?? state.seatedObjectId}`;
      }

      // Interactive items chips (objects + unclaimed shell openings)
      const listEl = q('[data-role="interaction-list"]');
      listEl.replaceChildren();
      const claimedOpenings = new Set<string>();
      for (const obj of state.room.objects) {
        if (typeof obj.interaction?.state.opening_id === 'string') {
          claimedOpenings.add(obj.interaction.state.opening_id);
        }
        if (!obj.interaction) continue;
        const chip = document.createElement('button');
        chip.type = 'button';
        chip.className = 'i2r-chip';
        chip.dataset.interactId = obj.id;
        let label = obj.name;
        let active = false;
        if (obj.interaction.kind === 'light') {
          active = Boolean(obj.interaction.state.on);
          label = `${obj.name} · ${active ? '开' : '关'}`;
        } else if (
          obj.interaction.kind === 'curtain' ||
          obj.interaction.kind === 'door' ||
          obj.interaction.kind === 'drawer'
        ) {
          const r = typeof obj.interaction.state.open_ratio === 'number' ? obj.interaction.state.open_ratio : 0;
          active = r > 0.5;
          label = `${obj.name} · ${Math.round(r * 100)}%`;
        } else if (obj.interaction.kind === 'seat') {
          active = state.seatedObjectId === obj.id;
          label = `${obj.name} · ${active ? '起身' : '坐下'}`;
        }
        chip.classList.toggle('is-on', active);
        chip.textContent = label;
        listEl.appendChild(chip);
      }

      for (const op of state.room.shell.openings) {
        if (!op.interactive || claimedOpenings.has(op.id)) continue;
        const chip = document.createElement('button');
        chip.type = 'button';
        chip.className = 'i2r-chip';
        chip.dataset.interactId = op.id;
        const r = op.interactive.open_ratio;
        chip.classList.toggle('is-on', r > 0.5);
        chip.textContent = `${op.id} · ${Math.round(r * 100)}%`;
        listEl.appendChild(chip);
      }

      // Object selector & controls
      const currentSelected = state.selectedObjectId ?? state.room.objects[0]?.id ?? '';
      objSelect.replaceChildren();
      for (const obj of state.room.objects) {
        const opt = document.createElement('option');
        opt.value = obj.id;
        opt.textContent = `${obj.name} (${obj.id})`;
        objSelect.appendChild(opt);
      }
      if (currentSelected && state.room.objects.some((o) => o.id === currentSelected)) {
        objSelect.value = currentSelected;
      }
      const activeObj = state.room.objects.find((o) => o.id === objSelect.value);
      materialSelect.replaceChildren();
      for (const [matId, matSpec] of Object.entries(state.room.materials)) {
        const opt = document.createElement('option');
        opt.value = matId;
        opt.dataset.color = matSpec.color;
        opt.textContent = `${matId} (${matSpec.color})`;
        materialSelect.appendChild(opt);
      }
      const ratioRow = q<HTMLElement>('[data-role="open-ratio-row"]');
      if (activeObj) {
        colorInput.value = activeObj.color;
        if (state.room.materials[activeObj.material_id]) {
          materialSelect.value = activeObj.material_id;
        }
        q('[data-role="lock-badge"]').textContent = activeObj.locked ? '保留锚点' : '';
        if (activeObj.asset.kind === 'catalog' && typeof activeObj.asset.catalog_index === 'number') {
          catalogSelect.value = String(activeObj.asset.catalog_index);
        }
        const kind = activeObj.interaction?.kind;
        if (kind === 'curtain' || kind === 'door' || kind === 'drawer') {
          const r = typeof activeObj.interaction?.state.open_ratio === 'number' ? activeObj.interaction.state.open_ratio : 0;
          ratioRow.hidden = false;
          ratioSlider.value = String(Math.round(r * 100));
          q('[data-role="open-ratio-label"]').textContent = `开合 ${Math.round(r * 100)}%`;
        } else {
          ratioRow.hidden = true;
        }
      } else {
        ratioRow.hidden = true;
      }
    },
    updateBadges(positions) {
      const seen = new Set<string>();
      for (const item of positions) {
        seen.add(item.objectId);
        let el = badgeEls.get(item.objectId);
        if (!el) {
          el = document.createElement('button');
          el.type = 'button';
          el.className = 'i2r-badge';
          el.dataset.badgeId = item.objectId;
          badgeLayer.appendChild(el);
          badgeEls.set(item.objectId, el);
        }
        el.textContent = item.text;
        el.hidden = !item.visible;
        if (item.visible) {
          el.style.left = `${item.x.toFixed(1)}px`;
          el.style.top = `${item.y.toFixed(1)}px`;
        }
      }
      for (const [id, el] of badgeEls) {
        if (!seen.has(id)) {
          el.remove();
          badgeEls.delete(id);
        }
      }
    },
    notify,
    dispose() {
      if (statusTimer) clearTimeout(statusTimer);
      rootEl.remove();
    },
  };
}
