'use strict';
// ============================================================
// ギャラリー 🖐 手の崩れ (app/analysis/handcheck.py の HandChecker。/api/handcheck/*、Issue #2)
// 画像の hc = [崩れ度 0〜1, 見つかった手の数] (未確認なら無し)
// ============================================================
const GAL_HC_KEY = 'situGalHc';
let galHcPoll = null;

function galHcPanelOpen() { return $('galHcPanel').style.display !== 'none'; }
function galHcThreshold() {
  const v = parseFloat($('galHcTh').value);
  return isNaN(v) ? 0.35 : v;
}
const galHcBad = e => e.hc && e.hc[0] >= galHcThreshold();

function galHcFilterEntries(entries) {
  if (!galHcPanelOpen()) return entries;
  const mode = $('galHcFilter').value;
  if (mode === 'bad') entries = entries.filter(galHcBad);
  else if (mode === 'ok') entries = entries.filter(e => e.hc && e.hc[1] && !galHcBad(e));
  else if (mode === 'nohand') entries = entries.filter(e => e.hc && !e.hc[1]);
  else if (mode === 'none') entries = entries.filter(e => !e.hc);
  if ($('galHcSort').checked) {
    entries = [...entries].sort((a, b) => (b.hc?.[0] ?? -1) - (a.hc?.[0] ?? -1) || b.mtime - a.mtime);
  }
  return entries;
}

// 表示範囲 (🖐 の絞り込み前) の集計
function renderGalHcSummary() {
  if (!galHcPanelOpen()) return;
  let checked = 0, bad = 0, nohand = 0, unchecked = 0;
  for (const e of galTcFilterEntries(filteredGalleryEntries())) {
    if (!e.hc) { unchecked++; continue; }
    checked++;
    if (!e.hc[1]) nohand++;
    else if (galHcBad(e)) bad++;
  }
  $('galHcSummary').textContent = `確認済み ${checked} 枚 (崩れ ${bad} / 手なし ${nohand})${unchecked ? ` / 未確認 ${unchecked} 枚` : ''}`;
}

// カードに出す1行 (renderGallery から呼ぶ)
function galHcLine(hc) {
  if (!hc || !galHcPanelOpen()) return null;
  const [score, n] = hc;
  const el = document.createElement('div');
  const bad = score >= galHcThreshold();
  el.style.cssText = 'font-size:11px;margin-top:2px;color:' + (bad ? 'var(--warn, #e0a030)' : 'var(--fg-dim)');
  el.textContent = !n ? '手なし' : (bad ? '⚠ ' : '') + `手の崩れ ${score.toFixed(2)} (${n})`;
  el.title = '手の周りを切り抜いてタガーで読んだ「崩れ」系タグ (bad hands など) の確率の最大。目安なので最後は目で確かめる';
  return el;
}

function galHcStatusText(st) {
  if (st.error) return '⚠ ' + st.error;
  if (st.running) return `確認中 ${st.done}/${st.total}${st.current ? ' — ' + st.current : ''}`;
  return `確認済み ${st.cached} 枚`;
}

async function pollGalHc() {
  clearTimeout(galHcPoll);
  try {
    const st = await api.get('/api/handcheck/status');
    $('galHcStatus').textContent = galHcStatusText(st);
    if (st.running) {
      if (Date.now() - (pollGalHc.lastReload || 0) > 30000) { pollGalHc.lastReload = Date.now(); await loadGallery(); }
      galHcPoll = setTimeout(pollGalHc, 2000); return;
    }
    if (galHcPoll !== null) { galHcPoll = null; await loadGallery(); }
  } catch (e) { $('galHcStatus').textContent = e.message; }
}

function saveGalHcPrefs() {
  try {
    localStorage.setItem(GAL_HC_KEY, JSON.stringify({
      open: galHcPanelOpen(), filter: $('galHcFilter').value, th: $('galHcTh').value,
      sort: $('galHcSort').checked, mode: $('galHcRegenMode').value,
    }));
  } catch {}
}
(function loadGalHcPrefs() {
  try {
    const p = JSON.parse(localStorage.getItem(GAL_HC_KEY) || '{}');
    if (p.open) $('galHcPanel').style.display = '';
    if (p.filter) $('galHcFilter').value = p.filter;
    if (p.th) $('galHcTh').value = p.th;
    if (p.sort != null) $('galHcSort').checked = p.sort;
    if (p.mode) $('galHcRegenMode').value = p.mode;
  } catch {}
})();

// 崩れた画像を作り直す: 手の修正 (Hand Detailer) をかけて同じ seed / 別の seed でフリー生成に積む。
// 同じ seed でも、すでに手の修正がかかった画像・同時生成の2枚目以降は同じ絵にならないので別の seed にする
async function galHcRegen(items) {
  const mode = $('galHcRegenMode').value;
  let queued = 0, reseeded = 0, last = null;
  const errors = [];
  for (const it of items) {
    try {
      const info = await api.get('/api/imageinfo?path=' + encodeURIComponent(it.path) + '&src=' + encodeURIComponent(it.src || 'output'));
      const r0 = freeRegenBody(info.parameters);
      const body = { ...r0.body, handFix: true };
      const handDone = r0.detailers.some(d => /hand/i.test(d));
      if (mode === 'reseed' || handDone || r0.batchPos > 0) {
        body.seed = -1;
        if (mode !== 'reseed') reseeded++;
      }
      last = await api.post('/api/generate-free', body);
      queued++;
    } catch (e) { errors.push(`${it.path}: ${e.message}`); }
  }
  let msg = queued ? `${queued} 枚を作り直しに積みました (待機 ${last.queued} 件)` : '積めませんでした';
  if (reseeded) msg += ` / うち ${reseeded} 枚は手の修正済み・同時生成の2枚目以降なので別の seed`;
  if (errors.length) msg += ` / ⚠ ${errors.length} 枚失敗`;
  $('galHcStatus').textContent = msg;
  if (errors.length) console.warn('手の崩れの作り直しに失敗:', errors);
}

$('galHcToggle').onclick = () => {
  const panel = $('galHcPanel');
  panel.style.display = galHcPanelOpen() ? 'none' : '';
  saveGalHcPrefs();
  if (galHcPanelOpen()) { pollGalHc(); renderGalHcSummary(); }
  renderGallery();
};
for (const id of ['galHcFilter', 'galHcSort']) {
  $(id).onchange = () => { galExpandGroup = null; saveGalHcPrefs(); renderGallery(); };
}
$('galHcTh').addEventListener('change', () => { saveGalHcPrefs(); renderGalHcSummary(); renderGallery(); });
$('galHcRegenMode').onchange = saveGalHcPrefs;
$('galHcRun').onclick = async () => {
  const items = filteredGalleryEntries().map(e => ({ src: e.src || 'output', path: e.path }));
  if (!items.length) { alert('表示中の画像がありません'); return; }
  try {
    const res = await api.post('/api/handcheck/analyze', { items });
    $('galHcStatus').textContent = res.queued ? `${res.queued} 枚を確認に回しました` : 'すべて確認済みです';
    if (res.queued || res.status.running) { pollGalHc.lastReload = Date.now(); galHcPoll = setTimeout(pollGalHc, 1000); }
  } catch (e) { $('galHcStatus').textContent = '⚠ ' + e.message; }
};
$('galHcStop').onclick = async () => {
  try { const r = await api.post('/api/handcheck/cancel'); $('galHcStatus').textContent = galHcStatusText(r.status); } catch {}
};
$('galHcRegen').onclick = async () => {
  // チェックした画像があればそれ、無ければ表示中で崩れのしきい値を超えたもの
  let items = galCheckedItems();
  const picked = items.length > 0;
  if (!picked) items = galScoredEntries().entries.filter(galHcBad).map(e => ({ src: e.src || 'output', path: e.path }));
  if (!items.length) { alert('作り直す画像がありません (表示中に崩れの画像が無く、チェックした画像もありません)'); return; }
  const how = $('galHcRegenMode').value === 'reseed' ? '別の seed' : '同じ seed';
  if (!confirm(`${picked ? 'チェックした' : '表示中で崩れの'}画像 ${items.length} 枚を、手の修正をかけて${how}で作り直しますか？\n(フリー生成のキューに積みます。出力は output/_free/)`)) return;
  $('galHcRegen').disabled = true;
  try { await galHcRegen(items); } finally { $('galHcRegen').disabled = false; }
};
