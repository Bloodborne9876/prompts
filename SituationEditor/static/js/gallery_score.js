'use strict';
// ============================================================
// ギャラリー 📊 スコア・似た画像 (app/analysis/score.py の ImageScorer。/api/scores/*)
// ============================================================
const GAL_SCORE_KEY = 'situGalScore';
let galGroupState = { sig: '', map: null, pending: '' };  // map: "src:path" -> {gid, rep, size, members[]}
let galExpandGroup = null;   // ×N で開いているグループ (代表のキー)
let galScorePoll = null;

function galKeyOf(e) { return (e.src || 'output') + ':' + e.path; }

// まとめの取り直しが要るかの目印。スコアが付いた (計算が終わった) ときも取り直す
function galGroupSig(entries) {
  return galSimThreshold() + '|' + entries.map(e => galKeyOf(e) + (e.aes != null ? '*' : '')).join('\n');
}

function galSimThreshold() {
  const v = parseFloat($('galSimTh').value);
  return isNaN(v) ? (settings?.scoring?.similarThreshold ?? 0.96) : v;
}

// フィルタ済みの一覧に 見栄え下限・並び替え・似た画像まとめ を掛ける
function galScorePanelOpen() { return $('galScorePanel').style.display !== 'none'; }

// filteredGalleryEntries() に 見栄え下限・並び替え を掛けたもの (まとめる前)
function galScoredEntriesBase() {
  let entries = galHcFilterEntries(galTcFilterEntries(filteredGalleryEntries()));
  if (!galScorePanelOpen()) return entries;
  const minAes = parseFloat($('galMinAes').value);
  if (!isNaN(minAes)) entries = entries.filter(e => e.aes != null && e.aes >= minAes);
  const sort = $('galSort').value;
  const by = k => (a, b) => (b[k] ?? -1e9) - (a[k] ?? -1e9) || b.mtime - a.mtime;
  if (sort === 'aes') entries = [...entries].sort(by('aes'));
  else if (sort === 'fid') entries = [...entries].sort(by('fid'));
  return entries;
}

function galScoredEntries() {
  let entries = galScoredEntriesBase();
  if (!galScorePanelOpen()) { galExpandGroup = null; return { entries, groupInfo: null }; }

  let groupInfo = null;
  if ($('galGroup').checked) {
    const sig = galGroupSig(entries);
    if (galGroupState.sig === sig) groupInfo = galGroupState.map;
    else requestGalGroups(entries, sig);
  }
  const banner = $('galGroupBanner');
  if (groupInfo && galExpandGroup) {
    const g = [...groupInfo.values()].find(x => x.gid === galExpandGroup);
    if (g) {
      const order = new Map(g.members.map((k, i) => [k, i]));
      entries = entries.filter(e => order.has(galKeyOf(e))).sort((a, b) => order.get(galKeyOf(a)) - order.get(galKeyOf(b)));
      banner.style.display = 'flex';
      banner.innerHTML = `<span class="hint">似た画像 ${g.size} 枚を表示中 (先頭が代表)</span><button class="ghost" id="galGroupBack">✕ まとめ表示に戻る</button>`;
      $('galGroupBack').onclick = () => { galExpandGroup = null; renderGallery(); };
      return { entries, groupInfo };
    }
    galExpandGroup = null;
  }
  banner.style.display = 'none';
  if (groupInfo) entries = entries.filter(e => groupInfo.get(galKeyOf(e))?.rep !== false);
  return { entries, groupInfo };
}

function galCountText(entries, groupInfo) {
  if (!groupInfo || galExpandGroup) return `${entries.length} 枚`;
  let total = 0, unscored = 0;
  for (const e of entries) {
    const g = groupInfo.get(galKeyOf(e));
    total += g?.size || 1;
    if (g?.unscored) unscored++;
  }
  const dup = total - entries.length;
  let t = `${entries.length} グループ / ${total} 枚 (似た画像 ${dup} 枚をまとめ)`;
  if (unscored) t += ` ・未計算 ${unscored} 枚`;
  // 似た画像が半分を超えるなら seed や構図の振れ幅が足りていないことが多い (Issue #5)
  if (total >= 10 && dup / total > 0.5) t += ' ⚠ 似た画像が多い (seed 固定や構図の指定が強すぎないか)';
  return t;
}

let galGroupTimer = null;
function requestGalGroups(entries, sig) {
  if (galGroupState.pending === sig) return;
  galGroupState.pending = sig;
  clearTimeout(galGroupTimer);
  galGroupTimer = setTimeout(async () => {
    try {
      const res = await api.post('/api/scores/groups', {
        items: entries.map(e => ({ src: e.src || 'output', path: e.path })),
        threshold: galSimThreshold(),
      });
      if (galGroupState.pending !== sig) return;   // その間に条件が変わった
      const map = new Map();
      for (const g of res.groups) {
        g.members.forEach((k, i) => map.set(k, { gid: g.rep, rep: i === 0, size: g.members.length, members: g.members, unscored: !!g.unscored }));
      }
      galGroupState = { sig, map, pending: '' };
      renderGallery();
    } catch (e) {
      galGroupState.pending = '';
      $('galScoreStatus').textContent = 'まとめ失敗: ' + e.message;
    }
  }, 150);
}

function galScoreStatusText(st) {
  if (st.error) return '⚠ ' + st.error;
  if (st.running) return `計算中 ${st.done}/${st.total}${st.current ? ' — ' + st.current : ''}`;
  return `計算済み ${st.cached} 枚${st.modelLoaded ? ` (モデル読み込み中: ${st.device})` : ''}`;
}

async function pollGalScore() {
  clearTimeout(galScorePoll);
  try {
    const st = await api.get('/api/scores/status');
    $('galScoreStatus').textContent = galScoreStatusText(st);
    if (st.running) { galScorePoll = setTimeout(pollGalScore, 1500); return; }
    if (galScorePoll !== null) { galScorePoll = null; await loadGallery(); }  // 終わったらスコアを読み直す
  } catch (e) { $('galScoreStatus').textContent = e.message; }
}

function saveGalScorePrefs() {
  try {
    localStorage.setItem(GAL_SCORE_KEY, JSON.stringify({
      open: $('galScorePanel').style.display !== 'none', sort: $('galSort').value,
      minAes: $('galMinAes').value, group: $('galGroup').checked, th: $('galSimTh').value,
    }));
  } catch {}
}
(function loadGalScorePrefs() {
  try {
    const p = JSON.parse(localStorage.getItem(GAL_SCORE_KEY) || '{}');
    if (p.open) $('galScorePanel').style.display = '';
    if (p.sort) $('galSort').value = p.sort;
    if (p.minAes != null) $('galMinAes').value = p.minAes;
    $('galGroup').checked = !!p.group;
    if (p.th) $('galSimTh').value = p.th;
  } catch {}
})();

$('galScoreToggle').onclick = () => {
  const panel = $('galScorePanel');
  panel.style.display = panel.style.display === 'none' ? '' : 'none';
  if (panel.style.display === '' && !$('galSimTh').value) $('galSimTh').value = galSimThreshold();
  saveGalScorePrefs();
  if (panel.style.display === '') pollGalScore();
  renderGallery();
};
for (const id of ['galSort', 'galMinAes', 'galGroup', 'galSimTh']) {
  $(id).addEventListener('change', () => { galExpandGroup = null; saveGalScorePrefs(); renderGallery(); });
}
$('galScoreRun').onclick = async () => {
  const items = filteredGalleryEntries().map(e => ({ src: e.src || 'output', path: e.path }));
  if (!items.length) { alert('表示中の画像がありません'); return; }
  try {
    const res = await api.post('/api/scores/analyze', { items });
    $('galScoreStatus').textContent = res.queued ? `${res.queued} 枚を計算に回しました` : 'すべて計算済みです';
    if (res.queued || res.status.running) { galScorePoll = setTimeout(pollGalScore, 800); }
  } catch (e) { $('galScoreStatus').textContent = '⚠ ' + e.message; }
};
$('galScoreStop').onclick = async () => {
  try { const r = await api.post('/api/scores/cancel'); $('galScoreStatus').textContent = galScoreStatusText(r.status); } catch {}
};
// 表示中のグループで代表 (見栄えスコア最大) 以外を消す。まとめていない画像・未計算の画像は消さない
$('galDeleteDupes').onclick = async () => {
  if (!$('galGroup').checked || !galGroupState.map) { alert('「似た画像をまとめる」を入れて、まとめが表示されてから押してください'); return; }
  // 条件を変えた直後 (まとめの取り直し中) は、古いまとめで消さないよう止める
  const shownEntries = galScoredEntriesBase();
  if (galGroupState.sig !== galGroupSig(shownEntries)) { alert('まとめを取り直しています。表示が変わってからもう一度押してください'); return; }
  const shown = new Set(shownEntries.map(galKeyOf));
  const items = [];
  for (const [k, g] of galGroupState.map) {
    if (g.rep || !shown.has(k)) continue;
    const i = k.indexOf(':');
    items.push({ src: k.slice(0, i), path: k.slice(i + 1) });
  }
  if (!items.length) { alert('まとめられた似た画像はありません'); return; }
  if (!confirm(`似た画像のうち代表以外の ${items.length} 枚を削除しますか？\n（元に戻せません）`)) return;
  const res = await deleteOutputFiles(items, true);
  if (res) { galExpandGroup = null; await loadGallery(); }
};
