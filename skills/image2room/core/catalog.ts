import { stock, groups } from '../furniture/catalog.ts';
import type { CompositePart, ObjectInteraction, Vec3 } from '../contract/types.ts';

export interface CatalogEntry {
  index: number;
  name: string;
  group: string;
  category: string;
  size: Vec3; // [width_x, depth_y, height_z]
  default_color: string;
  keywords: string[];
  interaction_hint?: ObjectInteraction['kind'];
  realistic_note: string;
}

const CATEGORY_MAP: Record<number, { category: string; keywords: string[]; interaction?: ObjectInteraction['kind']; note: string }> = {
  0: { category: 'sofa', keywords: ['sofa', 'couch', '蓝沙发', '沙发', 'loveseat'], interaction: 'seat', note: 'Upholstered two-seat sofa with tailored cushions and tapered wood legs' },
  1: { category: 'chair', keywords: ['armchair', 'lounge chair', '单椅', '休闲椅', 'accent chair'], interaction: 'seat', note: 'Single upholstered lounge armchair' },
  2: { category: 'bench', keywords: ['bench', '长椅', 'entry bench'], interaction: 'seat', note: 'Solid oak bench' },
  3: { category: 'chair', keywords: ['chair', 'dining chair', '餐椅', 'desk chair', '椅子', 'cafe chair'], interaction: 'seat', note: 'Bentwood dining/study chair' },
  4: { category: 'stool', keywords: ['stool', '圆凳', 'ottoman', 'bar stool'], interaction: 'seat', note: 'Compact round stool' },
  5: { category: 'bed', keywords: ['bed', 'double bed', '床', '大床', 'mattress'], interaction: 'seat', note: 'Double bed with upholstered headboard and layered bedding' },
  6: { category: 'chair', keywords: ['rocking chair', '摇椅', 'reading chair'], interaction: 'seat', note: 'Rattan-back reading armchair' },
  7: { category: 'sofa', keywords: ['large sofa', '3-seat sofa', '长沙发', 'sectional'], interaction: 'seat', note: 'Three-seat structured sofa' },
  8: { category: 'chair', keywords: ['beanbag', '懒人沙发', 'pouf'], interaction: 'seat', note: 'Soft floor lounge seat' },
  9: { category: 'stool', keywords: ['footstool', '脚凳', 'ottoman'], interaction: 'seat', note: 'Upholstered footstool' },
  10: { category: 'table', keywords: ['coffee table', '茶几', 'low table'], note: 'Low organic coffee table' },
  11: { category: 'desk', keywords: ['desk', 'writing desk', '书桌', 'reading desk', 'study desk'], interaction: 'drawer', note: 'Walnut writing desk with pull-out drawer' },
  12: { category: 'table', keywords: ['round table', '圆餐桌', 'dining table'], note: 'Round wooden dining table' },
  13: { category: 'table', keywords: ['square table', 'cafe table', '双人桌', '方桌', 'bistro table'], note: 'Compact two-seat square cafe/breakfast table' },
  14: { category: 'side_table', keywords: ['side table', '边几', 'end table'], note: 'Two-tier side table' },
  15: { category: 'side_table', keywords: ['stump table', '木桩', 'bedside stool'], note: 'Turned solid wood side stool' },
  16: { category: 'side_table', keywords: ['glass table', '花几', 'plant stand'], note: 'Glass-top accent stand' },
  17: { category: 'desk', keywords: ['vanity', '梳妆台', 'dressing table'], interaction: 'drawer', note: 'Dressing table with storage drawer' },
  18: { category: 'desk', keywords: ['drafting desk', '绘画桌', 'studio desk'], note: 'Studio worktable' },
  19: { category: 'desk', keywords: ['computer desk', '电脑桌', 'workstation'], interaction: 'drawer', note: 'Workstation desk with drawer' },
  20: { category: 'bookshelf', keywords: ['bookshelf', 'bookcase', '书架', '藏书架', 'shelf'], note: 'Tall multi-tier bookcase with books' },
  21: { category: 'drawer_cabinet', keywords: ['sideboard', 'low cabinet', '矮柜', 'credenza'], interaction: 'drawer', note: 'Low woven-front storage cabinet' },
  22: { category: 'wardrobe', keywords: ['wardrobe', 'closet', '衣柜', 'armoire'], interaction: 'door', note: 'Two-door standing wardrobe' },
  23: { category: 'tv_cabinet', keywords: ['tv cabinet', 'tv stand', '电视柜', 'media console'], interaction: 'drawer', note: 'Media console with TV display' },
  24: { category: 'drawer_cabinet', keywords: ['dresser', 'record cabinet', '唱片柜', 'cabinet', '柜子'], interaction: 'drawer', note: 'Standing wooden storage cabinet' },
  25: { category: 'drawer_cabinet', keywords: ['nightstand', 'bedside table', '床头柜'], interaction: 'drawer', note: 'Bedside nightstand with top drawer' },
  26: { category: 'bookshelf', keywords: ['plant shelf', '花架', 'display rack'], note: 'Multi-level display rack' },
  27: { category: 'drawer_cabinet', keywords: ['storage chest', '收纳箱', 'trunk'], interaction: 'drawer', note: 'Low storage chest' },
  28: { category: 'bookshelf', keywords: ['cube shelf', '书橱', 'grid bookcase'], note: 'Grid cube bookshelf' },
  29: { category: 'drawer_cabinet', keywords: ['shoe rack', '鞋架', 'entry cabinet'], note: 'Entryway shoe cabinet' },
  30: { category: 'lamp', keywords: ['floor lamp', 'shade lamp', '落地灯', '布罩灯'], interaction: 'light', note: 'Fabric-shade standing floor lamp' },
  31: { category: 'lamp', keywords: ['mushroom lamp', '蘑菇灯', 'accent lamp'], interaction: 'light', note: 'Sculptural dome floor lamp' },
  32: { category: 'lamp', keywords: ['tripod lamp', '三脚灯'], interaction: 'light', note: 'Tripod wooden floor lamp' },
  33: { category: 'lamp', keywords: ['lantern lamp', '纸灯笼', 'ambient lamp'], interaction: 'light', note: 'Diffused paper lantern floor lamp' },
  34: { category: 'lamp', keywords: ['reading lamp', 'task lamp', '阅读灯', 'arc lamp'], interaction: 'light', note: 'Focused brass/metal reading floor lamp' },
  35: { category: 'lamp', keywords: ['globe lamp', '雪人灯', 'modern lamp'], interaction: 'light', note: 'Stacked globe ambient lamp' },
  36: { category: 'plant', keywords: ['fiddle leaf fig', '琴叶榕', 'tall plant'], note: 'Potted fiddle-leaf fig indoor tree' },
  37: { category: 'plant', keywords: ['cactus', '仙人掌'], note: 'Potted desert cactus' },
  38: { category: 'plant', keywords: ['snake plant', '虎尾兰'], note: 'Potted architectural snake plant' },
  39: { category: 'plant', keywords: ['daisy', '小雏菊', 'flowers'], note: 'Potted flowering plant' },
  40: { category: 'plant', keywords: ['citrus tree', '橘子树'], note: 'Potted indoor citrus tree' },
  41: { category: 'plant', keywords: ['banana plant', '芭蕉'], note: 'Tall broad-leaf tropical plant' },
  42: { category: 'plant', keywords: ['hydrangea', '绣球'], note: 'Potted blooming shrub' },
  43: { category: 'plant', keywords: ['monstera', '龟背竹', 'plant', '绿植'], note: 'Potted monstera deliciosa' },
  44: { category: 'rug', keywords: ['rug', 'carpet', '地毯', '向阳地毯'], note: 'Large rectangular woven area rug' },
  45: { category: 'rug', keywords: ['round rug', '圆毯'], note: 'Circular woven rug' },
  46: { category: 'rug', keywords: ['mat', 'woven rug', '编织毯'], note: 'Textured flat-weave rug' },
  47: { category: 'rug', keywords: ['runner rug', '长廊毯'], note: 'Hallway runner rug' },
  48: { category: 'rug', keywords: ['cream rug', '奶油毯'], note: 'Soft neutral area rug' },
  49: { category: 'rug', keywords: ['checkered rug', '棋盘毯'], note: 'Patterned grid area rug' },
};

export function listCatalog(): CatalogEntry[] {
  return stock.map((item, index) => {
    const info = CATEGORY_MAP[index] ?? { category: 'furniture', keywords: [item.name], note: item.name };
    return {
      index,
      name: item.name,
      group: groups[item.group] ?? '其他',
      category: info.category,
      size: [item.w, item.d, item.h],
      default_color: item.color,
      keywords: [item.name, ...info.keywords],
      interaction_hint: info.interaction,
      realistic_note: info.note,
    };
  });
}

export function matchCatalogItem(query: string, preferredCategory?: string): CatalogEntry | null {
  const q = query.toLowerCase().trim();
  const entries = listCatalog();
  let best: CatalogEntry | null = null;
  let bestScore = 0;

  for (const entry of entries) {
    let score = 0;
    if (preferredCategory && entry.category === preferredCategory) score += 4;
    for (const kw of entry.keywords) {
      const k = kw.toLowerCase();
      if (q === k) score += 10;
      else if (q.includes(k) || k.includes(q)) score += 5;
    }
    if (score > bestScore) {
      bestScore = score;
      best = entry;
    }
  }
  return bestScore > 0 ? best : null;
}

/**
 * Constrained procedural composite recipes for objects not directly covered by the 50-item catalog
 * (e.g., coffee bar counter, radiator, wall-mounted artwork, custom architectural reading desk).
 * Strictly declarative geometry data — never executes code from input.
 */
export function buildCompositeRecipe(kind: string, size: Vec3, primaryColor: string, accentColor = '#3c4760'): CompositePart[] {
  const [w, d, h] = size;
  if (kind === 'bar_counter') {
    return [
      { shape: 'box', position: [0, 0, 0], size: [w * 0.96, d * 0.86, h * 0.9], color: accentColor, roughness: 0.65 },
      { shape: 'round_box', position: [0, 0, h * 0.9], size: [w, d, h * 0.1], color: primaryColor, roughness: 0.45 },
      { shape: 'cylinder', position: [-w * 0.28, 0, h], size: [0.3, 0.3, 0.28], color: '#9ca6b8', roughness: 0.3, metalness: 0.7 },
    ];
  }
  if (kind === 'reading_desk_composite') {
    const legH = h - 0.06;
    const dx = w * 0.44;
    const dy = d * 0.4;
    return [
      { shape: 'round_box', position: [0, 0, legH], size: [w, d, 0.06], color: primaryColor, roughness: 0.5 },
      { shape: 'box', position: [-dx, -dy, 0], size: [0.06, 0.06, legH], color: accentColor, roughness: 0.45 },
      { shape: 'box', position: [dx, -dy, 0], size: [0.06, 0.06, legH], color: accentColor, roughness: 0.45 },
      { shape: 'box', position: [-dx, dy, 0], size: [0.06, 0.06, legH], color: accentColor, roughness: 0.45 },
      { shape: 'box', position: [dx, dy, 0], size: [0.06, 0.06, legH], color: accentColor, roughness: 0.45 },
      { shape: 'box', position: [w * 0.22, 0, legH - 0.18], size: [w * 0.42, d * 0.82, 0.16], color: primaryColor, roughness: 0.55 },
    ];
  }
  if (kind === 'radiator') {
    return [
      { shape: 'round_box', position: [0, 0, 0], size: [w, d, h], color: primaryColor, roughness: 0.35, metalness: 0.25 },
    ];
  }
  if (kind === 'wall_art') {
    return [
      { shape: 'box', position: [0, 0, 0], size: [w, d, h], color: accentColor, roughness: 0.5 },
      { shape: 'box', position: [0, d * 0.3, h * 0.08], size: [w * 0.84, d * 0.5, h * 0.84], color: primaryColor, roughness: 0.85 },
    ];
  }
  return [
    { shape: 'round_box', position: [0, 0, 0], size: [w, d, h], color: primaryColor, roughness: 0.72 },
  ];
}
