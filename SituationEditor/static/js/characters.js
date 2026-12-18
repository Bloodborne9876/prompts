'use strict';
// ============================================================
// キャラタブ
// ============================================================
// base 中の「xxx \(...series\)」トークンを danbooru タグ形式 (xxx_(...series)) に正規化して返す。
// series はキャラ側で "blue_archive" のようにアンダースコア区切りだが、base 側の括弧内表記は
// "blue archive" のようにスペース区切りだったり、"honkai: star rail" のように接頭辞付きだったり
// するため、括弧の中身が series 名（スペース区切り）で終わっていれば一致とみなす。
// 該当なし（オリジナルキャラ / 括弧タグが無い等）は null。
function charMainTag(c) {
  if (!c.series) return null;
  const sv = c.series.replace(/_/g, ' ');
  const parts = (c.base || '').split(',').map(s => s.trim());
  const tok = parts.find(p => {
    const m = p.match(/\\?\(([^()\\]*)\\?\)$/);   // 末尾の括弧1つ分（エスケープ有無どちらも許容）
    return m && (m[1] === sv || m[1].endsWith(' ' + sv) || m[1].endsWith(': ' + sv));
  });
  if (!tok) return null;
  return tok.replace(/\\/g, '').replace(/ /g, '_');
}

const charTagCounts = {};   // main tag -> 投稿数（一度引いたら使い回す。辞書はサーバー起動中は不変）
async function fetchCharTagCounts() {
  const names = [...new Set(characters.map(charMainTag).filter(t => t && !(t in charTagCounts)))];
  if (!names.length) return false;
  try {
    Object.assign(charTagCounts, await api.post('/api/tags/exact', { names }));
    return true;
  } catch { return false; }
}

function renderCharList() {
  const q = $('cFilter').value.toLowerCase();
  const list = $('cList'); list.innerHTML = '';
  characters.forEach(c => {
    const text = `${c.id} ${c.name} ${c.series || ''}`.toLowerCase();
    if (q && !text.includes(q)) return;
    const d = document.createElement('div');
    const tag = charMainTag(c), n = tag ? charTagCounts[tag] : undefined;
    d.innerHTML = `${c.id}（${c.series || '-'}）` + (n ? ` <span style="color:var(--fg-dim);font-size:11px">${tcCount(n)}</span>` : '');
    if (c === curChar) d.classList.add('sel');
    d.onclick = () => { saveCharForm(); curChar = c; renderCharList(); renderCharDetail(); };
    list.appendChild(d);
  });
  $('charList').innerHTML = characters.map(c => `<option value="${c.id}">${c.name}（${c.series || ''}）</option>`).join('');
  fetchCharTagCounts().then(got => { if (got) renderCharList(); });   // 未取得分があれば裏で引いて再描画
}
$('cFilter').oninput = renderCharList;

function renderCharDetail() {
  const c = curChar; if (!c) return;
  $('cId').value = c.id; $('cName').value = c.name || ''; $('cSeries').value = c.series || '';
  $('cBase').value = c.base || '';
  $('cDesc').value = c.description || '';
  const box = $('cOutfits'); box.innerHTML = '';
  Object.entries(c.outfits || {}).forEach(([k, v]) => {
    const row = document.createElement('div'); row.className = 'row'; row.style.marginBottom = '6px';
    row.innerHTML = `<div style="flex:0 0 130px;min-width:130px"><input type="text" value="${k}" data-okey></div>
                     <div style="flex:1;min-width:140px"><input type="text" value="${v.replace(/"/g,'&quot;')}" data-oval class="tagcomp"></div>
                     <div style="flex:0 0 36px;min-width:36px"><button class="ghost" data-orecipe title="レシピタブへ設定：現在開いているレシピの「キャラ」をこのキャラに、選択中step（未選択なら末尾step）の「服装」をこのパターンに設定">📥</button></div>
                     <div style="flex:0 0 36px;min-width:36px"><button class="ghost" data-ofree title="フリータブへ反映：品質ヘッダ＋base＋この服装のタグでプロンプトを上書きし、フリータブへ切り替え">➕</button></div>
                     <div style="flex:0 0 40px;min-width:40px"><button class="danger" data-odel>×</button></div>`;
    row.querySelector('[data-odel]').onclick = () => { saveCharForm(); delete c.outfits[row.querySelector('[data-okey]').value]; renderCharDetail(); };
    row.querySelector('[data-orecipe]').onclick = () => {
      const key = row.querySelector('[data-okey]').value.trim();
      if (!key) return;
      if (!curRecipeName || !recipes[curRecipeName]) { alert('レシピが選択されていません。先にレシピタブでレシピを開いてください。'); return; }
      const r = recipes[curRecipeName];
      r.character = c.id;
      let msg = `「${c.name || c.id}」をレシピ「${curRecipeName}」のキャラに設定`;
      if (r.steps.length) {
        const idx = (selStepIdx >= 0 && selStepIdx < r.steps.length) ? selStepIdx : r.steps.length - 1;
        r.steps[idx].outfit = key;
        selStepIdx = idx;
        msg += `、#${String(idx + 1).padStart(2, '0')} の服装を「${key}」に設定`;
      } else {
        msg += '（step が無いため服装は未設定）';
      }
      document.querySelector('.tabs button[data-tab="recipes"]').click();
      $('rChar').value = r.character;
      status(msg + 'しました（保存ボタンで確定）');
    };
    row.querySelector('[data-ofree]').onclick = () => {
      const key = row.querySelector('[data-okey]').value.trim();
      const val = row.querySelector('[data-oval]').value;
      if (!key) return;
      const sep = settings.useBreak ? '\nBREAK\n' : '\n';
      $('frPrompt').value = [settings.qualityHeader, joinTags(c.base, val)].filter(b => b && b.trim()).join(sep);
      document.querySelector('.tabs button[data-tab="free"]').click();
      status(`「${c.name || c.id}」/ ${key} をフリータブのプロンプトに反映しました`);
    };
    box.appendChild(row);
  });
}
function saveCharForm() {
  const c = curChar; if (!c) return;
  const id = $('cId').value.trim();
  if (id && slugOk(id)) c.id = id;
  c.name = $('cName').value.trim(); c.series = $('cSeries').value.trim();
  c.base = $('cBase').value.trim();
  c.description = $('cDesc').value.trim();
  const outfits = {};
  $('cOutfits').querySelectorAll('.row').forEach(row => {
    const k = row.querySelector('[data-okey]').value.trim();
    if (k) outfits[k] = row.querySelector('[data-oval]').value.trim();
  });
  c.outfits = outfits;
  // 服装の自然文メモ (LLM作成時に付く) は、残っている服装キーの分だけ保持する
  if (c.outfitNotes) {
    c.outfitNotes = Object.fromEntries(Object.entries(c.outfitNotes).filter(([k]) => k in outfits));
  }
}
['cId','cName','cSeries','cBase','cDesc'].forEach(id => $(id).addEventListener('change', () => { saveCharForm(); renderCharList(); }));
$('cOutfits').addEventListener('change', saveCharForm);

wireCrud({
  newBtn: 'cNew', dupBtn: 'cDup', delBtn: 'cDel',
  arr: () => characters, setArr: a => characters = a,
  cur: () => curChar, setCur: v => curChar = v,
  saveForm: saveCharForm, renderList: renderCharList, renderDetail: renderCharDetail,
  makeNew: () => ({ id: 'new_' + Date.now() % 100000, name: '', series: '', base: '1girl, solo, ', outfits: { ...settings.outfitTemplates } }),
  dupTransform: obj => { obj.id += '_copy'; },
  delMsg: item => `「${item.id}」を削除しますか？`,
});
$('cSave').onclick = async () => {
  saveCharForm();
  await api.put('/api/data/characters', { characters });
  status('characters.json を保存しました'); renderCharList();
};
$('cReload').onclick = async () => {
  if (!confirm('characters.json をディスクから再読込します。保存していない変更は失われますがよろしいですか？')) return;
  try {
    const curId = curChar?.id;
    characters = (await api.get('/api/data/characters')).characters;
    curChar = characters.find(c => c.id === curId) || null;
    renderCharList(); renderCharDetail();
    status(`characters.json を再読込しました（${characters.length}件）`);
  } catch (e) { status('再読込エラー: ' + e.message); }
};
$('cOutfitAdd').onclick = () => {
  if (!curChar) return; saveCharForm();
  let k = 'outfit2', n = 2;
  while (curChar.outfits[k]) { n++; k = 'outfit' + n; }
  curChar.outfits[k] = ''; renderCharDetail();
};
