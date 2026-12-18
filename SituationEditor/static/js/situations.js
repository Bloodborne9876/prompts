'use strict';
// ============================================================
// シチュエーションタブ
// ============================================================
function renderSituList() {
  const q = $('sFilter').value.toLowerCase();
  const tagSel = $('sTagFilter');
  const prevTag = tagSel.value;
  const allTags = [...new Set(situations.flatMap(s => s.tags || []))].sort();
  tagSel.innerHTML = '<option value="">すべてのタグ</option>' + allTags.map(t => `<option value="${t}">${t}</option>`).join('');
  tagSel.value = allTags.includes(prevTag) ? prevTag : '';
  const tag = tagSel.value;

  const list = $('sList'); list.innerHTML = '';
  categories().forEach(ph => {
    const items = situations.filter(s => categoryOf(s) === ph)
      .filter(s => !tag || (s.tags || []).includes(tag))
      .filter(s => !q || `${s.name} ${s.id} ${(s.tags || []).join(' ')}`.toLowerCase().includes(q));
    if (!items.length) return;
    const h = document.createElement('div');
    h.textContent = `― ${ph} ―`;
    h.style.cssText = 'color:var(--fg-dim);font-size:11px;cursor:default;background:var(--bg3);text-align:center';
    list.appendChild(h);
    items.forEach(s => {
      const d = document.createElement('div');
      d.textContent = `${s.name}（${s.variations.length}）`;
      d.title = s.id + (s.notes ? `\n${s.notes}` : '');
      if (s === curSitu) d.classList.add('sel');
      d.onclick = () => { saveSituForm(); curSitu = s; renderSituList(); renderSituDetail(); };
      list.appendChild(d);
    });
  });
  // 服装/サイズ/カテゴリ select の選択肢
  $('sOutfit').innerHTML = allOutfitKeys().map(k => `<option>${k}</option>`).join('');
  $('sFace').innerHTML = faceOptions(null, false);
  $('sSize').innerHTML = Object.keys(settings.sizes).map(k => `<option>${k}</option>`).join('');
  $('sCategory').innerHTML = categories().map(p => `<option>${p}</option>`).join('');
  // 上記 innerHTML 再構築で選択状態が失われるため、curSitu の値で復元する
  if (curSitu) {
    $('sOutfit').value = curSitu.defaultOutfit || 'normal';
    $('sFace').value = curSitu.defaultFace || 'none';
    $('sSize').value = curSitu.defaultSize || 'portrait_v';
    $('sCategory').value = categoryOf(curSitu);
  }
}
$('sFilter').oninput = renderSituList;
$('sTagFilter').onchange = renderSituList;

// ----- タグ共通プロンプト編集パネル -----
function renderTagPromptPanel() {
  const allTags = [...new Set(situations.flatMap(s => s.tags || []))].sort();
  const box = $('sTagPromptList'); box.innerHTML = '';
  if (!allTags.length) { box.textContent = '（タグが登録されたシチュエーションがありません）'; return; }
  allTags.forEach(t => {
    const n = situations.filter(s => (s.tags || []).includes(t)).length;
    const row = document.createElement('div');
    row.className = 'row';
    row.style.cssText = 'align-items:flex-end;margin-bottom:4px';
    row.innerHTML = `
      <div style="flex:0 0 160px"><label>${t}（${n}件）</label></div>
      <div><label>共通プロンプト（positive）</label><input type="text" class="tagcomp" data-tag="${t}" data-kind="pos" value="${(tagPrompts[t] || '').replace(/"/g, '&quot;')}"></div>
      <div><label>共通ネガティブ</label><input type="text" class="tagcomp" data-tag="${t}" data-kind="neg" value="${(tagNegatives[t] || '').replace(/"/g, '&quot;')}"></div>
    `;
    box.appendChild(row);
  });
  box.querySelectorAll('input[data-tag]').forEach(inp => {
    inp.addEventListener('change', () => {
      const t = inp.dataset.tag, v = inp.value.trim();
      if (inp.dataset.kind === 'pos') { if (v) tagPrompts[t] = v; else delete tagPrompts[t]; }
      else { if (v) tagNegatives[t] = v; else delete tagNegatives[t]; }
    });
  });
}
$('sTagPromptToggle').onclick = () => {
  const panel = $('sTagPromptPanel');
  const show = panel.style.display === 'none';
  panel.style.display = show ? '' : 'none';
  if (show) renderTagPromptPanel();
};
$('sTagPromptSave').onclick = async () => {
  saveSituForm();
  if (await persistSituations()) status('タグ共通プロンプトを保存しました');
};

function renderSituDetail() {
  const s = curSitu; if (!s) return;
  $('sId').value = s.id; $('sName').value = s.name;
  $('sCategory').value = categoryOf(s);
  $('sTags').value = (s.tags || []).join(', ');
  $('sBase').value = s.base || '';
  $('sVars').value = s.variations.join('\n');
  $('sVarCount').textContent = s.variations.length + ' 件';
  $('sNotes').value = s.notes || '';
  $('sNegExtra').value = s.negativeExtra || '';
  $('sOutfit').value = s.defaultOutfit || 'normal';
  $('sFace').value = s.defaultFace || 'none';
  $('sSize').value = s.defaultSize || 'portrait_v';
}
function saveSituForm() {   // フォーム → オブジェクト反映
  const s = curSitu; if (!s) return;
  const id = $('sId').value.trim();
  if (id && slugOk(id)) s.id = id;
  s.name = $('sName').value.trim() || s.name;
  s.category = $('sCategory').value; delete s.phase;
  s.tags = $('sTags').value.split(',').map(t => t.trim()).filter(Boolean);
  s.base = $('sBase').value.trim();
  s.variations = $('sVars').value.split('\n').map(v => v.trim()).filter(Boolean);
  s.notes = $('sNotes').value.trim();
  s.negativeExtra = $('sNegExtra').value.trim();
  s.defaultOutfit = $('sOutfit').value; s.defaultFace = $('sFace').value; s.defaultSize = $('sSize').value;
}
['sId','sName','sCategory','sTags','sBase','sVars','sNotes','sNegExtra','sOutfit','sFace','sSize'].forEach(id => $(id).addEventListener('change', () => { saveSituForm(); renderSituList(); }));

wireCrud({
  newBtn: 'sNew', dupBtn: 'sDup', delBtn: 'sDel',
  arr: () => situations, setArr: a => situations = a,
  cur: () => curSitu, setCur: v => curSitu = v,
  saveForm: saveSituForm, renderList: renderSituList, renderDetail: renderSituDetail,
  makeNew: () => ({ id: 'new_' + Date.now() % 100000, name: '新規シチュエーション', category: defaultCategory(), tags: [], base: '', variations: [], notes: '', negativeExtra: '', defaultOutfit: 'normal', defaultFace: 'none', defaultSize: 'portrait_v' }),
  dupTransform: obj => { obj.id += '_copy'; obj.name += ' (複製)'; },
  delMsg: item => `「${item.name}」を削除しますか？`,
});
async function persistSituations() {
  const dup = dupId(situations);
  if (dup) { alert(`id が重複しています: ${dup}`); return false; }
  await api.put('/api/data/situations', { situations, tagPrompts, tagNegatives });
  return true;
}
$('sSave').onclick = async () => {
  saveSituForm();
  if (await persistSituations()) { status('situations.json を保存しました'); renderSituList(); }
};
