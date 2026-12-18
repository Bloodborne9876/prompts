'use strict';
$('llmGenAll').onclick = () => {
  const reqs = llmRequests.filter(r => r.kind === 'situation' && r.status === 'done' && r.result);
  if (!reqs.length) { alert('生成できる結果（作成済み・未登録）がありません'); return; }
  const total = reqs.reduce((a, r) => a + llmImageCount(r), 0);
  if (!confirm(`${reqs.length} 件（計 ${total} 枚）をフリー生成キューに積みます。よろしいですか？`)) return;
  llmQueueGen(reqs);
};

// ----- 選択肢
function charOptionsHtml(selected, allowNone) {
  return (allowNone ? `<option value="" ${!selected ? 'selected' : ''}>（指定なし）</option>` : '') +
    characters.map(c => `<option value="${escHtml(c.id)}" ${c.id === selected ? 'selected' : ''}>${escHtml(c.name || c.id)}（${escHtml(c.series || '-')}）</option>`).join('');
}
function outfitKeysOf(charId) {
  const c = characters.find(x => x.id === charId);
  const keys = new Set(['normal', ...Object.keys(settings.outfitTemplates || {}), ...Object.keys(c?.outfits || {})]);
  return [...keys];
}
const optionsHtml = (values, selected, labels) => values.map(v => `<option value="${escHtml(v)}" ${v === selected ? 'selected' : ''}>${escHtml(labels ? labels(v) : v)}</option>`).join('');

// ----- 入力欄
function llmInputHtml(req) {
  const i = req.input;
  if (req.kind === 'character') return `
    <div class="row">
      <div style="flex:0 0 220px"><label>作品名</label><input type="text" data-in="series" value="${escHtml(i.series)}"></div>
      <div style="flex:0 0 220px"><label>キャラ名</label><input type="text" data-in="name" value="${escHtml(i.name)}"></div>
      <div><label>補足（任意: 外見の注意点・欲しい服装など）</label><input type="text" data-in="text" value="${escHtml(i.text)}"></div>
    </div>`;
  if (req.kind === 'outfit') return `
    <div class="row">
      <div style="flex:0 0 240px"><label>対象キャラ</label><select data-in="characterId">${charOptionsHtml(i.characterId, false)}</select></div>
      <div><label>服装の説明</label><input type="text" data-in="text" value="${escHtml(i.text)}" placeholder="例: 夏祭りの浴衣。紺地に朝顔柄、うちわを持つ"></div>
    </div>`;
  return `
    <div class="row">
      <div style="flex:0 0 220px"><label>キャラ</label><select data-in="characterId">${charOptionsHtml(i.characterId, true)}</select></div>
      <div style="flex:0 0 160px"><label>服装</label><select data-in="outfit">${optionsHtml(outfitKeysOf(i.characterId), i.outfit)}</select></div>
      <div style="flex:0 0 160px"><label>カテゴリ</label><select data-in="category"><option value="">LLMに任せる</option>${optionsHtml(categories(), i.category)}</select></div>
      <div style="flex:0 0 110px" title="連続コマの枚数。指定すると状況に書いた動作を順番どおり、ちょうどこの件数の variations で返す（0 = LLM に任せる）"><label>コマ数 (0=任せる)</label><input type="number" data-in="frames" value="${parseInt(i.frames, 10) || 0}" min="0" max="12"></div>
    </div>
    <label>状況（自然文）</label>
    <textarea data-in="text" rows="${LLM_TA_ROWS}" placeholder="例: 放課後の教室で窓際に座り、夕日を眺めている ／ 連続コマなら「教室で 立つ → 椅子に座る → おじぎ」＋コマ数 3">${escHtml(i.text)}</textarea>`;
}

// ----- 結果欄 (すべて手で編集可。data-r = result のフィールド名)
function llmResultHtml(req) {
  const r = req.result; if (!r) return '';
  if (req.kind === 'character') return `
    <div class="row">
      <div style="flex:0 0 180px"><label>id</label><input type="text" data-r="id" value="${escHtml(r.id)}"></div>
      <div style="flex:0 0 200px"><label>表示名</label><input type="text" data-r="name" value="${escHtml(r.name)}"></div>
      <div style="flex:0 0 200px"><label>作品</label><input type="text" data-r="series" value="${escHtml(r.series)}"></div>
    </div>
    <label>base（外見タグ）</label><textarea data-r="base" rows="${LLM_TA_ROWS}" class="tagcomp">${escHtml(r.base)}</textarea>
    <label>説明</label><textarea data-r="description" rows="${LLM_TA_ROWS}">${escHtml(r.description)}</textarea>
    <label>服装パターン（key / タグ / メモ）</label>
    <div data-outfits>${Object.entries(r.outfits || {}).map(([k, v]) => `
      <div class="llm-outfit-row">
        <input type="text" data-okey value="${escHtml(k)}" style="flex:0 0 140px;width:140px">
        <input type="text" data-oval value="${escHtml(v)}" class="tagcomp" style="flex:1">
        <input type="text" data-onote value="${escHtml((r.outfitNotes || {})[k] || '')}" style="flex:0 0 220px;width:220px">
        <button class="danger" data-odel>×</button>
      </div>`).join('')}</div>`;
  if (req.kind === 'outfit') return `
    <div class="row">
      <div style="flex:0 0 180px"><label>key</label><input type="text" data-r="key" value="${escHtml(r.key)}"></div>
      <div><label>メモ</label><input type="text" data-r="note" value="${escHtml(r.note)}"></div>
    </div>
    <label>タグ</label><textarea data-r="tags" rows="${LLM_TA_ROWS}" class="tagcomp">${escHtml(r.tags)}</textarea>`;
  return `
    <div class="row">
      <div style="flex:0 0 180px"><label>id</label><input type="text" data-r="id" value="${escHtml(r.id)}"></div>
      <div style="flex:0 0 220px"><label>表示名</label><input type="text" data-r="name" value="${escHtml(r.name)}"></div>
      <div style="flex:0 0 140px"><label>カテゴリ</label><select data-r="category">${optionsHtml(categories(), r.category)}</select></div>
      <div><label>メモ</label><input type="text" data-r="notes" value="${escHtml(r.notes)}"></div>
    </div>
    <label>base</label><textarea data-r="base" rows="${LLM_TA_ROWS}" class="tagcomp">${escHtml(r.base)}</textarea>
    <label>variations（1行 = 1コマ / 1バリエーション。③ の画像生成は上から順に全行）${r.frames ? `　<span class="hint">指定コマ数 ${r.frames}</span>` : ''}</label><textarea data-r="variations" rows="${Math.max(LLM_TA_ROWS, (r.variations || []).length)}" class="tagcomp">${escHtml((r.variations || []).join('\n'))}</textarea>
    <div class="row">
      <div><label>追加ネガティブ</label><input type="text" data-r="negativeExtra" value="${escHtml(r.negativeExtra)}" class="tagcomp"></div>
      <div style="flex:0 0 150px"><label>既定の服装</label><select data-r="defaultOutfit">${optionsHtml(outfitKeysOf(req.input.characterId), r.defaultOutfit)}</select></div>
      <div style="flex:0 0 150px"><label>既定の表情</label><select data-r="defaultFace">${faceOptions(r.defaultFace, false)}</select></div>
      <div style="flex:0 0 150px"><label>既定サイズ</label><select data-r="defaultSize">${optionsHtml(Object.keys(settings.sizes), r.defaultSize)}</select></div>
    </div>
    <details class="llm-more" data-preview-box ${llmPreviewOpen ? 'open' : ''}><summary>プロンプトプレビュー（コマごと。実際に生成されるプロンプト）</summary>
      <pre class="preview" data-preview style="max-height:none;overflow:visible"></pre></details>`;
}
// 結果欄のフォーム → req.result
function collectLlmResult(el, req) {
  const r = req.result; if (!r) return;
  el.querySelectorAll('[data-r]').forEach(f => {
    const k = f.dataset.r;
    r[k] = k === 'variations' ? f.value.split('\n').map(v => v.trim()).filter(Boolean) : f.value.trim();
  });
  if (req.kind === 'character') {
    const outfits = {}, notes = {};
    el.querySelectorAll('.llm-outfit-row').forEach(row => {
      const k = row.querySelector('[data-okey]').value.trim();
      if (!k) return;
      outfits[k] = row.querySelector('[data-oval]').value.trim();
      const n = row.querySelector('[data-onote]').value.trim();
      if (n) notes[k] = n;
    });
    r.outfits = outfits; r.outfitNotes = notes;
  }
}
// ----- ⚠ 辞書に無いタグの対処: 候補で差し替え / 辞書で探して差し替え / 消す / このまま (警告だけ消す) / 辞書に追加
// 書き換えは結果のタグ欄 (キャラ: base・服装、服装: tags、シチュ: base・variations) の同じタグ全部に効く
const llmSuggestCache = new Map();   // タグ → 近い辞書タグ [{tag, count, jp}] (/api/tags/suggest。辞書は追加しかしないので消さない)
function llmTagSlots(req) {
  const r = req.result, slots = [];
  if (!r) return slots;
  const add = (label, get, set) => slots.push({ label, get, set });
  if (req.kind === 'outfit') add('タグ', () => r.tags, v => { r.tags = v; });
  else add('base', () => r.base, v => { r.base = v; });
  if (req.kind === 'situation') (r.variations || []).forEach((_, i) => add(`コマ${i + 1}`, () => r.variations[i], v => { r.variations[i] = v; }));
  if (req.kind === 'character') Object.keys(r.outfits || {}).forEach(k => add(`服装 ${k}`, () => r.outfits[k], v => { r.outfits[k] = v; }));
  return slots;
}
// まだ結果に残っている「辞書に無い」タグ (タグごとに1件。fields = 今そのタグがある欄)
function llmUnknownTags(req) {
  const tags = [...new Set((req.warnings || []).filter(w => w.level === 'unknown' && w.tag).map(w => w.tag))];
  const slots = llmTagSlots(req);
  return tags.map(tag => ({ tag, fields: slots.filter(s => splitTags(s.get()).includes(tag)).map(s => s.label) }))
    .filter(u => u.fields.length);
}
// tag を repl (タグの配列。空 = 消す) に差し替える。重なったタグは1つにし、空になったコマは消す
function llmReplaceTag(req, tag, repl) {
  for (const s of llmTagSlots(req)) {
    const toks = splitTags(s.get());
    if (!toks.includes(tag)) continue;
    const out = [];
    for (const t of toks) for (const x of (t === tag ? repl : [t])) if (!out.includes(x)) out.push(x);
    s.set(out.join(', '));
  }
  if (req.kind === 'situation') req.result.variations = (req.result.variations || []).filter(v => v.trim());
}
// repl = null なら「このまま」(タグは残して警告だけ消す)
function llmResolveUnknown(req, el, tag, repl) {
  // 描き直しで消える入力欄にフォーカスがあると、Chrome が消す途中で change を出し、
  // 結果欄のハンドラが古い画面の値で result を上書きする。先にフォーカスを外して change を済ませておく
  if (el.contains(document.activeElement)) document.activeElement.blur();
  collectLlmResult(el, req);
  if (repl) {
    llmReplaceTag(req, tag, repl);
    // 直し方を覚えて、次から同じタグはサーバーが自動で直す (LLM のルールにも渡る)
    api.post('/api/tags/fixes', { tag, to: repl }).catch(e => console.warn('直し方を記録できません', e));
  }
  req.warnings = (req.warnings || []).filter(w => !(w.level === 'unknown' && w.tag === tag));
  persistLlmRequests();
  const sc = el.scrollTop;
  renderLlmDetail();
  el.scrollTop = sc;
  renderLlmList();
}
// 自前の追加辞書に登録 → ほかの依頼の同じ ⚠ も消して、この依頼は「このまま」と同じ扱い
async function llmAddToDict(req, el, tag, btn) {
  btn.disabled = true;
  try {
    const res = await api.post('/api/tags/add', { tags: [tag] });
    const sk = (res.skipped || [])[0];
    if (sk && sk.reason !== '辞書にある') { alert(`辞書に追加できません: ${sk.tag}（${sk.reason}）`); btn.disabled = false; return; }
    for (const r of llmRequests) if (r !== req) r.warnings = (r.warnings || []).filter(w => !(w.level === 'unknown' && w.tag === tag));
    llmResolveUnknown(req, el, tag, null);   // 保存 (persistLlmRequests) もここで
  } catch (e) { alert(`辞書に追加できません: ${e.message}`); btn.disabled = false; }
}
const llmCandsHtml = cands => !cands ? '<span class="hint">候補を取得できませんでした</span>'
  : !cands.length ? '<span class="hint">近い候補なし</span>'
  : cands.map((c, j) => `<button class="llm-cand" data-cand="${j}" title="このタグに差し替え（${escHtml([c.jp, `${Number(c.count).toLocaleString()} 件`].filter(Boolean).join(' · '))}）">${escHtml(c.tag)}${c.jp ? `<small>${escHtml(llmShort(c.jp, 10))}</small>` : ''}</button>`).join('');
function llmUnknownHtml(req) {
  const list = llmUnknownTags(req);
  if (!list.length) return '';
  return `<div class="llm-unknown">
    <div class="llm-warn unknown"><b>⚠ 辞書に無いタグ ${list.length}件</b>　<span class="hint">モデルに効かないことが多い。候補を押すと差し替え（同じタグは全部の欄で。直し方は覚えて、次からは自動で直し LLM にも伝える）／合う候補が無ければ「辞書で探す」に打って ↪（カンマ区切りで複数可）／要らなければ ✕ 消す／固有名など意図して使うなら「このまま」（この依頼だけ）か「📖 辞書に追加」（以後どの依頼でも ⚠ にしない）</span></div>
    ${list.map((u, i) => `<div class="llm-unk-row" data-unk="${i}">
      <span class="llm-unk-tag">${escHtml(u.tag)}</span><span class="hint">${escHtml(u.fields.join(' / '))}</span>
      <span class="llm-unk-cands" data-unk-cands>${llmSuggestCache.has(u.tag) ? llmCandsHtml(llmSuggestCache.get(u.tag)) : '<span class="hint">候補を探しています…</span>'}</span>
      <span class="llm-unk-tools">
        <input type="text" class="tagcomp" data-unk-input placeholder="辞書で探す…" title="タグを打つと辞書の候補が出る。Enter / ↪ で差し替え">
        <button class="ghost" data-unk-apply title="入力したタグに差し替え">↪</button>
        <button class="danger" data-unk-del title="このタグを結果から消す">✕ 消す</button>
        <button class="ghost" data-unk-keep title="タグは残して、この依頼の警告だけ消す">このまま</button>
        <button class="ghost" data-unk-dict title="タグは残して自前の追加辞書 (data/user_tags.csv) に登録する。すぐ反映され、以後は ⚠ にならずタグ補完にも出る（ほかの依頼の同じ ⚠ も消す）">📖 辞書に追加</button>
      </span>
    </div>`).join('')}</div>`;
}
function llmBindUnknown(el, req) {
  const box = el.querySelector('.llm-unknown');
  if (!box) return;
  const list = llmUnknownTags(req);
  const bindCands = (row, u) => row.querySelectorAll('[data-cand]').forEach(b => b.onclick = () =>
    llmResolveUnknown(req, el, u.tag, [llmSuggestCache.get(u.tag)[+b.dataset.cand].tag]));
  box.querySelectorAll('[data-unk]').forEach(row => {
    const u = list[+row.dataset.unk];
    bindCands(row, u);
    const inp = row.querySelector('[data-unk-input]');
    inp.addEventListener('change', e => e.stopPropagation());   // 結果欄の編集扱いにしない
    const apply = () => { const v = splitTags(inp.value); if (v.length) llmResolveUnknown(req, el, u.tag, v); else inp.focus(); };
    row.querySelector('[data-unk-apply]').onclick = apply;
    // タグ補完の候補が出ている間の Enter は補完側が使う (defaultPrevented)
    inp.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.defaultPrevented) { e.preventDefault(); apply(); } });
    row.querySelector('[data-unk-del]').onclick = () => llmResolveUnknown(req, el, u.tag, []);
    row.querySelector('[data-unk-keep]').onclick = () => llmResolveUnknown(req, el, u.tag, null);
    row.querySelector('[data-unk-dict]').onclick = e => llmAddToDict(req, el, u.tag, e.currentTarget);
  });
  const missing = list.map(u => u.tag).filter(t => !llmSuggestCache.has(t));
  if (!missing.length) return;
  api.post('/api/tags/suggest', { tags: missing, limit: 6 })
    .then(res => missing.forEach(t => llmSuggestCache.set(t, res[t] || [])))
    .catch(() => {})
    .then(() => {
      if (!box.isConnected) return;
      box.querySelectorAll('[data-unk]').forEach(row => {
        const u = list[+row.dataset.unk];
        if (!missing.includes(u.tag)) return;
        row.querySelector('[data-unk-cands]').innerHTML = llmCandsHtml(llmSuggestCache.get(u.tag) || null);
        bindCands(row, u);
      });
    });
}
function situFromLlm(req) {
  const r = req.result;
  return { id: r.id, name: r.name, category: r.category, tags: r.tags || [], base: r.base, variations: r.variations || [],
    notes: r.notes || '', negativeExtra: r.negativeExtra || '', defaultOutfit: r.defaultOutfit || 'normal',
    defaultFace: r.defaultFace || 'none', defaultSize: r.defaultSize || 'portrait_v' };
}
// variation idx 番 (コマ) のプロンプト。variations が空なら base だけ
function llmSituPrompt(req, idx = 0) {
  const situ = situFromLlm(req);
  const char = characters.find(c => c.id === req.input.characterId) || null;
  const faceTags = situ.defaultFace === 'none' ? '' : (faces.find(f => f.id === situ.defaultFace)?.tags || '');
  return composePrompt(char, situ.defaultOutfit, situ, situ.variations[idx] || '', faceTags, '');
}
// 生成するコマの数 (variations が空でも base だけで1コマ)
const llmFrameCount = req => req.kind === 'situation' ? Math.max(1, (req.result?.variations || []).length) : 1;
function updateLlmPreview(el, req) {
  const pre = el.querySelector('[data-preview]');
  if (!pre || !req.result) return;
  const n = llmFrameCount(req);
  pre.textContent = n === 1 ? llmSituPrompt(req, 0)
    : Array.from({ length: n }, (_, k) => `#${k + 1}\n${llmSituPrompt(req, k)}`).join('\n\n');
}
const llmSource = req => ({ type: 'llm', requestId: req.id, request: req.kind === 'character'
  ? [req.input.series, req.input.name, req.input.text].filter(Boolean).join(' / ') : req.input.text,
  model: req.model || '', system: req.usedSystem || '', createdAt: new Date().toISOString() });

// 詳細欄のテキストボックスの高さ。描き直し (🔁 作り直す・作成完了など) で戻らないよう、
// 手で変えた高さを欄ごと (data-in / data-r) に覚えて描き直した後に当て直す。localStorage にも残す
const LLM_TA_ROWS = 10;   // 最初の高さ (行)
const LLM_TA_KEY = 'llmTextareaHeights';
let llmTaHeights = (() => { try { return JSON.parse(localStorage.getItem(LLM_TA_KEY) || '{}'); } catch { return {}; } })();
const llmTaKey = ta => ta.dataset.in ? 'in:' + ta.dataset.in : ta.dataset.r ? 'r:' + ta.dataset.r : '';
function llmSaveTaHeights(el) {
  let changed = false;
  el.querySelectorAll('textarea').forEach(ta => {
    const k = llmTaKey(ta);
    if (k && ta.style.height && llmTaHeights[k] !== ta.style.height) { llmTaHeights[k] = ta.style.height; changed = true; }
  });
  if (changed) try { localStorage.setItem(LLM_TA_KEY, JSON.stringify(llmTaHeights)); } catch { }
}
function llmRestoreTaHeights(el) {
  el.querySelectorAll('textarea').forEach(ta => { const h = llmTaHeights[llmTaKey(ta)]; if (h) ta.style.height = h; });
}
// ドラッグで高さを変えたら (描き直しを待たずに) すぐ覚える
$('llmDetail').addEventListener('mouseup', e => { if (e.target.tagName === 'TEXTAREA') llmSaveTaHeights($('llmDetail')); });

function renderLlmDetail() {
  const el = $('llmDetail');
  llmSaveTaHeights(el);
  const req = llmSelected();
  if (!req) {
    el.innerHTML = `<div class="llm-empty">
      <h3>${escHtml(LLM_KIND_LABEL[llmKind])}を LLM で作る</h3>
      <p class="hint">${escHtml(LLM_KIND_INTRO[llmKind])}</p>
      <p class="hint">① 依頼する → ② 結果を直す → ③ 登録・画像生成</p>
      <button class="primary" data-act="new">＋ 新しい依頼</button></div>`;
    el.querySelector('[data-act="new"]').onclick = llmNewRequest;
    return;
  }
  const kind = req.kind, label = LLM_KIND_LABEL[kind];
  const busy = req.status === 'sending' || req.status === 'queued';
  const canGen = kind !== 'outfit';
  // ⚠ 辞書に無いタグは対処ボタン付きで常に見せる (llmUnknownHtml)。⛔ 除外 / ℹ 置き換えなどは件数だけ見せて折りたたむ
  const wl = (req.warnings || []).filter(w => w.level !== 'unknown');
  const wcount = (lv, icon, text) => { const n = wl.filter(w => w.level === lv).length; return n ? `<span class="llm-warn ${lv}">${icon} ${text} ${n}件</span>` : ''; };
  const warns = wl.length ? `<details class="llm-more"><summary>${[wcount('blocked', '⛔', '除外したタグ'), wcount('info', 'ℹ', '置き換えなど')].filter(Boolean).join('　')}</summary>
    ${wl.map(w => `<div class="llm-warn ${escHtml(w.level)}">${w.level === 'blocked' ? '⛔' : 'ℹ'} ${escHtml(w.text)}</div>`).join('')}</details>` : '';
  el.innerHTML = `
    <div class="llm-detail-head">
      <span class="llm-state ${escHtml(req.status)}">${LLM_STATE_LABEL[req.status] || escHtml(req.status)}</span>
      ${req.result && req.model ? `<span class="hint" title="この結果を作ったモデルとルール">${escHtml(req.model)} · ルール「${escHtml(req.usedSystem || '標準')}」</span>` : ''}
      <span style="margin-left:auto"></span>
      <button class="ghost" data-act="dup" title="同じ入力で新しい依頼を作る">⧉ 複製</button>
      <button class="danger" data-act="del" title="この依頼を削除（登録済みのデータは消えません）">🗑 削除</button>
    </div>
    <section class="llm-step">
      <h4>① 依頼する</h4>
      <div class="llm-presets">
        <label class="llm-inline" title="LLM に毎回渡す決まり事（システムプロンプト）。作成・編集は「⚙ ルール・指示・接続」">📜 ルール<select data-sys>${llmSystemOptionsHtml(req)}</select></label>
        <select data-instr title="登録した指示・送信履歴を入力欄に読み込む（キャラ・服装の選択はそのまま）">${llmInstrOptionsHtml(kind)}</select>
        <button class="ghost" data-act="saveinstr" title="今の入力を名前を付けて指示として登録">💾 この指示を登録</button>
      </div>
      ${llmInputHtml(req)}
      <div class="toolbar" style="margin:8px 0 0">
        <button class="primary" data-act="send" ${busy ? 'disabled' : ''}>${busy ? (req.status === 'queued' ? '作成待ち…' : '作成中…') : req.result ? '🔁 作り直す' : '🤖 LLM で作成'}</button>
        ${kind === 'situation' ? `<label class="llm-inline" title="同じ依頼を N 回 LLM に送り、N 案を作る（2案目以降は一覧に新しい依頼として並ぶ）">案の数<input type="number" data-batch-n value="${req.batchN || 1}" min="1" max="20" style="width:56px"></label>` : ''}
      </div>
      ${req.error ? `<div class="hint error" style="margin-top:4px">${escHtml(req.error)}</div>` : ''}
    </section>
    <section class="llm-step ${req.result ? '' : 'dim'}">
      <h4>② 結果を直す</h4>
      ${req.result ? `<div class="llm-result">
        ${llmResultHtml(req)}
        ${llmUnknownHtml(req)}
        ${warns}
        <details class="llm-more"><summary>LLM の生の返答</summary><pre class="preview">${escHtml(req.raw)}</pre></details>
      </div>` : `<div class="hint">${busy ? 'LLM が作成中です…' : '① で作成すると、ここに下書きが出ます（すべて手で直せます）'}</div>`}
    </section>
    <section class="llm-step ${req.result ? '' : 'dim'}">
      <h4>③ 使う</h4>
      ${req.status === 'registered' ? `<div style="margin:4px 0">✔ ${escHtml(label)}「${escHtml(req.registeredId)}」として登録済み <button class="ghost" data-act="open">開く</button></div>` : ''}
      <div class="toolbar" style="margin:6px 0 0">
        ${req.result && req.status !== 'registered' ? `<button class="primary" data-act="register">📝 ${escHtml(label)}として登録</button>` : ''}
        ${canGen ? `<button class="ghost" data-act="gen" ${req.result ? '' : 'disabled'} title="結果のプロンプトでフリー生成キューに積む${kind === 'situation' ? '（variations を上から順に全コマ。' : '（'}サイズは結果の既定、steps/同時生成/Hires/Spectrum/モデル はフリータブの値）">🎨 画像を生成</button>
        <label class="llm-inline" title="${kind === 'situation' ? '1コマ（1 variation）' : '1結果'}あたりの枚数">×<input type="number" data-gen-count value="${req.genCount || 1}" min="1" max="50" style="width:56px">枚${kind === 'situation' ? '／コマ' : ''}</label>` : ''}
        ${kind === 'situation' ? `<label class="llm-inline" title="ON: ランダムに決めた seed を全コマで共通にする（×N枚なら seed, seed+1 … を各コマで共有）。絵柄・背景がそろいやすい。seed 指定のため同時生成のまとめは効かない&#10;OFF: コマごと・1枚ごとにランダム"><input type="checkbox" data-seed-shared ${req.seedShared ? 'checked' : ''} style="width:16px;height:16px">seed 共通</label>
        <label class="llm-inline" title="① で作成し終えたら、この枚数・seed 設定でそのまま生成キューに積む（案の数が複数なら全案を作り終えてからまとめて積む）"><input type="checkbox" data-auto-gen ${req.autoGen ? 'checked' : ''} style="width:16px;height:16px">作成したら自動で生成</label>` : ''}
        ${canGen && req.result ? '<button class="ghost" data-act="free" title="このプロンプトをフリータブに入れて切り替える（シチュは先頭のコマ）">🧪 フリーで試す</button>' : ''}
      </div>
    </section>`;
  llmRestoreTaHeights(el);

  // ① ルール / 指示の呼び出し / 入力欄
  el.querySelector('[data-sys]').addEventListener('change', e => { req.systemId = e.target.value; persistLlmRequests(); });
  el.querySelector('[data-instr]').addEventListener('change', e => {
    const v = e.target.value; e.target.value = '';
    if (v && llmApplyInstr(req, v)) llmRefresh(req);
  });
  el.querySelectorAll('[data-in]').forEach(f => f.addEventListener('change', () => {
    if (f.dataset.in === 'frames') {
      f.value = Math.max(0, Math.min(12, parseInt(f.value, 10) || 0));
      req.input.frames = Number(f.value);
    } else req.input[f.dataset.in] = f.value;
    persistLlmRequests();
    if (f.dataset.in === 'characterId' && req.kind === 'situation' && !outfitKeysOf(req.input.characterId).includes(req.input.outfit)) req.input.outfit = 'normal';
    if (f.dataset.in === 'characterId') llmRefresh(req); else renderLlmList();
  }));
  el.querySelector('[data-batch-n]')?.addEventListener('change', e => { req.batchN = clampInt(e.target.value, 20); e.target.value = req.batchN; persistLlmRequests(); });
  // ② 結果欄
  const resBox = el.querySelector('.llm-result');
  if (resBox) {
    const onEdit = () => { collectLlmResult(el, req); updateLlmPreview(el, req); persistLlmRequests(); renderLlmList(); };
    resBox.addEventListener('change', onEdit);
    resBox.addEventListener('input', () => { collectLlmResult(el, req); updateLlmPreview(el, req); });
    resBox.querySelectorAll('[data-odel]').forEach(b => b.onclick = () => { b.closest('.llm-outfit-row').remove(); onEdit(); });
    resBox.querySelector('[data-preview-box]')?.addEventListener('toggle', e => { llmPreviewOpen = e.target.open; });
    updateLlmPreview(el, req);
    llmBindUnknown(el, req);
  }
  // ③ 生成設定
  el.querySelector('[data-auto-gen]')?.addEventListener('change', e => { req.autoGen = e.target.checked; persistLlmRequests(); });
  el.querySelector('[data-gen-count]')?.addEventListener('change', e => { req.genCount = clampInt(e.target.value, 50); e.target.value = req.genCount; persistLlmRequests(); });
  el.querySelector('[data-seed-shared]')?.addEventListener('change', e => { req.seedShared = e.target.checked; persistLlmRequests(); });
  el.querySelectorAll('[data-act]').forEach(b => b.onclick = () => llmAction(b.dataset.act, req, el));
}
function clampInt(v, max) { return Math.max(1, Math.min(max, parseInt(v, 10) || 1)); }

// LLM の結果 → フリー生成のプロンプト / ネガティブ / サイズ (フリータブの入力欄は書き換えない)
// シチュは idx 番のコマ (variation)。キャラの結果はネガティブ・サイズを持たないのでフリータブの今の値を使う
function llmFreePayload(req, idx = 0) {
  const r = req.result;
  if (req.kind === 'situation') {
    const neg = settings.negativePresets[settings.defaultNegative] || '';
    return { prompt: llmSituPrompt(req, idx), negative: joinTags(neg, r.negativeExtra),
      size: settings.sizes[r.defaultSize] ? r.defaultSize : $('frSize').value };
  }
  const sep = settings.useBreak ? '\nBREAK\n' : '\n';
  return { prompt: [settings.qualityHeader, joinTags(r.base, (r.outfits || {}).normal || '')].filter(b => b && b.trim()).join(sep),
    negative: $('frNeg').value.trim(), size: $('frSize').value };
}
function llmApplyToFree(req) {
  const p = llmFreePayload(req);
  $('frPrompt').value = p.prompt;
  if (req.kind === 'situation') { $('frNeg').value = p.negative; $('frSize').value = p.size; }
}
// 1行ぶんの生成枚数 (コマ数 × 枚数)
const llmImageCount = req => llmFrameCount(req) * clampInt(req.genCount, 50);
// LLM の結果をフリー生成キューへ積む。シチュは variations を上から順に全コマ、各コマ genCount 枚。
// seedShared なら行ごとにランダムな seed S を1つ決めて全コマに送る (サーバーが i 枚目を S+i にするので各コマの i 枚目が同じ seed)。
// steps / 同時生成 / Hires / Spectrum / モデル はフリータブの値
async function llmQueueGen(reqs) {
  let queued = 0, images = 0, last = null, err = '';
  outer:
  for (const req of reqs) {
    const n = clampInt(req.genCount, 50);
    const seed = req.kind === 'situation' && req.seedShared ? Math.floor(Math.random() * 4294967296) : -1;
    let any = false;
    for (let k = 0; k < llmFrameCount(req); k++) {
      const p = llmFreePayload(req, k);
      if (!p.prompt.trim()) continue;
      try {
        last = await api.post('/api/generate-free', {
          ...p, prompt: p.prompt.trim(), count: n,
          batchSize: parseInt($('frBatch').value, 10) || 1,
          steps: parseInt($('frSteps').value, 10) || settings.generation.steps,
          seed, hiresFix: $('frHires').checked, spectrum: $('frSpectrum').checked,
          faceFix: $('frFaceFix').checked, handFix: $('frHandFix').checked,
          model: $('frModel').value,
        });
      } catch (e) { err = errText(e); break outer; }
      images += n; any = true;
    }
    if (any) queued++;
  }
  if (queued) {
    $('frStatus').textContent = `キューに追加しました（待機 ${last.queued} 件 / 合計 ${last.total} 枚）`;
    status(`LLM の結果 ${queued} 件（${images} 枚）をフリー生成キューに追加しました。結果はフリー / ギャラリーで確認`);
    frPollProgress();
  }
  if (err) alert(`生成の投入に失敗しました（${queued}/${reqs.length} 件は投入済み）: ${err}`);
  else if (!queued) alert('プロンプトが空です');
}

async function llmAction(act, req, el) {
  if (act === 'send') return sendLlmRequest(req);
  if (act === 'del') {
    if (req.result && req.status !== 'registered' && !confirm('未登録の結果があります。この依頼を削除しますか？')) return;
    if (!req.result && !confirm('この依頼を削除しますか？')) return;
    const idx = llmVisibleRows().indexOf(req);
    llmDeletedIds.add(req.id);
    llmRequests = llmRequests.filter(r => r !== req); persistLlmRequests();
    const rest = llmVisibleRows();   // 削除した位置の次 (無ければ前) を選ぶ
    llmSel[req.kind] = (rest[idx] || rest[idx - 1])?.id || '';
    renderLlmTab(); return;
  }
  if (act === 'dup') {
    const x = Object.assign(newLlmRequest(req.kind), { input: { ...req.input }, systemId: req.systemId || '',
      genCount: req.genCount, seedShared: req.seedShared, autoGen: req.autoGen, batchN: req.batchN });
    llmAddRequest(x); renderLlmTab(); return;
  }
  if (act === 'open') return llmOpenRegistered(req);
  if (act === 'saveinstr') return llmSaveInstr(req.kind, req.input);
  if (act === 'gen') {
    collectLlmResult(el, req);
    req.genCount = clampInt(el.querySelector('[data-gen-count]').value, 50); persistLlmRequests();
    const total = llmImageCount(req);
    if (total > 10 && !confirm(`${llmFrameCount(req)} コマ × ${clampInt(req.genCount, 50)} 枚 = 計 ${total} 枚をフリー生成キューに積みます。よろしいですか？`)) return;
    return llmQueueGen([req]);
  }
  if (act === 'free') {
    collectLlmResult(el, req);
    llmApplyToFree(req);
    document.querySelector('.tabs button[data-tab="free"]').click();
    status('LLM の結果をフリータブに反映しました');
    return;
  }
  if (act === 'register') { collectLlmResult(el, req); return registerLlmResult(req); }
}

// 送信。シチュは「案の数」N 回分を順番に LLM へ送り (2案目以降は一覧の直下に新しい依頼を作る)、
// ③ の「作成したら自動で生成」なら全案作り終えてからまとめて生成キューに積む。
// LLM → 画像生成 → LLM … と交互にするとモデルの載せ替えが毎回起きるため、LLM をまとめて先に回す
async function sendLlmRequest(req) {
  if (req.status === 'sending' || req.status === 'queued') return;
  const i = req.input;
  if (req.kind === 'character' && !i.name.trim()) { alert('キャラ名を入力してください'); return; }
  if (req.kind === 'outfit' && (!i.characterId || !i.text.trim())) { alert('対象キャラと服装の説明を入力してください'); return; }
  if (req.kind === 'situation' && !i.text.trim()) { alert('状況を入力してください'); return; }
  if (req.result && req.status !== 'registered' && !confirm('今の結果（編集した内容を含む）は上書きされます。作り直しますか？')) return;
  const n = req.kind === 'situation' ? clampInt(req.batchN, 20) : 1;
  const batch = [req];
  for (let k = 1; k < n; k++) {
    const x = Object.assign(newLlmRequest(req.kind), {
      input: { ...req.input }, systemId: req.systemId || '', genCount: req.genCount || 1, autoGen: !!req.autoGen, seedShared: !!req.seedShared, batchN: 1, status: 'queued' });
    llmRequests.splice(llmRequests.indexOf(batch[batch.length - 1]) + 1, 0, x);
    batch.push(x);
  }
  if (n > 1) { req.status = 'queued'; persistLlmRequests(); llmRefresh(req); }
  for (const x of batch) {
    if (!llmRequests.includes(x)) continue;   // 待機中に行を消された
    await llmFetchInto(x);
  }
  if (req.kind === 'situation' && req.autoGen) {
    const ok = batch.filter(x => llmRequests.includes(x) && x.status === 'done' && x.result && !x.error);
    if (ok.length) await llmQueueGen(ok);
  }
}
async function llmFetchInto(req) {
  req.status = 'sending'; req.error = '';
  llmRefresh(req);
  try {
    const sys = llmFindSystem(req.systemId);
    const res = await api.post('/api/llm/generate', { kind: req.kind, mode: req.mode || 'create', input: req.input, provider: llmProvider(),
      model: $('llmModel').value || undefined, system: sys ? { id: sys.id, name: sys.name, text: sys.text } : undefined });
    Object.assign(req, { result: res.draft, warnings: res.warnings || [], raw: res.raw || '', model: res.model || '', status: 'done', registeredId: '',
      usedSystem: sys ? sys.name : '' });
    if (req.kind === 'situation') uniqLlmSituId(req);
  } catch (e) {
    req.status = req.result ? 'done' : 'error';
    req.error = errText(e);
  }
  persistLlmRequests();
  llmRefresh(req);
  // 送信した指示はサーバーが履歴に残すので読み直す
  await loadLlmHistory(); refreshLlmRowSelects();
  if ($('llmSettingsView').style.display !== 'none') renderLpHistory();
}
// サーバーは登録済みシチュとしか id の重複を見ないので、未登録の下書き同士の重複をここで避ける
function uniqLlmSituId(req) {
  const r = req.result; if (!r || !r.id) return;
  const taken = new Set([...situations.map(s => s.id),
    ...llmRequests.filter(x => x !== req && x.kind === 'situation' && x.result && x.status !== 'registered').map(x => x.result.id)]);
  if (!taken.has(r.id)) return;
  let k = 2;
  while (taken.has(`${r.id}_${k}`)) k++;
  r.id = `${r.id}_${k}`;
}

async function registerLlmResult(req) {
  const r = req.result;
  try {
    if (req.kind === 'character') {
      if (!slugOk(r.id)) { alert('id は半角英小文字・数字・_ で入力してください'); return; }
      if (characters.some(c => c.id === r.id)) { alert(`キャラ id「${r.id}」は既にあります。id を変えてください`); return; }
      const c = { id: r.id, name: r.name, series: r.series, base: r.base, description: r.description,
        outfits: { ...r.outfits }, outfitNotes: { ...(r.outfitNotes || {}) }, notes: '', source: llmSource(req) };
      characters.push(c);
      await api.put('/api/data/characters', { characters });
      renderCharList();
    } else if (req.kind === 'outfit') {
      const c = characters.find(x => x.id === req.input.characterId);
      if (!c) { alert('対象キャラが見つかりません'); return; }
      if (!slugOk(r.key)) { alert('key は半角英小文字・数字・_ で入力してください'); return; }
      if (r.key in (c.outfits || {}) && !confirm(`「${c.name || c.id}」の服装「${r.key}」を上書きしますか？`)) return;
      c.outfits = { ...(c.outfits || {}), [r.key]: r.tags };
      c.outfitNotes = { ...(c.outfitNotes || {}), [r.key]: r.note || '' };
      await api.put('/api/data/characters', { characters });
      if (curChar === c) renderCharDetail();
      renderCharList();
    } else {
      if (!slugOk(r.id)) { alert('id は半角英小文字・数字・_ で入力してください'); return; }
      if (situations.some(s => s.id === r.id)) { alert(`シチュエーション id「${r.id}」は既にあります。id を変えてください`); return; }
      situations.push({ ...situFromLlm(req), source: llmSource(req) });
      if (!(await persistSituations())) { situations.pop(); return; }
      renderSituList(); refreshStepTagFilter();
    }
  } catch (e) { alert('登録に失敗しました: ' + errText(e)); return; }
  req.status = 'registered';
  req.registeredId = req.kind === 'outfit' ? `${req.input.characterId}.${r.key}` : r.id;
  persistLlmRequests(); llmRefresh(req);
  status(`${LLM_KIND_LABEL[req.kind]}「${req.registeredId}」を登録しました`);
}

function llmOpenRegistered(req) {
  if (req.kind === 'situation') {
    const s = situations.find(x => x.id === req.registeredId);
    if (!s) { alert('登録先が見つかりません（削除・改名された可能性があります）'); return; }
    curSitu = s; document.querySelector('.tabs button[data-tab="situations"]').click();
  } else {
    const id = req.kind === 'outfit' ? req.input.characterId : req.registeredId;
    const c = characters.find(x => x.id === id);
    if (!c) { alert('登録先が見つかりません（削除・改名された可能性があります）'); return; }
    curChar = c; document.querySelector('.tabs button[data-tab="characters"]').click();
  }
}
