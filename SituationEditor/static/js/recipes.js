'use strict';
// ============================================================
// レシピタブ
// ============================================================
function initRecipeTab() {
  $('rNeg').innerHTML = Object.keys(settings.negativePresets).map(k => `<option>${k}</option>`).join('');
  refreshRecipeSelect();
  refreshStepTagFilter();
  const names = Object.keys(recipes);
  if (names.length) selectRecipe(names[0]); else newRecipe();
}
function refreshRecipeSelect() {
  $('recipeSelect').innerHTML = Object.keys(recipes).map(n => `<option ${n === curRecipeName ? 'selected' : ''}>${n}</option>`).join('');
}
// レシピタブを開くたび呼ばれる。ネガティブプリセット一覧やシチュエーション/キャラ/表情の
// 選択肢を最新のメモリ上データで作り直す（＝タブを開き直すだけで反映、F5不要にする）
function refreshRecipeTab() {
  if (!curRecipeName || !recipes[curRecipeName]) return;
  const negVal = $('rNeg').value;
  $('rNeg').innerHTML = Object.keys(settings.negativePresets).map(k => `<option>${k}</option>`).join('');
  if (Object.keys(settings.negativePresets).includes(negVal)) $('rNeg').value = negVal;
  refreshStepTagFilter();
  renderSteps();
}
// タグから一括生成: 選択タグを持つシチュエーションをカテゴリ順 (settings.situationCategories 順) で並べ、
// 既存の step を全て置き換える。シチュエーションタブの sTagFilter と同じタグ集合を使う。
function refreshStepTagFilter() {
  const sel = $('stepTagFilter');
  const prev = sel.value;
  const allTags = [...new Set(situations.flatMap(s => s.tags || []))].sort();
  sel.innerHTML = '<option value="">タグから一括生成…</option>' + allTags.map(t => `<option value="${t}">${t}</option>`).join('');
  sel.value = allTags.includes(prev) ? prev : '';
  updateStepTagHint();
}
function updateStepTagHint() {
  const tag = $('stepTagFilter').value;
  if (!tag) { $('stepTagHint').textContent = ''; return; }
  const n = situations.filter(s => (s.tags || []).includes(tag)).length;
  $('stepTagHint').textContent = n ? `${n}件ヒット（カテゴリ順で反映）` : '該当するシチュエーションがありません';
}
$('stepTagFilter').onchange = updateStepTagHint;
$('stepTagApply').onclick = () => {
  const r = recipes[curRecipeName]; if (!r) return;
  const tag = $('stepTagFilter').value;
  if (!tag) { alert('タグを選択してください'); return; }
  const matched = situations
    .filter(s => (s.tags || []).includes(tag))
    .sort((a, b) => categories().indexOf(categoryOf(a)) - categories().indexOf(categoryOf(b)));
  if (!matched.length) { alert(`タグ「${tag}」を持つシチュエーションが見つかりません`); return; }
  const catSummary = [...new Set(matched.map(categoryOf))].join('→');
  const msg = `既存の step（${r.steps.length}件）を削除し、タグ「${tag}」のシチュエーション ${matched.length}件（${catSummary}）で置き換えます。よろしいですか？`;
  if (!confirm(msg)) return;
  r.steps = matched.map(s => ({
    situation: s.id,
    outfit: s.defaultOutfit || 'normal',
    count: (s.variations && s.variations.length) || 10,
    size: s.defaultSize || 'portrait_v',
    variationMode: 'cycle'
  }));
  expandedSteps.clear(); selStepIdx = -1;
  renderSteps();
  status(`タグ「${tag}」から ${matched.length} step を反映しました`);
};
function selectRecipe(name) {
  curRecipeName = name; selStepIdx = -1;
  const r = recipes[name];
  $('rTitle').value = r.title || name;
  $('rChar').value = r.character || '';
  $('rNeg').value = r.negative || settings.defaultNegative;
  $('rSeedMode').value = r.seedMode || ((r.seed ?? -1) >= 0 ? 'increment' : 'random');  // 旧形式互換
  $('rSeed').value = (r.seed ?? -1);
  $('rHires').checked = !!r.hiresFix;
  $('rSpectrum').checked = (r.spectrum ?? true);   // 未指定は有効
  $('rFaceFix').checked = !!r.faceFix;
  $('rHandFix').checked = !!r.handFix;
  fillModelSelect($('rModel'), r.model);
  syncSeedUi();
  renderSteps();
}
$('recipeSelect').onchange = e => { saveRecipeForm(); selectRecipe(e.target.value); };

function newRecipe() {
  const name = 'recipe_' + new Date().toISOString().slice(0, 10).replace(/-/g, '');
  let n = name, i = 2; while (recipes[n]) { n = name + '_' + i++; }
  recipes[n] = { title: n, character: '', negative: settings.defaultNegative, seedMode: 'random', seed: -1, hiresFix: false, spectrum: true, steps: [] };
  curRecipeName = n; refreshRecipeSelect(); selectRecipe(n);
}
$('recipeNew').onclick = () => { saveRecipeForm(); newRecipe(); };
$('recipeDup').onclick = () => {
  if (!curRecipeName) return; saveRecipeForm();
  let n = curRecipeName + '_copy', i = 2; while (recipes[n]) { n = curRecipeName + '_copy' + i++; }
  recipes[n] = JSON.parse(JSON.stringify(recipes[curRecipeName])); recipes[n].title = n;
  curRecipeName = n; refreshRecipeSelect(); selectRecipe(n);
};
$('recipeDel').onclick = async () => {
  if (!curRecipeName || !confirm(`レシピ「${curRecipeName}」を削除しますか？`)) return;
  await api.del(`/api/recipes/${encodeURIComponent(curRecipeName)}`);
  delete recipes[curRecipeName]; curRecipeName = null;
  initRecipeTab();
};
async function persistRecipe() {
  const r = recipes[curRecipeName];
  const newName = r.title.trim();
  if (!newName) { alert('タイトルを入力してください'); return false; }
  if (newName !== curRecipeName) {
    await api.del(`/api/recipes/${encodeURIComponent(curRecipeName)}`);
    delete recipes[curRecipeName];
    recipes[newName] = r; curRecipeName = newName;
  }
  await api.put(`/api/recipes/${encodeURIComponent(newName)}`, r);
  refreshRecipeSelect();
  return true;
}
$('recipeSave').onclick = async () => {
  saveRecipeForm();
  const r = recipes[curRecipeName];
  if (!characters.some(c => c.id === r.character)) { if (!confirm(`キャラ id「${r.character}」が characters.json にありません。このまま保存しますか？`)) return; }
  if (await persistRecipe()) status(`recipes/${curRecipeName}.json を保存しました`);
};
// キャラタブでの編集や外部エディタでの characters.json 変更をレシピタブに反映（画面全体のF5不要）
$('recipeCharReload').onclick = async () => {
  try {
    characters = (await api.get('/api/data/characters')).characters;
    if (curChar) curChar = characters.find(c => c.id === curChar.id) || null;
    renderCharList();     // charList datalist / キャラタブの一覧も最新化
    refreshRecipeTab();   // 服装選択肢・プロンプトプレビューを再描画
    status(`characters.json を再読込しました（${characters.length}件）`);
  } catch (e) { status('再読込エラー: ' + e.message); }
};

function syncSeedUi() {
  $('rSeed').disabled = $('rSeedMode').value === 'random';
  $('rSeedDice').disabled = $('rSeedMode').value === 'random';
  const hr = settings.generation;
  $('rHiresHint').textContent = $('rHires').checked ? `x${hr.hr_scale} ${hr.hr_upscaler} / step ${hr.hr_second_pass_steps ?? 0} / CFG ${hr.hr_cfg ?? hr.cfg_scale} / Shift ${hr.hr_shift ?? hr.shift}` : '使用する';
}
function saveRecipeForm() {
  const r = recipes[curRecipeName]; if (!r) return;
  r.title = $('rTitle').value.trim();
  r.character = $('rChar').value.trim();
  r.negative = $('rNeg').value;
  r.seedMode = $('rSeedMode').value;
  const seed = parseInt($('rSeed').value, 10);
  r.seed = Number.isFinite(seed) ? seed : -1;
  r.hiresFix = $('rHires').checked;
  r.spectrum = $('rSpectrum').checked;
  r.faceFix = $('rFaceFix').checked;
  r.handFix = $('rHandFix').checked;
  if (modelList && modelList.supported) {   // 一覧が取れていないときは触らない (保存済みの値を消さない)
    if ($('rModel').value) r.model = $('rModel').value; else delete r.model;
  }
  syncSeedUi();
}
['rTitle','rChar','rNeg','rSeedMode','rSeed','rHires','rSpectrum','rFaceFix','rHandFix','rModel'].forEach(id => $(id).addEventListener('change', () => { saveRecipeForm(); renderSteps(); }));
$('rSeedDice').onclick = () => { $('rSeed').value = Math.floor(Math.random() * 2 ** 32); saveRecipeForm(); renderSteps(); };

// variationFaces は variations の index をキーにした行別上書きなので、
// 並べ替え/挿入時は variations 配列と同じ操作を faces 側にも適用してキーがズレないようにする。
// variation 行の並び替え/挿入/削除時に、行ごとの上書き(variationFaces/variationClothes)を新しい行番号へ付け替える
// arr: variations と同じ長さ・並びの「元のindex（またはnull=新規行）」の配列
function remapVariationOverridesAfter(st, arr) {
  const remapOne = key => {
    if (!st[key] || !Object.keys(st[key]).length) return;
    const next = {};
    arr.forEach((origIdx, newIdx) => {
      if (origIdx != null && st[key][origIdx] !== undefined) next[newIdx] = st[key][origIdx];
    });
    if (Object.keys(next).length) st[key] = next; else delete st[key];
  };
  remapOne('variationFaces');
  remapOne('variationClothes');
}
function moveSituVariation(situ, st, fromIdx, toIdx) {
  if (fromIdx === toIdx || fromIdx < 0 || toIdx < 0 || fromIdx >= situ.variations.length || toIdx >= situ.variations.length) return;
  const idxMap = situ.variations.map((_, i) => i);
  const [movedIdx] = idxMap.splice(fromIdx, 1);
  idxMap.splice(toIdx, 0, movedIdx);
  const [movedVal] = situ.variations.splice(fromIdx, 1);
  situ.variations.splice(toIdx, 0, movedVal);
  remapVariationOverridesAfter(st, idxMap);
}
function insertSituVariationAt(situ, st, insertIdx) {
  const idxMap = situ.variations.map((_, i) => i);
  idxMap.splice(insertIdx, 0, null);
  situ.variations.splice(insertIdx, 0, '');
  remapVariationOverridesAfter(st, idxMap);
}
function renderSteps() {
  const r = recipes[curRecipeName]; if (!r) return;
  const tbody = $('stepTable').querySelector('tbody'); tbody.innerHTML = '';
  const char = characters.find(c => c.id === r.character);
  const outfitKeys = char ? Object.keys(char.outfits) : Object.keys(settings.outfitTemplates);
  const sizeKeys = Object.keys(settings.sizes);

  // キャラ変更等でstep.outfitが選択中キャラの服装に存在しなくなった場合、
  // 選択可能な先頭（normalがあればそれを優先）に自動補正する（テスト生成時のエラー防止）
  if (outfitKeys.length) {
    const fallback = outfitKeys.includes('normal') ? 'normal' : outfitKeys[0];
    r.steps.forEach(st => { if (!outfitKeys.includes(st.outfit)) st.outfit = fallback; });
  }

  r.steps.forEach((st, i) => {
    const situ = situations.find(s => s.id === st.situation);
    const tr = document.createElement('tr');
    tr.className = 'step-row'; tr.draggable = false; tr.dataset.idx = i;
    const situOpts = categories().map(ph => {
      const items = situations.filter(s => categoryOf(s) === ph);
      if (!items.length) return '';
      return `<optgroup label="${ph}">` + items.map(s => `<option value="${s.id}" ${s.id === st.situation ? 'selected' : ''}>${s.name}（${s.variations.length}）</option>`).join('') + '</optgroup>';
    }).join('');
    tr.innerHTML = `
      <td><span class="drag-handle" draggable="true">⠿</span></td>
      <td>${String(i + 1).padStart(2, '0')}</td>
      <td><select data-f="situation" style="max-width:320px">${situ ? '' : `<option value="${st.situation}" selected>⚠ ${st.situation}</option>`}${situOpts}</select></td>
      <td><select data-f="outfit">${outfitKeys.map(k => `<option ${k === st.outfit ? 'selected' : ''}>${k}</option>`).join('')}</select></td>
      <td><select data-f="clothesState" title="服装の服装状態状態（この step 全体の既定値。服装ブロックの直後にタグを追加。選択肢の中身は設定タブの clothesStateTags で追加・編集できる。🔬で行ごとに個別上書きも可能）">
          <option value="" ${!st.clothesState ? 'selected' : ''}>⬜ 通常</option>
          ${clothesStateOptionsHtml(st.clothesState)}
        </select>${st.variationClothes && Object.keys(st.variationClothes).length ? `<span class="badge" title="🔬で行ごとの服装状態上書きが${Object.keys(st.variationClothes).length}件設定されています">✂×${Object.keys(st.variationClothes).length}</span>` : ''}</td>
      <td><select data-f="face" title="既定 = シチュエーションの既定の表情">${faceOptions(st.face, true)}</select>${st.variationFaces && Object.keys(st.variationFaces).length ? `<span class="badge" title="🔬で行ごとの表情上書きが${Object.keys(st.variationFaces).length}件設定されています">🎭×${Object.keys(st.variationFaces).length}</span>` : ''}</td>
      <td><input type="number" data-f="count" value="${st.count}" min="1" style="width:64px"></td>
      <td><select data-f="size">${sizeKeys.map(k => `<option ${k === st.size ? 'selected' : ''}>${k}</option>`).join('')}</select></td>
      <td><select data-f="variationMode"><option ${st.variationMode !== 'random' ? 'selected' : ''}>cycle</option><option ${st.variationMode === 'random' ? 'selected' : ''}>random</option></select></td>
      <td style="white-space:nowrap">
        <select data-f="seedMode" title="一括 = 上の設定に従う">
          <option value="inherit" ${(!st.seedMode || st.seedMode === 'inherit') ? 'selected' : ''}>一括</option>
          <option value="fixed" ${st.seedMode === 'fixed' ? 'selected' : ''}>固定</option>
          <option value="increment" ${st.seedMode === 'increment' ? 'selected' : ''}>INC</option>
          <option value="random" ${st.seedMode === 'random' ? 'selected' : ''}>乱</option>
        </select><input type="number" data-f="seed" value="${Number.isFinite(st.seed) ? st.seed : ''}" placeholder="seed" style="width:92px;margin-left:4px;display:${(st.seedMode === 'fixed' || st.seedMode === 'increment') ? 'inline-block' : 'none'}"><button type="button" class="ghost" data-sdice title="ランダムなシード値を1つ設定" style="padding:2px 6px;margin-left:2px;display:${(st.seedMode === 'fixed' || st.seedMode === 'increment') ? 'inline-block' : 'none'}">🎲</button>
      </td>
      <td style="white-space:nowrap"><button class="ghost" data-stest title="この行だけ1枚テスト生成（未保存・下に表示）">🧪</button> <button class="ghost" data-svar title="variation を1行ずつ指定して生成／やり直し">🔬</button></td>
      <td><button class="danger" data-sdel>×</button></td>`;
    tr.querySelectorAll('[data-f]').forEach(el => el.onchange = () => {
      if (el.dataset.f === 'count') st.count = Math.max(1, parseInt(el.value) || 1);
      else if (el.dataset.f === 'seed') { const n = parseInt(el.value, 10); if (Number.isFinite(n)) st.seed = n; else delete st.seed; }
      else if (el.dataset.f === 'clothesState') { if (el.value) st.clothesState = el.value; else delete st.clothesState; }
      else {
        st[el.dataset.f] = el.value;
        if (el.dataset.f === 'situation') {
          const newSitu = situations.find(s => s.id === el.value);
          if (newSitu && newSitu.variations.length) st.count = newSitu.variations.length;
        }
      }
      renderSteps();
    });
    tr.querySelector('[data-sdice]').onclick = e => { e.stopPropagation(); st.seed = Math.floor(Math.random() * 2 ** 32); selStepIdx = i; renderSteps(); };
    tr.querySelector('[data-stest]').onclick = e => { e.stopPropagation(); selStepIdx = i; testStep(i); };
    tr.querySelector('[data-svar]').onclick = e => {
      e.stopPropagation();
      if (expandedSteps.has(i)) expandedSteps.delete(i); else expandedSteps.add(i);
      selStepIdx = i; renderSteps();
    };
    tr.querySelector('[data-sdel]').onclick = () => { r.steps.splice(i, 1); expandedSteps.delete(i); selStepIdx = -1; renderSteps(); };
    tr.onclick = e => { if (e.target.closest('select,input,button')) { selStepIdx = i; updatePreview(); return; } selStepIdx = i; renderSteps(); };
    if (i === selStepIdx) tr.style.background = 'var(--accent2)';
    // ドラッグ並び替え
    const handle = tr.querySelector('.drag-handle');
    handle.ondragstart = e => { e.dataTransfer.setData('text/plain', i); tr.classList.add('dragging'); };
    handle.ondragend = () => tr.classList.remove('dragging');
    tr.ondragover = e => e.preventDefault();
    tr.ondrop = e => {
      e.preventDefault();
      const from = parseInt(e.dataTransfer.getData('text/plain'));
      if (isNaN(from) || from === i) return;
      const [moved] = r.steps.splice(from, 1);
      r.steps.splice(i, 0, moved);
      selStepIdx = i; renderSteps();
    };
    tbody.appendChild(tr);

    // 🔬 行指定パネル（展開時）: variation を1行ずつ生成、その場でテキスト編集も可能
    if (expandedSteps.has(i) && situ) {
      const exTr = document.createElement('tr');
      const td = document.createElement('td');
      td.colSpan = 12;
      td.style.cssText = 'background:var(--bg);padding:8px 12px';
      let html = `<div class="hint" style="margin-bottom:6px">「${situ.name}」の variation を1行ずつ生成／その場で編集（🧪=_test に確認用／▶=本番フォルダに反映。生成前に situations.json へ自動保存されます）。シードは step のシード設定が使われます。表情・服装状態の上書きはこのレシピの行だけに適用されます（situations.json は変更されません）。</div>`;
      html += ' 行左の⠿をドラッグすると並べ替え、➕で行の直前に空行を挿入できます。';
      html += '<table style="width:100%">';
      const fallbackFaceKey = resolveFaceKey(st, situ, -1); // -1: どのvariationFacesにも一致しない → step.face/situ.defaultFace までのフォールバックだけを見る
      const fallbackFaceName = fallbackFaceKey === 'none' ? 'なし' : (faces.find(f => f.id === fallbackFaceKey)?.name || fallbackFaceKey);
      const fallbackClothesLabel = clothesStateLabel(st.clothesState); // 行で上書きしない場合に使われる、この step の既定
      situ.variations.forEach((v, vi) => {
        const faceSel = (st.variationFaces && st.variationFaces[vi]) || 'inherit';
        const clothesSel = (st.variationClothes && st.variationClothes[vi]) || 'inherit';
        html += `<tr data-vrow data-vi="${vi}" draggable="true">
          <td style="width:20px;text-align:center;color:var(--fg-dim);cursor:grab;user-select:none" title="ドラッグで並べ替え">⠿</td>
          <td style="width:32px;color:var(--fg-dim)">${String(vi + 1).padStart(2, '0')}</td>
          <td><input type="text" data-vtext data-vi="${vi}" value="${(v || '').replace(/"/g, '&quot;')}" class="tagcomp" style="width:100%;font-family:Consolas,monospace;font-size:12px;color:#b9d4a3"></td>
          <td style="width:150px">
            <select data-vface data-vi="${vi}" title="この行だけ表情を上書き（既定 = 右のフォールバック）">
              <option value="inherit" ${faceSel === 'inherit' ? 'selected' : ''}>既定（${fallbackFaceName}）</option>
              <option value="none" ${faceSel === 'none' ? 'selected' : ''}>なし</option>
              ${faces.map(f => `<option value="${f.id}" ${f.id === faceSel ? 'selected' : ''}>${f.name}</option>`).join('')}
            </select>
          </td>
          <td style="width:130px">
            <select data-vclothes data-vi="${vi}" title="この行だけ服装状態を上書き。「継承」を選ぶとこの行は上書きせず、左のstep側セレクトの設定（現在: ${fallbackClothesLabel}）がそのまま使われる。選択肢の中身は設定タブの clothesStateTags で追加・編集できる">
              <option value="inherit" ${clothesSel === 'inherit' ? 'selected' : ''} title="この行は上書きしない。今のstep設定 = ${fallbackClothesLabel}">継承</option>
              <option value="none" ${clothesSel === 'none' ? 'selected' : ''} title="この行だけ強制的にタグ追加なしにする">⬜ 通常</option>
              ${clothesStateOptionsHtml(clothesSel === 'inherit' || clothesSel === 'none' ? null : clothesSel)}
            </select>
          </td>
          <td style="width:80px"><input type="number" data-vcount value="1" min="1" style="width:60px" title="生成枚数"></td>
          <td style="width:230px;white-space:nowrap">
            <button class="ghost" data-vinsert data-vi="${vi}" title="この行の直前に空の variation を挿入">➕</button>
            <button class="ghost" data-vtest data-vi="${vi}" title="_test に確認用生成（保存してから生成）">🧪 テスト</button>
            <button class="primary" data-vfull data-vi="${vi}" title="本番フォルダに生成（既存と同名は連番／保存してから生成）" style="padding:5px 10px">▶ 本番</button>
            <button class="danger" data-vdel data-vi="${vi}" title="この variation 行を削除">×</button>
          </td>
        </tr>`;
      });
      if (!situ.variations.length) html += `<tr><td colspan="7" class="hint">variation がありません（＋で追加）</td></tr>`;
      html += '</table>';
      html += `<div class="toolbar" style="margin-top:6px">
        <button class="ghost" data-vadd>＋ variation 追加（末尾）</button>
        <button class="ghost" data-vsave title="編集内容を situations.json に保存（テスト/本番生成時は自動で保存されます）">💾 保存</button>
      </div>`;
      td.innerHTML = html;
      td.querySelectorAll('[data-vtext]').forEach(el => el.onchange = () => { situ.variations[+el.dataset.vi] = el.value; });
      td.querySelectorAll('[data-vface]').forEach(el => el.onchange = () => {
        const vi = +el.dataset.vi;
        if (el.value === 'inherit') { if (st.variationFaces) delete st.variationFaces[vi]; }
        else { st.variationFaces = st.variationFaces || {}; st.variationFaces[vi] = el.value; }
        renderSteps();
      });
      td.querySelectorAll('[data-vclothes]').forEach(el => el.onchange = () => {
        const vi = +el.dataset.vi;
        if (el.value === 'inherit') { if (st.variationClothes) delete st.variationClothes[vi]; }
        else { st.variationClothes = st.variationClothes || {}; st.variationClothes[vi] = el.value; }
        renderSteps();
      });
      td.querySelectorAll('[data-vdel]').forEach(btn => btn.onclick = ev => {
        ev.stopPropagation();
        const vi = +btn.dataset.vi;
        const idxMap = situ.variations.map((_, idx) => idx).filter(idx => idx !== vi);
        situ.variations.splice(vi, 1);
        remapVariationOverridesAfter(st, idxMap);
        renderSteps();
      });
      td.querySelectorAll('[data-vinsert]').forEach(btn => btn.onclick = ev => {
        ev.stopPropagation();
        insertSituVariationAt(situ, st, +btn.dataset.vi);
        renderSteps();
      });
      td.querySelector('[data-vadd]').onclick = ev => { ev.stopPropagation(); situ.variations.push(''); renderSteps(); };
      // ドラッグ&ドロップで variation 行を並べ替え
      let dragFromVi = null;
      td.querySelectorAll('[data-vrow]').forEach(row => {
        row.addEventListener('dragstart', ev => {
          dragFromVi = +row.dataset.vi;
          ev.dataTransfer.effectAllowed = 'move';
          ev.dataTransfer.setData('text/plain', String(dragFromVi));
          row.style.opacity = '0.5';
        });
        row.addEventListener('dragend', () => { row.style.opacity = ''; });
        row.addEventListener('dragover', ev => { ev.preventDefault(); ev.dataTransfer.dropEffect = 'move'; row.style.background = 'rgba(128,160,255,0.15)'; });
        row.addEventListener('dragleave', () => { row.style.background = ''; });
        row.addEventListener('drop', ev => {
          ev.preventDefault();
          row.style.background = '';
          const toVi = +row.dataset.vi;
          const fromVi = dragFromVi != null ? dragFromVi : +ev.dataTransfer.getData('text/plain');
          if (Number.isInteger(fromVi) && Number.isInteger(toVi) && fromVi !== toVi) {
            moveSituVariation(situ, st, fromVi, toVi);
            renderSteps();
          }
        });
      });
      td.querySelector('[data-vsave]').onclick = async ev => {
        ev.stopPropagation();
        if (await persistSituations()) { status(`「${situ.name}」の variations を保存しました`); renderSituList(); }
      };
      td.querySelectorAll('[data-vtest]').forEach(btn => btn.onclick = async ev => {
        ev.stopPropagation();
        const vi = +btn.dataset.vi;
        const cnt = parseInt(btn.closest('tr').querySelector('[data-vcount]').value, 10) || 1;
        if (!(await persistSituations())) return;
        generateVariation(i, vi, cnt, true);
      });
      td.querySelectorAll('[data-vfull]').forEach(btn => btn.onclick = async ev => {
        ev.stopPropagation();
        const vi = +btn.dataset.vi;
        const cnt = parseInt(btn.closest('tr').querySelector('[data-vcount]').value, 10) || 1;
        if (!(await persistSituations())) return;
        generateVariation(i, vi, cnt, false);
      });
      exTr.appendChild(td);
      tbody.appendChild(exTr);
    }
  });

  const total = r.steps.reduce((a, s) => a + (s.count || 0), 0);
  $('rTotal').textContent = total;
  $('rTotalNote').textContent = total >= 100 ? '✓ 100枚以上（選別の余裕あり）' : `あと ${100 - total} 枚で 100`;
  $('rTotalNote').className = total >= 100 ? 'ok' : 'warn';
  $('rCmd').textContent = `.\\Invoke-Generate.ps1 -Recipe ..\\recipes\\${r.title || '(タイトル)'}.json`;
  updatePreview();
}
$('stepAdd').onclick = () => {
  const r = recipes[curRecipeName]; if (!r) return;
  const last = r.steps[r.steps.length - 1];
  const firstSitu = situations[0];
  r.steps.push({
    situation: firstSitu ? firstSitu.id : '',
    outfit: last ? last.outfit : 'normal',
    count: (firstSitu && firstSitu.variations.length) || 10,
    size: last ? last.size : 'portrait_v',
    variationMode: 'cycle'
  });
  selStepIdx = r.steps.length - 1; renderSteps();
};

function updatePreview() {
  const r = recipes[curRecipeName];
  if (!r || selStepIdx < 0 || !r.steps[selStepIdx]) { $('rPreview').textContent = 'step の行をクリックすると合成結果を表示します'; return; }
  const st = r.steps[selStepIdx];
  const situ = situations.find(s => s.id === st.situation);
  const char = characters.find(c => c.id === r.character);
  if (!situ) { $('rPreview').textContent = '⚠ シチュエーションが見つかりません: ' + st.situation; return; }
  const v = situ.variations[0] || '';
  const tagNegExtra = tagCommonPrompt(situ, tagNegatives);
  const negAdd = joinTags(situ.negativeExtra || '', tagNegExtra);
  const negExtra = negAdd ? `, ${negAdd}` : '';
  $('rPreview').textContent = composePrompt(char, st.outfit, situ, v, resolveFaceTags(st, situ), resolveClothesTag(st, 0))
    + (situ.notes ? `\n\n※ ${situ.notes}` : '')
    + `\n\n--- negative (${r.negative}${negAdd ? ' + 追加: ' + negAdd : ''}) ---\n`
    + (settings.negativePresets[r.negative] || r.negative) + negExtra;
}
