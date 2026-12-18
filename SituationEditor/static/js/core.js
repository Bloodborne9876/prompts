'use strict';
// ===== 状態 =====
let settings = null, characters = [], situations = [], faces = [], styles = [];
let llmRequests = [];        // llm_requests.json: LLM作成タブの依頼行
let llmPrompts = { systems: [], instructions: [] };   // llm_prompts.json: 登録したシステムプロンプト / 指示
let llmHistory = [];         // llm_history.json: 送信した指示の履歴 (サーバーが追記、新しい順)
let llmChats = [];           // llm_chats.json: 💬 チャットの会話 [{id, title, system, messages[{role, content, think?, model?, error?}], updatedAt}] (最近使った順)
let tagPrompts = {}, tagNegatives = {};   // situations.json 付随: タグ共通の追加プロンプト/ネガティブ
let recipes = {};            // name(拡張子なし) -> object
let curRecipeName = null;
let curSitu = null, curChar = null, selStepIdx = -1;
let expandedSteps = new Set();   // 行指定パネルを開いている step の index

const $ = id => document.getElementById(id);
const status = msg => { $('status').textContent = msg; };

// ===== サーバーIO =====
const api = {
  get: async p => { const r = await fetch(p); if (!r.ok) throw new Error((await r.text()).slice(0, 300)); return r.json(); },
  text: async (p, body) => { const r = await fetch(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); if (!r.ok) throw new Error((await r.text()).slice(0, 300)); return r.text(); },
  put: async (p, body) => { const r = await fetch(p, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); if (!r.ok) throw new Error((await r.text()).slice(0, 300)); },
  post: async (p, body) => { const r = await fetch(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) }); if (!r.ok) throw new Error((await r.text()).slice(0, 300)); return r.json(); },
  del: async p => { await fetch(p, { method: 'DELETE' }); }
};

async function loadAll() {
  settings = await api.get('/api/data/settings');
  characters = (await api.get('/api/data/characters')).characters;
  { const situData = await api.get('/api/data/situations'); situations = situData.situations; tagPrompts = situData.tagPrompts || {}; tagNegatives = situData.tagNegatives || {}; }
  faces = (await api.get('/api/data/faces')).faces;
  try { styles = (await api.get('/api/data/styles')).styles || []; } catch { styles = []; }
  try { llmRequests = (await api.get('/api/data/llm_requests')).requests || []; } catch { llmRequests = []; }
  try { llmChats = (await api.get('/api/data/llm_chats')).chats || []; } catch { llmChats = []; }
  try { const lp = await api.get('/api/data/llm_prompts'); llmPrompts = { systems: lp.systems || [], instructions: lp.instructions || [] }; } catch { }
  await loadLlmHistory();
  $('llmUseOpenRouter').checked = (settings.llm || {}).provider === 'openrouter';
  llmRequests.forEach(r => { if (r.status === 'sending' || r.status === 'queued') r.status = r.result ? 'done' : 'idle'; });   // 送信途中で閉じた行
  recipes = await api.get('/api/recipes');
  $('welcome').style.display = 'none';
  status(`読込完了: キャラ ${characters.length} / シチュエーション ${situations.length} / 表情 ${faces.length} / レシピ ${Object.keys(recipes).length}`);
  initAll();
}

// ===== タブ =====
document.querySelectorAll('.tabs button').forEach(b => b.onclick = async () => {
  document.querySelectorAll('.tabs button').forEach(x => x.classList.toggle('active', x === b));
  document.querySelectorAll('main').forEach(m => m.classList.toggle('active', m.id === 'tab-' + b.dataset.tab));
  if (!settings) return;   // 初回読込中
  // タブを開くたびに、他タブでの編集（他タブのオブジェクトはメモリ上で共有されている）を反映し直す。
  // これによりページの再読込 (F5) なしで最新状態が見える。
  // 設定タブだけは外部エディタでの変更を上書きしないよう、ディスクの最新を読み直す。
  if (b.dataset.tab === 'gallery') { loadGallery(); }
  else if (b.dataset.tab === 'settings') {
    try {
      settings = await api.get('/api/data/settings');
      $('setJson').value = JSON.stringify(settings, null, 2);
      $('setHint').textContent = 'ディスクから再読込しました';
      renderGlobalLoraBadge();
      $('setHint').className = 'hint';
      renderSituList(); refreshRecipeTab(); refreshNegPresetSelects(); loadModels();   // テンプレ・backend の変更を反映
    } catch (e) { $('setHint').textContent = '再読込エラー: ' + e.message; $('setHint').className = 'hint error'; }
  }
  else if (b.dataset.tab === 'situations') { renderSituList(); if (curSitu) renderSituDetail(); if ($('sTagPromptPanel').style.display !== 'none') renderTagPromptPanel(); }
  else if (b.dataset.tab === 'characters') { renderCharList(); if (curChar) renderCharDetail(); }
  else if (b.dataset.tab === 'faces') { renderFaceList(); if (curFace) renderFaceDetail(); }
  else if (b.dataset.tab === 'recipes') { refreshRecipeTab(); }
  else if (b.dataset.tab === 'llm') {
    renderLlmTab(); if (!llmChecked) llmCheckConnection();
    pullLlmRequests().then(n => { if (n) renderLlmTab(); }).catch(() => { });
  }
});

function initAll() {
  renderSituList(); renderFaceList(); renderCharList(); initRecipeTab(); initFreeTab(); renderLlmTab();
  $('setJson').value = JSON.stringify(settings, null, 2);
  renderGlobalLoraBadge();
}

// 表情select用の選択肢 (既定/なし + 表情一覧)
function faceOptions(selected, withInherit) {
  let html = withInherit ? `<option value="inherit" ${(!selected || selected === 'inherit') ? 'selected' : ''}>既定</option>` : '';
  html += `<option value="none" ${selected === 'none' ? 'selected' : ''}>なし</option>`;
  html += faces.map(f => `<option value="${f.id}" ${f.id === selected ? 'selected' : ''}>${f.name}</option>`).join('');
  return html;
}

// ===== 共通ヘルパ =====
const joinTags = (...parts) => parts.filter(p => p && p.trim()).join(', ');
// situ.tags[] のうち tagPrompts に登録があるものを連結した共通プロンプトを返す (app/recipes.py の resolve_jobs と同一仕様)
function tagCommonPrompt(situ, dict) {
  return joinTags(...(situ.tags || []).map(t => dict[t] || ''));
}
function composePrompt(char, outfitKey, situ, variation, faceTags, clothesTag) {
  const outfit = char ? (char.outfits[outfitKey] ?? '') : '(キャラ未選択)';
  const sep = settings.useBreak ? '\nBREAK\n' : '\n';   // app/recipes.py の resolve_jobs と同一仕様
  return [
    settings.qualityHeader,
    joinTags(char ? char.base : '(キャラ未選択)', outfit, clothesTag || ''),
    joinTags(faceTags || '', tagCommonPrompt(situ, tagPrompts), situ.base, variation, settings.commonTail)
  ].filter(b => b && b.trim()).join(sep);
}
// ===== 服装状態 (settings.clothesStateTags で自由にキーを追加できる) =====
// settings.clothesStateTags は { キー: { label: "ComboBoxの表示名", tag: "追加する実タグ" } } の形式。
// 後方互換: 値が文字列だけの場合は tag として扱い、label はキー名をそのまま使う
// (例) "wet": { "label": "💧 濡れ", "tag": "wet clothes" }
function clothesStateEntry(key) {
  if (!key) return null;
  const raw = settings.clothesStateTags && settings.clothesStateTags[key];
  if (raw == null) return null;
  if (typeof raw === 'string') return { label: key, tag: raw };
  return { label: raw.label || key, tag: raw.tag || '' };
}
// 服装状態キー → ComboBox表示ラベル（キーなし/未知のキーにも対応）
function clothesStateLabel(state) {
  if (!state) return '⬜ 通常（タグ追加なし）';
  const e = clothesStateEntry(state);
  return e ? e.label : `⚠ 未設定のキー: ${state}`;
}
// state キー → 服装ブロックに追加するタグ文字列。内容は設定タブの settings.clothesStateTags で編集可能
function clothesStateTagText(state) {
  const e = clothesStateEntry(state);
  return e ? e.tag : '';
}
// settings.clothesStateTags の全キーを <option> 一覧に変換（selectedValueと一致するものにselected付与）
function clothesStateOptionsHtml(selectedValue) {
  return Object.keys(settings.clothesStateTags || {}).map(k => {
    const e = clothesStateEntry(k);
    return `<option value="${k}" title="${(e.tag || '').replace(/"/g, '&quot;')}" ${k === selectedValue ? 'selected' : ''}>${e.label}</option>`;
  }).join('');
}
// 服装状態の状態を解決 (app/recipes.py の resolve_jobs と同一仕様)
// variationClothes[行番号](行ごと上書き。'none'=タグなしに強制 / それ以外はキー名) > st.clothesState(stepの既定キー) > ''(タグなし)
function resolveClothesState(st, varIdx) {
  const override = st.variationClothes && st.variationClothes[varIdx];
  if (override) return override === 'none' ? '' : override;
  return st.clothesState || '';
}
// 解決した状態 → 服装ブロックに追加するタグ文字列 (app/recipes.py の resolve_jobs と同一仕様)
function resolveClothesTag(st, varIdx) {
  return clothesStateTagText(resolveClothesState(st, varIdx));
}
// step の表情を解決してタグ文字列を返す (app/recipes.py の resolve_jobs と同一仕様)
// variationFaces[行番号](行ごと上書き) > st.face(stepごと上書き) > situ.defaultFace
function resolveFaceKey(st, situ, varIdx) {
  const override = st.variationFaces && st.variationFaces[varIdx];
  if (override) return override;
  const stepForced = (st.face && st.face !== 'inherit') ? st.face : null;
  return stepForced || situ.defaultFace || 'none';
}
function resolveFaceTags(st, situ, varIdx) {
  const key = resolveFaceKey(st, situ, varIdx || 0);
  if (key === 'none') return '';
  return faces.find(f => f.id === key)?.tags || '';
}
const slugOk = s => /^[a-z0-9_]+$/.test(s);
// シチュエーションのカテゴリ候補 (settings.situationCategories で編集。末尾が「どれにも当てはまらない」受け皿)
const categories = () => (settings.situationCategories && settings.situationCategories.length) ? settings.situationCategories : ['その他'];
const defaultCategory = () => categories()[categories().length - 1];
const categoryOf = s => { const c = s.category ?? s.phase; return categories().includes(c) ? c : defaultCategory(); };
// 重複id検出 (situations/faces の保存前チェックで共用)
const dupId = arr => { const ids = arr.map(x => x.id); return ids.find((v, i) => ids.indexOf(v) !== i); };
// 全キャラの服装キー一覧 (normal を含む) — シチュタブ・シチュエーション化ウィザードの服装selectで共用
function allOutfitKeys() {
  const keys = new Set(['normal']);
  Object.keys(settings.outfitTemplates || {}).forEach(k => keys.add(k));
  characters.forEach(c => Object.keys(c.outfits || {}).forEach(k => keys.add(k)));
  return [...keys];
}

// シチュ/表情/キャラタブ共通: 一覧の 新規/複製/削除 ボタンを配線する
// (list/detail/save の描画自体は各タブ側の render*List / render*Detail / save*Form に任せ、
//  ここでは「配列操作 + 選択状態の切替 + 再描画」という共通の骨組みだけをまとめる)
function wireCrud(cfg) {
  $(cfg.newBtn).onclick = () => {
    const obj = cfg.makeNew();
    cfg.arr().unshift(obj); cfg.setCur(obj); cfg.renderList(); cfg.renderDetail();
  };
  $(cfg.dupBtn).onclick = () => {
    const cur = cfg.cur(); if (!cur) return;
    cfg.saveForm();
    const obj = JSON.parse(JSON.stringify(cur));
    cfg.dupTransform(obj);
    const a = cfg.arr(); a.splice(a.indexOf(cur) + 1, 0, obj);
    cfg.setCur(obj); cfg.renderList(); cfg.renderDetail();
  };
  $(cfg.delBtn).onclick = () => {
    const cur = cfg.cur(); if (!cur || !confirm(cfg.delMsg(cur))) return;
    cfg.setArr(cfg.arr().filter(x => x !== cur));
    cfg.setCur(null); cfg.renderList();
  };
}
