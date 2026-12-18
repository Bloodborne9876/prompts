'use strict';
// ============================================================
// LLM作成タブ
// 自然文の依頼 → /api/llm/generate → 下書き (編集可) → 登録 で data/*.json に追加する。
// 画面: 上 = 作る種類 (kind: situation / character / outfit) の切替、左 = その種類の依頼一覧、
//       右 = 選んだ依頼の「① 依頼する → ② 結果を直す → ③ 使う (登録・画像生成)」。
// ルール (システムプロンプト)・登録した指示・送信履歴・接続先は「⚙ ルール・指示・接続」の別画面。
// 依頼は llm_requests.json に保存され、再読込しても残る (新しいものが先頭)。
// ============================================================
const escHtml = s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const LLM_KIND_LABEL = { character: 'キャラ', outfit: '服装', situation: 'シチュエーション' };
let llmChecked = false;
let llmSaveTimer = null;

// api.* が投げる Error のメッセージから FastAPI の detail を取り出す
function errText(e) {
  try { const j = JSON.parse(e.message); if (j && j.detail) return typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail); } catch { }
  return e.message;
}
// 依頼行はサーバー側 (MCP の POST /api/llm/requests) でも先頭に増える。丸ごと保存で消さないよう、
// 保存前とタブ表示時にサーバーにだけある行 (この画面で消したものは除く) を先頭に取り込む
const llmDeletedIds = new Set();
async function pullLlmRequests() {
  const srv = (await api.get('/api/data/llm_requests')).requests || [];
  const have = new Set(llmRequests.map(r => r.id));
  const add = srv.filter(r => r.id && !have.has(r.id) && !llmDeletedIds.has(r.id));
  if (add.length) llmRequests.unshift(...add);
  return add.length;
}
function persistLlmRequests() {
  clearTimeout(llmSaveTimer);
  llmSaveTimer = setTimeout(async () => {
    let added = 0;
    try { added = await pullLlmRequests(); } catch { }
    api.put('/api/data/llm_requests', { requests: llmRequests }).catch(e => status('llm_requests.json 保存エラー: ' + e.message));
    if (added && $('tab-llm')?.classList.contains('active')) renderLlmTab();
  }, 400);
}
// 送信先プロバイダ ('local' | 'openrouter')。チェックボックスが正、初期値は settings.llm.provider
const llmProvider = () => $('llmUseOpenRouter').checked ? 'openrouter' : 'local';
let llmConnOk = null;   // 接続確認の結果 (null = 未確認)
let llmDefaultModel = '';
function renderLlmBadge() {
  const prov = llmProvider() === 'openrouter' ? 'OpenRouter' : 'ローカル';
  const model = $('llmModel').value || llmDefaultModel || '既定のモデル';
  const b = $('llmConnBadge');
  b.textContent = `${llmConnOk === false ? '✕ 接続できません' : llmConnOk ? '●' : '○'} ${prov} · ${llmShort(model, 40)}`;
  b.style.color = llmConnOk === false ? 'var(--danger)' : llmConnOk ? 'var(--ok)' : '';
}
$('llmModel').addEventListener('change', renderLlmBadge);
$('llmUseOpenRouter').onchange = async () => {
  const prov = llmProvider();
  try { await updateSettingsOnDisk(s => { s.llm = { ...(s.llm || {}), provider: prov }; }); }
  catch (e) { status('settings.json 保存エラー: ' + errText(e)); }
  llmCheckConnection();
};
async function llmCheckConnection() {
  llmChecked = true;
  $('llmConn').textContent = '確認中…'; $('llmConn').className = 'hint'; $('llmConn').style.color = '';
  llmConnOk = null; llmDefaultModel = ''; renderLlmBadge();
  const prov = llmProvider();
  try {
    const res = await api.get('/api/llm/models?provider=' + prov);
    if (prov !== llmProvider()) return;  // 確認中に切り替えられた
    const sel = $('llmModel'), prev = sel.value;
    sel.innerHTML = `<option value="">（既定のモデル${res.model ? ': ' + escHtml(res.model) : ''}）</option>` +
      res.models.map(m => `<option value="${escHtml(m)}">${escHtml(m)}</option>`).join('');
    if (res.models.includes(prev)) sel.value = prev;
    const credit = res.limitRemaining != null ? ` / 残高 $${Number(res.limitRemaining).toFixed(2)}`
      : res.usage != null ? ` / 使用額 $${Number(res.usage).toFixed(2)}` : '';
    $('llmConn').textContent = `接続OK（${res.baseUrl} / モデル ${res.models.length} 件${credit}）`;
    $('llmConn').style.color = 'var(--ok)';
    llmConnOk = true; llmDefaultModel = res.model || (prov === 'local' ? res.models[0] || '' : '');
  } catch (e) {
    if (prov !== llmProvider()) return;
    $('llmConn').textContent = '接続できません: ' + errText(e);
    $('llmConn').style.color = 'var(--danger)';
    llmConnOk = false;
  }
  renderLlmBadge();
}
$('llmCheck').onclick = llmCheckConnection;

// ----- システムプロンプト / 指示の登録・送信履歴
// ルール (= システムプロンプト): llm_prompts.json の systems [{id, kind, name, text}]。① の「ルール」で選ぶと、
//   本文を /api/llm/generate に送り data/llm/<kind>.md の "## system" の代わりに使う (未選択 = 標準)
// 指示: 依頼の入力のうち LLM_INSTR_FIELDS の欄。instructions [{id, kind, name, input}] に名前を付けて登録でき、
//   送信した指示はサーバーが llm_history.json に自動で残す。どちらも ① の「📚 前の指示を呼び出す」で入力欄に読み込む
// LLM_INSTR_FIELDS は app/llm/kinds.py の LLM_KINDS[kind]["instr"] と同じにすること
const LLM_INSTR_FIELDS = { character: ['series', 'name', 'text'], outfit: ['text'], situation: ['text', 'frames', 'category'] };
const llmInstrOf = (kind, input) => Object.fromEntries(LLM_INSTR_FIELDS[kind].map(k => [k, input?.[k] ?? (k === 'frames' ? 0 : '')]));
function llmInstrSummary(kind, instr) {
  const i = instr || {};
  let s = (kind === 'character' ? [i.series, i.name, i.text] : [i.text]).filter(Boolean).join(' / ');
  if (kind === 'situation') { if (+i.frames) s += ` ［${i.frames}コマ］`; if (i.category) s += ` ［${i.category}］`; }
  return s || '（空）';
}
const llmUid = prefix => prefix + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
const llmShort = (s, n) => { s = String(s || '').replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n) + '…' : s; };
let llmPromptsSaveTimer = null;
function persistLlmPrompts() {
  clearTimeout(llmPromptsSaveTimer);
  llmPromptsSaveTimer = setTimeout(() => {
    api.put('/api/data/llm_prompts', llmPrompts).catch(e => status('llm_prompts.json 保存エラー: ' + e.message));
  }, 400);
}
async function loadLlmHistory() {
  try { llmHistory = (await api.get('/api/data/llm_history')).history || []; } catch { llmHistory = []; }
}
function saveLlmHistory() {
  api.put('/api/data/llm_history', { history: llmHistory }).catch(e => status('llm_history.json 保存エラー: ' + e.message));
}
const llmSystemsOf = kind => llmPrompts.systems.filter(x => x.kind === kind);
const llmFindSystem = id => id ? llmPrompts.systems.find(x => x.id === id) || null : null;
const llmHistoryOf = kind => llmHistory.filter(h => h.kind === kind);
const llmTplHelpCache = {};
async function llmTemplateHelp(kind) {
  if (llmTplHelpCache[kind] == null) {
    try { llmTplHelpCache[kind] = (await api.get('/api/llm/template/' + kind)).help || ''; } catch { return ''; }
  }
  return llmTplHelpCache[kind];
}

// ① の選択欄
function llmSystemOptionsHtml(req) {
  const list = llmSystemsOf(req.kind);
  const cur = llmFindSystem(req.systemId);
  return `<option value="" ${!cur ? 'selected' : ''}>標準（${escHtml(req.kind)}.md）</option>` +
    list.map(x => `<option value="${escHtml(x.id)}" ${x === cur ? 'selected' : ''}>${escHtml(x.name || '(無名)')}</option>`).join('');
}
function llmInstrOptionsHtml(kind) {
  const saved = llmPrompts.instructions.filter(x => x.kind === kind);
  const hist = llmHistoryOf(kind).slice(0, 40);
  return '<option value="">📚 前の指示を呼び出す…</option>' +
    (saved.length ? `<optgroup label="登録した指示">${saved.map(x => `<option value="s:${escHtml(x.id)}">${escHtml(llmShort(x.name, 30))} ― ${escHtml(llmShort(llmInstrSummary(kind, x.input), 50))}</option>`).join('')}</optgroup>` : '') +
    (hist.length ? `<optgroup label="送信履歴（新しい順）">${hist.map(h => `<option value="h:${escHtml(h.at)}">${escHtml(h.at.slice(5, 16).replace('T', ' '))} ${escHtml(llmShort(llmInstrSummary(kind, h.input), 70))}</option>`).join('')}</optgroup>` : '');
}
// ルール・指示が増減したときに ① の選択欄だけ作り直す (編集中の欄はそのまま)
function refreshLlmRowSelects() {
  const req = llmSelected(); if (!req) return;
  const s = $('llmDetail').querySelector('[data-sys]'); if (s) s.innerHTML = llmSystemOptionsHtml(req);
  const i = $('llmDetail').querySelector('[data-instr]'); if (i) i.innerHTML = llmInstrOptionsHtml(req.kind);
}
// 呼び出した指示を ① の入力欄に入れる (キャラ・服装の選択はそのまま)
function llmApplyInstr(req, value) {
  const instr = value.startsWith('s:') ? llmPrompts.instructions.find(x => x.id === value.slice(2))?.input
    : llmHistory.find(h => h.kind === req.kind && h.at === value.slice(2))?.input;
  if (!instr) return false;
  const next = llmInstrOf(req.kind, instr);
  const cur = llmInstrOf(req.kind, req.input);
  const dirty = LLM_INSTR_FIELDS[req.kind].some(k => String(cur[k] || '').trim() && String(cur[k]) !== String(next[k]));
  if (dirty && !confirm('今の入力欄を、呼び出した指示で書き換えますか？')) return false;
  Object.assign(req.input, next);
  persistLlmRequests();
  return true;
}
function llmSaveInstr(kind, input) {
  const instr = llmInstrOf(kind, input);
  if (!LLM_INSTR_FIELDS[kind].some(k => k !== 'frames' && k !== 'category' && String(instr[k] || '').trim())) { alert('指示が空です'); return; }
  const same = llmPrompts.instructions.find(x => x.kind === kind && JSON.stringify(llmInstrOf(kind, x.input)) === JSON.stringify(instr));
  if (same) { alert(`同じ指示が「${same.name}」として登録済みです`); return; }
  const def = llmShort(kind === 'character' ? [instr.series, instr.name].filter(Boolean).join(' ') || instr.text : instr.text, 24);
  const name = prompt('指示の名前', def);
  if (name === null) return;
  llmPrompts.instructions.push({ id: llmUid('i_'), kind, name: name.trim() || def, input: instr, updatedAt: new Date().toISOString() });
  persistLlmPrompts(); refreshLlmRowSelects(); renderLlmPromptMgr();
  status(`指示「${name.trim() || def}」を登録しました`);
}

// 「⚙ ルール・指示・接続」画面
const lpSelSys = {};   // 種類 → 編集中のルール id
function renderLlmPromptMgr() {
  const kind = $('lpKind').value;
  const list = llmSystemsOf(kind);
  if (!list.some(x => x.id === lpSelSys[kind])) lpSelSys[kind] = list[0]?.id || '';
  $('lpSys').innerHTML = list.length
    ? list.map(x => `<option value="${escHtml(x.id)}" ${x.id === lpSelSys[kind] ? 'selected' : ''}>${escHtml(x.name || '(無名)')}</option>`).join('')
    : '<option value="">（未登録。いまは標準ルールだけ。「＋ 新規」で作成）</option>';
  $('lpSysDup').disabled = $('lpSysDel').disabled = !list.length;
  const cur = llmFindSystem(lpSelSys[kind]);
  $('lpSysEdit').innerHTML = cur ? `
    <div class="row">
      <div style="flex:0 0 320px"><label>名前</label><input type="text" id="lpSysName" value="${escHtml(cur.name)}"></div>
      <div class="hint" style="flex:1">① の「ルール」でこれを選ぶと、標準（<code>data/llm/${escHtml(kind)}.md</code> の <code>## system</code>）の代わりに送られます。標準を丸ごと置き換えるので、出力項目の説明は消さずに決まり事を書き足すのがおすすめ。<code>{{変数}}</code> も置換され、末尾には JSON 出力の固定規則が自動で付きます</div>
    </div>
    <label>本文</label>
    <textarea id="lpSysText" rows="14" spellcheck="false">${escHtml(cur.text)}</textarea>
    <pre class="hint" id="lpSysHelp" style="white-space:pre-wrap;margin:2px 0 0"></pre>` : '';
  if (cur) {
    const touch = () => { cur.updatedAt = new Date().toISOString(); persistLlmPrompts(); };
    $('lpSysName').oninput = e => { cur.name = e.target.value; touch(); };
    $('lpSysName').onchange = () => { renderLlmPromptMgr(); refreshLlmRowSelects(); };
    $('lpSysText').oninput = e => { cur.text = e.target.value; touch(); };
    llmTemplateHelp(kind).then(h => { if ($('lpSysHelp')) $('lpSysHelp').textContent = h; });
  }
  // 登録した指示 (名前と本文 text はここで直せる)
  const instrs = llmPrompts.instructions.filter(x => x.kind === kind);
  $('lpInstrList').innerHTML = instrs.length ? instrs.map(x => {
    const extra = llmInstrSummary(kind, { ...x.input, text: '' });
    return `<div class="lp-item" data-id="${escHtml(x.id)}">
      <input type="text" data-lp-iname value="${escHtml(x.name)}" style="flex:0 0 200px" title="名前">
      <div style="flex:1">${extra !== '（空）' ? `<div class="hint">${escHtml(extra)}</div>` : ''}<textarea data-lp-itext rows="2" style="font-size:12px">${escHtml(x.input?.text || '')}</textarea></div>
      <button class="danger" data-lp-idel title="削除">✕</button>
    </div>`;
  }).join('') : '<div class="hint">（① の「💾 この指示を登録」か、下の履歴の「💾 登録」で追加）</div>';
  $('lpInstrList').querySelectorAll('.lp-item').forEach(row => {
    const x = llmPrompts.instructions.find(i => i.id === row.dataset.id);
    const touch = () => { x.updatedAt = new Date().toISOString(); persistLlmPrompts(); };
    row.querySelector('[data-lp-iname]').oninput = e => { x.name = e.target.value; touch(); };
    row.querySelector('[data-lp-iname]').onchange = refreshLlmRowSelects;
    row.querySelector('[data-lp-itext]').oninput = e => { x.input = { ...x.input, text: e.target.value }; touch(); };
    row.querySelector('[data-lp-itext]').onchange = refreshLlmRowSelects;
    row.querySelector('[data-lp-idel]').onclick = () => {
      if (!confirm(`指示「${x.name}」を削除しますか？`)) return;
      llmPrompts.instructions = llmPrompts.instructions.filter(i => i !== x);
      persistLlmPrompts(); renderLlmPromptMgr(); refreshLlmRowSelects();
    };
  });
  renderLpHistory();
}
// 送信履歴 (送信のたびに読み直すので、編集中の欄を巻き込まないよう単独で描き直せるようにしておく)
function renderLpHistory() {
  const kind = $('lpKind').value;
  const hist = llmHistoryOf(kind);
  $('lpHistList').innerHTML = hist.length ? hist.map(h => `<div class="lp-item" data-at="${escHtml(h.at)}">
      <span class="lp-meta">${escHtml(h.at.slice(0, 16).replace('T', ' '))}<br>📜 ${escHtml(h.systemName || '標準')}${h.model ? '<br>' + escHtml(llmShort(h.model, 28)) : ''}</span>
      <div class="lp-text">${escHtml(llmInstrSummary(kind, h.input))}</div>
      <button class="ghost" data-lp-hsave title="名前を付けて「登録した指示」に追加">💾 登録</button>
      <button class="danger" data-lp-hdel title="この履歴を削除">✕</button>
    </div>`).join('') : '<div class="hint">（まだ送信していません）</div>';
  $('lpHistList').querySelectorAll('.lp-item').forEach(row => {
    const h = hist.find(x => x.at === row.dataset.at);
    row.querySelector('[data-lp-hsave]').onclick = () => llmSaveInstr(kind, h.input);
    row.querySelector('[data-lp-hdel]').onclick = () => {
      llmHistory = llmHistory.filter(x => x !== h); saveLlmHistory(); renderLpHistory(); refreshLlmRowSelects();
    };
  });
}
// 覚えたタグの直し方 (data/tag_fixes.json。サーバーが書く)
async function renderLpFixes() {
  const box = $('lpFixList');
  let fixes;
  try { fixes = (await api.get('/api/tags/fixes')).fixes || {}; }
  catch (e) { box.innerHTML = `<div class="hint">読めませんでした: ${escHtml(errText(e))}</div>`; return; }
  const items = Object.entries(fixes).sort((a, b) => (b[1].count || 0) - (a[1].count || 0) || String(b[1].at).localeCompare(String(a[1].at)));
  box.innerHTML = items.length ? items.map(([tag, f], i) => `<div class="lp-item" data-fix="${i}">
      <span class="lp-meta">${escHtml(String(f.at || '').slice(0, 16).replace('T', ' '))}<br>${f.count || 1} 回</span>
      <div class="lp-text">${escHtml(tag)} → ${f.to.length ? escHtml(f.to.join(', ')) : '<span class="hint">（消す）</span>'}</div>
      <button class="danger" data-fix-del title="この直し方を忘れる">✕</button>
    </div>`).join('') : '<div class="hint">（まだありません）</div>';
  box.querySelectorAll('[data-fix]').forEach(row => {
    row.querySelector('[data-fix-del]').onclick = async () => {
      try { await api.post('/api/tags/fixes', { tag: items[+row.dataset.fix][0], to: null }); }
      catch (e) { alert('消せませんでした: ' + errText(e)); }
      renderLpFixes();
    };
  });
}
$('lpKind').onchange = renderLlmPromptMgr;
$('lpSys').onchange = () => { lpSelSys[$('lpKind').value] = $('lpSys').value; renderLlmPromptMgr(); };
$('lpSysNew').onclick = async () => {
  const kind = $('lpKind').value;
  let text = '';
  try { text = (await api.get('/api/llm/template/' + kind)).sections?.system || ''; }
  catch (e) { if (!confirm('標準ルールを読めませんでした（' + errText(e) + '）。空の本文で作りますか？')) return; }
  const x = { id: llmUid('s_'), kind, name: `${LLM_KIND_LABEL[kind]}用ルール ${llmSystemsOf(kind).length + 1}`, text, updatedAt: new Date().toISOString() };
  llmPrompts.systems.push(x); lpSelSys[kind] = x.id;
  persistLlmPrompts(); renderLlmPromptMgr(); refreshLlmRowSelects();
  $('lpSysName')?.select();
};
$('lpSysDup').onclick = () => {
  const kind = $('lpKind').value, cur = llmFindSystem(lpSelSys[kind]); if (!cur) return;
  const x = { ...cur, id: llmUid('s_'), name: cur.name + ' のコピー', updatedAt: new Date().toISOString() };
  llmPrompts.systems.splice(llmPrompts.systems.indexOf(cur) + 1, 0, x); lpSelSys[kind] = x.id;
  persistLlmPrompts(); renderLlmPromptMgr(); refreshLlmRowSelects();
};
$('lpSysDel').onclick = () => {
  const kind = $('lpKind').value, cur = llmFindSystem(lpSelSys[kind]); if (!cur) return;
  const used = llmRequests.filter(r => r.systemId === cur.id).length;
  if (!confirm(`ルール「${cur.name}」を削除しますか？` + (used ? `\n（これを選んでいる依頼 ${used} 件は標準ルールに戻ります）` : ''))) return;
  llmPrompts.systems = llmPrompts.systems.filter(x => x !== cur);
  persistLlmPrompts(); renderLlmPromptMgr(); refreshLlmRowSelects();
};
$('lpHistClear').onclick = () => {
  const kind = $('lpKind').value, n = llmHistoryOf(kind).length;
  if (!n || !confirm(`${LLM_KIND_LABEL[kind]}の送信履歴 ${n} 件をすべて削除しますか？`)) return;
  llmHistory = llmHistory.filter(h => h.kind !== kind); saveLlmHistory(); renderLpHistory(); refreshLlmRowSelects();
};

function newLlmRequest(kind) {
  const charId = curChar?.id || characters[0]?.id || '';
  return {
    id: 'r_' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6), kind, mode: 'create',
    input: { text: '', series: '', name: '', characterId: kind === 'character' ? '' : charId, outfit: 'normal', category: '', frames: 0 },
    status: 'idle', result: null, warnings: [], raw: '', model: '', error: '', registeredId: '',
    systemId: llmRequests.find(r => r.kind === kind)?.systemId || '',   // 同じ種類の最新の依頼に合わせる
    createdAt: new Date().toISOString(),
  };
}

const LLM_STATE_LABEL = { idle: '未作成', queued: '作成待ち', sending: '作成中…', done: '未登録', error: 'エラー', registered: '登録済み' };
const LLM_KIND_INTRO = {
  situation: 'キャラ・服装・状況の説明から、シチュエーション（base / variations / 既定の表情・サイズ）を作ります。連続コマにも対応。',
  character: '作品名とキャラ名から、外見タグ・服装パターン・説明を作ります。',
  outfit: '登録済みキャラに足す服装パターン（キー・タグ・メモ）を作ります。',
};
let llmKind = 'situation';   // 上部で選んでいる「作る種類」
const llmSel = {};           // 種類 → 選択中の依頼 id
let llmPreviewOpen = false;  // ② のプロンプトプレビューを開いておくか

const llmSelected = () => llmRequests.find(r => r.kind === llmKind && r.id === llmSel[llmKind]) || null;
// 一覧に出す依頼 (登録済みを隠していても、選択中のものは出す)
function llmVisibleRows() {
  const hide = $('llmHideRegistered').checked;
  return llmRequests.filter(r => r.kind === llmKind && (!hide || r.status !== 'registered' || r.id === llmSel[llmKind]));
}
const llmCharName = id => { const c = characters.find(x => x.id === id); return c ? (c.name || c.id) : ''; };
function llmRowTitle(req) {
  const r = req.result, i = req.input;
  if (req.kind === 'character') return r?.name || [i.series, i.name].filter(Boolean).join(' ') || '（未入力）';
  if (req.kind === 'outfit') return r?.note || llmShort(i.text, 40) || '（未入力）';
  return r?.name || llmShort(i.text, 40) || '（未入力）';
}
function llmRowSub(req) {
  const i = req.input, r = req.result;
  if (req.kind === 'character') return r?.id || '';
  if (req.kind === 'outfit') return [llmCharName(i.characterId), r?.key].filter(Boolean).join(' · ');
  const frames = r ? (r.variations || []).length : +i.frames;
  return [llmCharName(i.characterId), frames ? `${frames}コマ` : ''].filter(Boolean).join(' · ');
}
function renderLlmList() {
  const rows = llmVisibleRows();
  if (!rows.some(r => r.id === llmSel[llmKind])) llmSel[llmKind] = rows[0]?.id || '';
  $('llmList').innerHTML = rows.length ? rows.map(r => `
    <div class="llm-li ${r.id === llmSel[llmKind] ? 'sel' : ''}" data-req="${escHtml(r.id)}">
      <span class="llm-li-title">${escHtml(llmRowTitle(r))}</span>
      <span class="llm-li-sub"><span class="llm-state ${escHtml(r.status)}">${LLM_STATE_LABEL[r.status] || escHtml(r.status)}</span>${escHtml(llmRowSub(r))}</span>
    </div>`).join('') : '<div class="hint" style="cursor:default">（まだ依頼がありません）</div>';
  $('llmList').querySelectorAll('.llm-li').forEach(el => el.onclick = () => {
    if (llmSel[llmKind] === el.dataset.req) return;
    llmSel[llmKind] = el.dataset.req; renderLlmList(); renderLlmDetail();
  });
  $('llmGenAll').style.display = llmKind === 'situation' ? '' : 'none';
}
function renderLlmTab() {
  document.querySelectorAll('[data-llm-kind]').forEach(b => b.classList.toggle('sel', !llmChatMode && b.dataset.llmKind === llmKind));
  $('llmChatBtn').classList.toggle('sel', llmChatMode);
  renderLlmList(); renderLlmDetail(); renderLlmBadge();
  if (llmChatMode) renderLlmChat();
}
// 1件の状態が変わったとき: 一覧を更新し、それを表示中なら右側も描き直す
function llmRefresh(req) {
  renderLlmList();
  if (req && req.kind === llmKind && req.id === llmSel[llmKind]) renderLlmDetail();
}
function llmAddRequest(req, afterReq) {
  if (afterReq && llmRequests.includes(afterReq)) llmRequests.splice(llmRequests.indexOf(afterReq) + 1, 0, req);
  else llmRequests.unshift(req);
  llmSel[req.kind] = req.id; persistLlmRequests();
}
// 新しい依頼: 選択中の依頼のキャラ・服装・ルール・生成設定を引き継ぐ
function llmNewRequest() {
  toggleLlmSettings(false);
  const base = llmSelected(), req = newLlmRequest(llmKind);
  if (base) {
    if (llmKind !== 'character') Object.assign(req.input, { characterId: base.input.characterId, outfit: base.input.outfit });
    Object.assign(req, { systemId: base.systemId || '', genCount: base.genCount, seedShared: base.seedShared, autoGen: base.autoGen });
  }
  llmAddRequest(req);
  renderLlmTab();
  ($('llmDetail').querySelector('textarea[data-in]') || $('llmDetail').querySelector('input[type=text][data-in]'))?.focus();
}
$('llmNew').onclick = llmNewRequest;
$('llmHideRegistered').onchange = () => { renderLlmList(); renderLlmDetail(); };
document.querySelectorAll('[data-llm-kind]').forEach(b => b.onclick = () => { llmKind = b.dataset.llmKind; llmChatMode = false; toggleLlmSettings(false); renderLlmTab(); });
$('llmChatBtn').onclick = () => { llmChatMode = true; toggleLlmSettings(false); renderLlmTab(); $('lcInput').focus(); };
// 「⚙ ルール・指示・接続」画面の開閉 (閉じると依頼画面かチャット画面に戻る)
function toggleLlmSettings(on) {
  $('llmMain').style.display = on || llmChatMode ? 'none' : '';
  $('llmChatView').style.display = !on && llmChatMode ? '' : 'none';
  $('llmSettingsView').style.display = on ? '' : 'none';
  if (on) { $('lpKind').value = llmKind; renderLlmPromptMgr(); renderLpFixes(); }
  else if (llmChatMode) renderLlmChat();
  else renderLlmDetail();   // ルールの増減を ① に反映
}
$('llmSettingsBtn').onclick = () => toggleLlmSettings($('llmSettingsView').style.display === 'none');
$('llmConnBadge').onclick = () => toggleLlmSettings(true);
$('llmSettingsBack').onclick = () => toggleLlmSettings(false);
