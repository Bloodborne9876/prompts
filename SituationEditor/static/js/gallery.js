'use strict';
// ============================================================
// ギャラリータブ
// ============================================================
let galleryData = {};  // { folderName: [{path, mtime, hires, tags}, ...] }

// 今日の日付を YYYY-MM-DD で返す
function todayStr() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
}

async function loadGallery(rebuild) {
  try {
    galleryData = await api.get('/api/gallery' + (rebuild ? '?rebuild=1' : ''));
    const sel = $('galFolder');
    const prev = sel.value;
    sel.innerHTML = Object.keys(galleryData).map(k =>
      `<option ${k === prev ? 'selected' : ''}>${k}</option>`
    ).join('');
    if (!sel.value && Object.keys(galleryData).length) sel.value = Object.keys(galleryData)[0];
    refreshGalleryView();
  } catch (e) {
    $('galCount').textContent = 'エラー: ' + e.message;
  }
}

// 現在の フォルダ/検索/日付 絞り込みを適用したエントリ一覧（{path, mtime, hires, tags}）を返す
// タグ絞り込みより手前の「表示範囲」。タグ雲の集計元にもなる
// 「フォルダ別に表示」がオフ（既定）の場合は全フォルダのエントリをまとめて返す
function baseGalleryEntries() {
  const byFolder = $('galByFolder').checked;
  const q = $('galSearch').value.toLowerCase();
  const dateFilter = $('galDate').value;  // '' or 'YYYY-MM-DD'

  const source = byFolder
    ? (galleryData[$('galFolder').value] || [])
    : Object.values(galleryData).flat().sort((a, b) => b.mtime - a.mtime);

  return source.filter(e => {
    if (q && !e.path.toLowerCase().includes(q)) return false;
    if (dateFilter) {
      const d = new Date(e.mtime * 1000);
      const ds = `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
      if (ds !== dateFilter) return false;
    }
    return true;
  });
}

// ============================================================
// ギャラリー タグ検索（表示中の画像だけが対象。全件インデックスの走査はしない）
// ============================================================
const galTag = { inc: new Set(), exc: new Set() };
const GAL_HIDDEN_TAGS_KEY = 'situGalHiddenTags';
let galHiddenTags = null;  // 遅延初期化（settings 読み込み後に使う）

// タグ雲に出さない「常時使うタグ」の集合。localStorage に保存が無ければ
// qualityHeader（例: best quality, score_7）を初期値にする
function getGalHiddenTags() {
  if (galHiddenTags) return galHiddenTags;
  try {
    const raw = localStorage.getItem(GAL_HIDDEN_TAGS_KEY);
    if (raw !== null) { galHiddenTags = new Set(JSON.parse(raw)); return galHiddenTags; }
  } catch {}
  galHiddenTags = new Set(splitTags(settings?.qualityHeader || '').map(normTag).filter(Boolean));
  return galHiddenTags;
}
function saveGalHiddenTags() {
  try { localStorage.setItem(GAL_HIDDEN_TAGS_KEY, JSON.stringify([...getGalHiddenTags()])); } catch {}
}

// "a, b, -c" -> {inc:Set(a,b), exc:Set(c)}（`-` `!` どちらでも除外にできる）
function parseGalTagQuery(q) {
  const inc = new Set(), exc = new Set();
  for (const part of (q || '').split(',')) {
    const t = part.trim();
    if (!t) continue;
    const term = normTag(t.replace(/^[-!]\s*/, ''));
    if (!term) continue;
    if (/^[-!]/.test(t)) exc.add(term); else inc.add(term);
  }
  return { inc, exc };
}

// entry.tags を結合したテキストの中に term（正規化済み）が単語境界つきで含まれるか
// サーバー側 gallery_tag (extract_tags) と同じ仕様（コード側にも明記の通り揃える）
function galHasTag(tagsJoined, term) {
  term = normTag(term);
  if (!term) return false;
  const pat = term.split(/\s+/).map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+');
  return new RegExp(`(?<![a-z0-9])${pat}(?![a-z0-9])`, 'i').test(tagsJoined);
}

// baseGalleryEntries() にタグ含む/除くを適用
function filteredGalleryEntries() {
  const base = baseGalleryEntries();
  if (!galTag.inc.size && !galTag.exc.size) return base;
  return base.filter(e => {
    const text = (e.tags || []).join(', ');
    if (galTag.inc.size && ![...galTag.inc].every(t => galHasTag(text, t))) return false;
    if (galTag.exc.size && [...galTag.exc].some(t => galHasTag(text, t))) return false;
    return true;
  });
}

// チップ操作 -> 検索文字列（手入力した条件はチップに戻さず文字列のまま使う）
function syncGalTagQueryInput() {
  const parts = [...galTag.inc].concat([...galTag.exc].map(t => '-' + t));
  $('galTagQuery').value = parts.join(', ');
}

// 表示範囲（baseGalleryEntries）内でのタグ出現数を集計（非表示タグは除く）
function galTagCounts(entries) {
  const hidden = getGalHiddenTags();
  const counts = new Map();
  for (const e of entries) {
    for (const t of (e.tags || [])) {
      if (hidden.has(t)) continue;
      counts.set(t, (counts.get(t) || 0) + 1);
    }
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

// タグ雲を描画（1クリック目=含む(AND) → 2クリック目=除外 → 3クリック目=解除、チップの✕で常時非表示に追加）
function renderGalTagCloud() {
  if ($('galTagPanel').style.display === 'none') return;  // 非表示中は計算しない
  const cloud = $('galTagCloud');
  cloud.innerHTML = '';
  const top = galTagCounts(baseGalleryEntries()).slice(0, 80);
  if (!top.length) {
    cloud.innerHTML = '<span class="hint">表示中の画像にタグ情報がありません</span>';
  } else {
    top.forEach(([tag, n]) => {
      const chip = document.createElement('span');
      chip.className = 'tagchip' + (galTag.inc.has(tag) ? ' on' : galTag.exc.has(tag) ? ' ex' : '');
      chip.title = `クリックで絞り込み（${n}枚）`;
      const label = document.createElement('span');
      label.textContent = tag;
      const count = document.createElement('span');
      count.style.opacity = '.6';
      count.textContent = n;
      const hideBtn = document.createElement('span');
      hideBtn.className = 'tagchip-hide';
      hideBtn.textContent = '✕';
      hideBtn.title = 'このタグを常時非表示にする（雲に出さない）';
      hideBtn.onclick = ev => {
        ev.stopPropagation();
        getGalHiddenTags().add(tag);
        saveGalHiddenTags();
        galTag.inc.delete(tag); galTag.exc.delete(tag);
        syncGalTagQueryInput();
        syncGalHiddenInput();
        renderGalTagCloud();
        renderGallery();
      };
      chip.append(label, count, hideBtn);
      chip.onclick = () => {
        if (galTag.inc.has(tag)) { galTag.inc.delete(tag); galTag.exc.add(tag); }
        else if (galTag.exc.has(tag)) { galTag.exc.delete(tag); }
        else { galTag.inc.add(tag); }
        syncGalTagQueryInput();
        renderGalTagCloud();
        renderGallery();
      };
      cloud.appendChild(chip);
    });
  }
  syncGalHiddenInput();
}

function syncGalHiddenInput() {
  $('galTagHidden').value = [...getGalHiddenTags()].sort().join(', ');
}

// フォルダ/検索/日付が変わった時用: タグ雲を計算し直してからグリッドを再描画
function refreshGalleryView() {
  renderGalTagCloud();
  renderGalTcCloud();
  renderGalHcSummary();
  renderGallery();
}
