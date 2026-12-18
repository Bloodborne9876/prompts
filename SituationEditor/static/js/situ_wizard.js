'use strict';
// ============================================================
// シチュエーション化ウィザード
// ============================================================
// プロンプト文字列をタグチップに分解（{a|b} / (tag:1.2) 内のカンマは割らない）
function splitTags(str) {
  const out = [];
  let depth = 0, cur = '';
  for (const ch of (str || '')) {
    if (ch === '{' || ch === '(' || ch === '[') depth++;
    else if (ch === '}' || ch === ')' || ch === ']') depth = Math.max(0, depth - 1);
    if (ch === ',' && depth === 0) { if (cur.trim()) out.push(cur.trim()); cur = ''; }
    else cur += ch;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}
// 比較用に正規化（小文字・_↔空白・weight構文 (tag:1.2)→tag・エスケープ除去）
function normTag(t) {
  return (t || '').toLowerCase()
    .replace(/\\([()])/g, '$1')
    .replace(/^\(+|\)+$/g, '')
    .replace(/:\s*[\d.]+\s*$/, '')
    .replace(/_/g, ' ')
    .trim();
}
// 除外対象の正規化タグ集合（品質ヘッダ・commonTail・表情・服装テンプレ）
function buildExcludeSet() {
  const set = new Set();
  const add = str => splitTags(str).forEach(t => { const n = normTag(t); if (n) set.add(n); });
  add(settings.qualityHeader);
  add(settings.commonTail);
  faces.forEach(f => add(f.tags));
  Object.values(settings.outfitTemplates || {}).forEach(v => add(v));
  return set;
}

const SITU_PREV_KEY = 'situWizardPrevTags';
function loadPrevTagSet() {
  try { return new Set(JSON.parse(localStorage.getItem(SITU_PREV_KEY) || '[]')); }
  catch { return new Set(); }
}
function savePrevTagSet(tags) {
  try { localStorage.setItem(SITU_PREV_KEY, JSON.stringify([...new Set(tags.map(normTag))])); } catch {}
}

// シチュエーション化ウィザードのモーダルHTMLを組み立てる (状態を持たない純粋な描画部分)
function wizardTemplateHtml(hasPrev, opts) {
  const categoryOpts = sel => categories().map(p => `<option ${p === sel ? 'selected' : ''}>${p}</option>`).join('');
  const sizeOpts = sel => Object.keys(settings.sizes).map(k => `<option ${k === sel ? 'selected' : ''}>${k}</option>`).join('');
  const outfitOpts = sel => allOutfitKeys().map(k => `<option ${k === sel ? 'selected' : ''}>${k}</option>`).join('');
  // カテゴリ別の既存シチュ optgroup
  const situOpts = categories().map(ph => {
    const items = situations.filter(s => categoryOf(s) === ph);
    if (!items.length) return '';
    return `<optgroup label="${ph}">` + items.map(s => `<option value="${s.id}">${s.name}（${s.variations.length}）</option>`).join('') + '</optgroup>';
  }).join('');
  const charOpts = characters.map(c => `<option value="${c.id}">${c.id}（${c.series || ''}）</option>`).join('');

  return `
    <button class="ghost" id="swClose" style="position:absolute;top:12px;right:12px;padding:2px 10px">✕</button>
    <h2 style="margin:0 0 6px;font-size:18px">📝 シチュエーション化</h2>
    <p class="hint" style="margin:0 0 12px">採用タグ（緑）がシチュエーションになります。品質・服装・表情タグは自動で除外側へ。クリックで切替。${hasPrev ? '<br><b>前回との差分</b>（今回追加・変更したタグ）を自動採用しています。' : ''}</p>

    <div class="row" style="align-items:end;margin-bottom:8px">
      <div style="flex:0 0 260px"><label style="margin:0">生成時のキャラ（任意・選ぶとそのキャラのタグを除外）</label>
        <select id="swChar"><option value="">（指定なし）</option>${charOpts}</select></div>
      <div style="flex:0 0 auto"><label style="margin:0">一括</label>
        <span style="display:flex;gap:4px">
          <button class="ghost" id="swAll" style="padding:4px 10px" title="全タグを採用">全採用</button>
          <button class="ghost" id="swNone" style="padding:4px 10px" title="全タグを除外（品質等のみ残す基準に）">全除外</button>
          <button class="ghost" id="swDiff" style="padding:4px 10px" title="前回との差分のみ採用に戻す"${hasPrev ? '' : ' disabled'}>差分のみ</button>
        </span>
      </div>
      <div><span class="hint" id="swKeepCount"></span></div>
    </div>

    <label>✅ 採用（シチュエーション本体）</label>
    <div id="swKeep" style="display:flex;flex-wrap:wrap;gap:6px;min-height:38px;background:var(--bg3);border:1px solid var(--border);border-radius:6px;padding:8px"></div>
    <label style="margin-top:10px">🚫 除外（キャラ・品質・服装・表情）</label>
    <div id="swDrop" style="display:flex;flex-wrap:wrap;gap:6px;min-height:38px;background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:8px;opacity:.75"></div>

    <div style="border-top:1px solid var(--border);margin:16px 0 12px"></div>

    <div class="toolbar" style="gap:16px">
      <label style="margin:0;display:flex;align-items:center;gap:6px;cursor:pointer"><input type="radio" name="swMode" value="append" checked> 既存に追記</label>
      <label style="margin:0;display:flex;align-items:center;gap:6px;cursor:pointer"><input type="radio" name="swMode" value="new"> 新規作成</label>
    </div>

    <div id="swAppend">
      <label>追記先シチュエーション</label>
      <select id="swTarget" style="max-width:420px">${situOpts}</select>
      <label style="margin-top:8px;display:flex;align-items:center;gap:6px;cursor:pointer"><input type="checkbox" id="swNote" style="width:15px;height:15px"> notes に来歴を残す</label>
    </div>

    <div id="swNew" style="display:none">
      <div class="row">
        <div><label>表示名</label><input type="text" id="swName" placeholder="新規シチュエーション"></div>
        <div style="flex:0 0 200px"><label>id（半角英数）</label><input type="text" id="swId"></div>
        <div style="flex:0 0 130px"><label>カテゴリ</label><select id="swCategory">${categoryOpts(defaultCategory())}</select></div>
      </div>
      <div class="row">
        <div style="flex:0 0 150px"><label>既定の服装</label><select id="swOutfit">${outfitOpts('normal')}</select></div>
        <div style="flex:0 0 150px"><label>既定サイズ</label><select id="swSize">${sizeOpts(opts.size || 'portrait_v')}</select></div>
        <div style="flex:0 0 150px"><label>既定の表情</label><select id="swFace">${faceOptions('none', false)}</select></div>
      </div>
    </div>

    <label style="margin-top:12px">プレビュー</label>
    <pre class="preview" id="swPreview"></pre>
    <div class="toolbar" style="margin-top:10px;justify-content:flex-end">
      <button class="primary" id="swSave">保存</button>
      <span class="hint" id="swMsg"></span>
    </div>
  `;
}

// シチュエーション化ウィザードのイベント配線 (一括ボタン/キャラ選択/モード切替/保存)
// ui = { renderChips, renderPreview, keepStr, close } — チップ描画側 (openSituWizard 内の状態) への橋渡し
function wireWizardEvents(box, chips, isKeep, opts, ui) {
  const { renderChips, renderPreview, keepStr, close } = ui;

  // 一括ボタン
  box.querySelector('#swAll').onclick = () => { chips.forEach(c => c.keep = true); renderChips(); };
  box.querySelector('#swNone').onclick = () => { chips.forEach(c => c.keep = false); renderChips(); };
  box.querySelector('#swDiff').onclick = () => { chips.forEach(c => c.keep = isKeep(c.tag)); renderChips(); };

  // キャラ選択 → そのキャラの base + 全 outfits タグを除外側へ
  box.querySelector('#swChar').onchange = e => {
    const c = characters.find(x => x.id === e.target.value);
    const charSet = new Set();
    if (c) {
      splitTags(c.base).forEach(t => charSet.add(normTag(t)));
      Object.values(c.outfits || {}).forEach(v => splitTags(v).forEach(t => charSet.add(normTag(t))));
    }
    chips.forEach(ch => { if (charSet.has(normTag(ch.tag))) ch.keep = false; });
    renderChips();
  };

  // モード切替
  box.querySelectorAll('input[name=swMode]').forEach(r => r.onchange = () => {
    const mode = box.querySelector('input[name=swMode]:checked').value;
    box.querySelector('#swAppend').style.display = mode === 'append' ? '' : 'none';
    box.querySelector('#swNew').style.display = mode === 'new' ? '' : 'none';
    renderPreview();
  });
  box.querySelector('#swTarget').onchange = renderPreview;
  // 名前 → id 自動slug
  box.querySelector('#swName').oninput = () => {
    const idEl = box.querySelector('#swId');
    if (!idEl.dataset.touched) idEl.value = 'new_' + Date.now() % 100000;
    renderPreview();
  };
  box.querySelector('#swId').oninput = e => { e.target.dataset.touched = '1'; renderPreview(); };
  box.querySelector('#swCategory').onchange = renderPreview;

  box.querySelector('#swSave').onclick = async () => {
    const line = keepStr();
    if (!line) { box.querySelector('#swMsg').textContent = '採用タグが空です'; return; }
    const mode = box.querySelector('input[name=swMode]:checked').value;
    try {
      if (mode === 'append') {
        const s = situations.find(x => x.id === box.querySelector('#swTarget').value);
        if (!s) { box.querySelector('#swMsg').textContent = '追記先を選択してください'; return; }
        s.variations.push(line);
        if (box.querySelector('#swNote').checked) {
          const note = `${todayStr()}${opts.seed ? ' seed ' + opts.seed : ''} から追加`;
          s.notes = s.notes ? s.notes + '\n' + note : note;
        }
        await api.put('/api/data/situations', { situations });
        status(`「${s.name}」に variation を追加しました`);
      } else {
        const id = box.querySelector('#swId').value.trim();
        const name = box.querySelector('#swName').value.trim();
        if (!name) { box.querySelector('#swMsg').textContent = '表示名を入力してください'; return; }
        if (!slugOk(id)) { box.querySelector('#swMsg').textContent = 'id は半角英数(_)で入力してください'; return; }
        if (situations.some(s => s.id === id)) { box.querySelector('#swMsg').textContent = `id「${id}」は既に存在します`; return; }
        const s = {
          id, name, category: box.querySelector('#swCategory').value, tags: [], base: '',
          variations: [line], notes: '', negativeExtra: '',
          defaultOutfit: box.querySelector('#swOutfit').value,
          defaultSize: box.querySelector('#swSize').value,
          defaultFace: box.querySelector('#swFace').value,
        };
        situations.unshift(s);
        await api.put('/api/data/situations', { situations });
        status(`新規シチュエーション「${name}」を作成しました`);
      }
      renderSituList();
      close();
    } catch (e) {
      box.querySelector('#swMsg').textContent = 'エラー: ' + e.message;
    }
  };
}

function openSituWizard(promptStr, opts = {}) {
  const excludeSet = buildExcludeSet();
  const prevSet = loadPrevTagSet();           // 前回ウィザードを開いたときのタグ集合
  const hasPrev = prevSet.size > 0;
  const allTags = splitTags(promptStr);
  // チップ状態: { tag, keep(bool) }  keep=採用 / !keep=除外
  // 前回プロンプトがある場合は「前回に無い=今回追加・変更したタグ」だけ採用。品質/表情/服装は常に除外。
  const isKeep = tag => {
    const n = normTag(tag);
    if (excludeSet.has(n)) return false;
    return hasPrev ? !prevSet.has(n) : true;
  };
  let chips = allTags.map(tag => ({ tag, keep: isKeep(tag) }));
  // 今回のプロンプトを次回比較用に保存
  savePrevTagSet(allTags);

  const ov = document.createElement('div');
  ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.80);z-index:160;display:flex;align-items:center;justify-content:center';
  ov.onclick = e => { if (e.target === ov) ov.remove(); };
  const box = document.createElement('div');
  box.style.cssText = 'background:var(--bg2);border:1px solid var(--border);border-radius:10px;padding:20px;max-width:820px;width:95vw;max-height:88vh;overflow-y:auto;position:relative';
  ov.appendChild(box);
  document.body.appendChild(ov);

  box.innerHTML = wizardTemplateHtml(hasPrev, opts);

  const close = () => ov.remove();
  box.querySelector('#swClose').onclick = close;

  function renderChips() {
    const keepBox = box.querySelector('#swKeep'), dropBox = box.querySelector('#swDrop');
    keepBox.innerHTML = ''; dropBox.innerHTML = '';
    chips.forEach((c, i) => {
      const chip = document.createElement('span');
      chip.textContent = c.tag;
      chip.style.cssText = `padding:3px 9px;border-radius:12px;cursor:pointer;font-size:12px;user-select:none;border:1px solid ${c.keep ? 'var(--ok)' : 'var(--border)'};color:${c.keep ? '#cdeccc' : 'var(--fg-dim)'};${c.keep ? 'background:rgba(76,175,125,.15)' : ''}`;
      chip.title = c.keep ? 'クリックで除外へ' : 'クリックで採用へ';
      chip.onclick = () => { chips[i].keep = !chips[i].keep; renderChips(); };
      (c.keep ? keepBox : dropBox).appendChild(chip);
    });
    box.querySelector('#swKeepCount').textContent = `採用 ${chips.filter(c => c.keep).length} / 全 ${chips.length} タグ`;
    renderPreview();
  }

  const keepStr = () => chips.filter(c => c.keep).map(c => c.tag).join(', ');

  function renderPreview() {
    const mode = box.querySelector('input[name=swMode]:checked').value;
    const line = keepStr();
    if (mode === 'append') {
      const t = box.querySelector('#swTarget').value;
      const s = situations.find(x => x.id === t);
      box.querySelector('#swPreview').textContent = s
        ? `「${s.name}」の variations に1行追加:\n+ ${line}\n\n（現在 ${s.variations.length} → ${s.variations.length + 1} 行）`
        : '追記先を選択してください';
    } else {
      const name = box.querySelector('#swName').value.trim() || '(名前未入力)';
      const id = box.querySelector('#swId').value.trim() || '(id未入力)';
      box.querySelector('#swPreview').textContent =
        `新規シチュエーション:\nid: ${id}\nname: ${name}\ncategory: ${box.querySelector('#swCategory').value}\nbase: (空)\nvariations:\n  - ${line}`;
    }
  }

  wireWizardEvents(box, chips, isKeep, opts, { renderChips, renderPreview, keepStr, close });

  renderChips();
}
