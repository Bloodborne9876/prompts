'use strict';
// ----- 💬 チャット (自由会話)
// POST /api/llm/chat に会話全体を送り、NDJSON のストリーム ({wait} / {model} / {text} / {think} / {done} / {error}) を受けて表示する。
// 接続先・モデルは依頼と同じ (⚙ の OpenRouter チェック・モデル選択)。ローカルLLMなら画像生成と GPU を譲り合う (サーバーの GPU_GATE)
let llmChatMode = false;   // LLM タブでチャット画面を出しているか
let lcSel = '';            // 選択中の会話 id
let lcBusy = null;         // 応答待ちの {chat, msg, ctrl}
let lcSaveTimer = null;
const lcSelected = () => llmChats.find(c => c.id === lcSel) || null;
function persistLlmChats() {
  clearTimeout(lcSaveTimer);
  lcSaveTimer = setTimeout(() => api.put('/api/data/llm_chats', { chats: llmChats })
    .catch(e => status('llm_chats.json 保存エラー: ' + e.message)), 400);
}
function lcNewChat(system = '') {
  const c = { id: llmUid('c_'), title: '', system, messages: [], updatedAt: new Date().toISOString() };
  llmChats.unshift(c); lcSel = c.id; persistLlmChats();
  return c;
}
// 本文中の <think>…</think> (閉じていない書きかけも) を思考として分ける
function lcSplitThink(text) {
  let think = '';
  const body = String(text || '').replace(/<think>([\s\S]*?)(<\/think>|$)/g, (_, t) => { think += t; return ''; });
  return { think: think.trim(), body: body.replace(/^\s+/, '') };
}
const lcStripThink = text => lcSplitThink(text).body;
function lcTitleOf(c) {
  return c.title || llmShort(c.messages.find(m => m.role === 'user')?.content || '', 30) || '（新しい会話）';
}
function renderLlmChatList() {
  $('lcList').innerHTML = llmChats.length ? llmChats.map(c => `
    <div class="llm-li ${c.id === lcSel ? 'sel' : ''}" data-chat="${escHtml(c.id)}">
      <span class="llm-li-title">${lcBusy?.chat === c ? '⏳ ' : ''}${escHtml(lcTitleOf(c))}</span>
      <span class="llm-li-sub">${c.messages.length} 件 · ${c.updatedAt ? escHtml(new Date(c.updatedAt).toLocaleString('ja-JP', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })) : ''}</span>
    </div>`).join('') : '<div class="hint" style="cursor:default">（まだ会話がありません）</div>';
  $('lcList').querySelectorAll('[data-chat]').forEach(el => el.onclick = () => {
    if (lcSel === el.dataset.chat) return;
    lcSel = el.dataset.chat; renderLlmChat();
  });
}
function lcMsgHtml(m, i, c) {
  const busy = lcBusy?.msg === m;
  const sp = lcSplitThink(m.content);
  const think = [m.think, sp.think].filter(Boolean).join('\n');
  const isLastAns = m.role === 'assistant' && i === c.messages.length - 1;
  let meta = '';
  if (!busy) {
    const btns = [];
    if (sp.body) btns.push('<button class="ghost" data-lc="copy" title="この発言をクリップボードにコピー">📋 コピー</button>');
    if (m.role === 'assistant' && sp.body) btns.push('<button class="ghost" data-lc="free" title="この返答をフリータブのプロンプト欄に入れて切り替える（選択中の文字があればそこだけ）">🧪 フリーへ</button>');
    if (isLastAns) btns.push('<button class="ghost" data-lc="retry" title="この返答を消して、同じ会話でもう一度答えさせる">↻ 作り直す</button>');
    if (m.role === 'user') btns.push('<button class="ghost" data-lc="edit" title="この発言を入力欄に戻し、ここから後ろを消す">✎ 書き直す</button>');
    if (!lcBusy) btns.push('<button class="ghost" data-lc="del" title="この発言を消す">🗑</button>');
    meta = `<div class="lc-meta">${m.model ? `<span>${escHtml(llmShort(m.model, 40))}</span>` : ''}${btns.join('')}</div>`;
  }
  const waitHtml = busy && !sp.body ? `<div class="hint">${escHtml(m.wait || (think ? '考え中…' : '応答待ち…'))}</div>` : '';
  const note = m.finish === 'length' ? '<div class="lc-note">⚠ 最大トークン数で途切れました（settings の llm.chat.maxTokens / llm.maxTokens）</div>'
    : m.stopped ? '<div class="lc-note">■ 途中で停止しました</div>' : '';
  return `<div class="lc-msg ${m.role}" data-i="${i}">
    ${think ? `<details class="lc-think"${busy && !sp.body ? ' open' : ''}><summary>💭 思考${busy && !sp.body ? '中…' : ''}</summary><div>${escHtml(think)}</div></details>` : ''}
    ${waitHtml}<div class="lc-body">${escHtml(sp.body)}</div>
    ${m.error ? `<div class="lc-err">✕ ${escHtml(m.error)}</div>` : ''}${note}${meta}</div>`;
}
function renderLlmChatLog(keepScroll) {
  const c = lcSelected(), log = $('lcLog');
  if (!c) { log.innerHTML = ''; return; }
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  log.innerHTML = c.messages.length ? c.messages.map((m, i) => lcMsgHtml(m, i, c)).join('')
    : '<div class="hint" style="text-align:center;margin-top:40px">下の欄に話しかけてください。タグの相談、シチュの案出し、英訳など何でも。<br>接続先・モデルは右上（⚙ ルール・指示・接続）と同じです</div>';
  if (!keepScroll || atBottom) log.scrollTop = log.scrollHeight;
}
// 応答中は最後の発言だけ描き直す (全体を描き直すと選択やスクロールが飛ぶ)
function lcUpdateStreaming() {
  const b = lcBusy; if (!b || b.chat !== lcSelected()) return;
  const i = b.chat.messages.indexOf(b.msg), el = $('lcLog').querySelector(`.lc-msg[data-i="${i}"]`);
  if (!el) return renderLlmChatLog(true);
  const log = $('lcLog'), atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  const thinkOpen = el.querySelector('.lc-think')?.open;
  el.outerHTML = lcMsgHtml(b.msg, i, b.chat);
  const t = $('lcLog').querySelector(`.lc-msg[data-i="${i}"] .lc-think`);
  if (t && thinkOpen != null) t.open = thinkOpen;
  if (atBottom) log.scrollTop = log.scrollHeight;
}
function renderLlmChat() {
  if (!lcSelected()) lcSel = llmChats[0]?.id || '';
  renderLlmChatList();
  const c = lcSelected();
  $('lcTitle').value = c?.title || '';
  $('lcTitle').placeholder = c ? lcTitleOf(c) + '（空なら最初の発言から付ける）' : '会話のタイトル';
  $('lcSystem').value = c?.system || '';
  $('lcSysBtn').textContent = c?.system ? '🧭 前提 ✓' : '🧭 前提';
  ['lcTitle', 'lcDel', 'lcSysBtn'].forEach(id => $(id).disabled = !c);
  const busyHere = !!lcBusy;
  $('lcSend').style.display = busyHere ? 'none' : '';
  $('lcStop').style.display = busyHere ? '' : 'none';
  renderLlmChatLog(false);
}
async function lcAsk(c) {
  const msgs = c.messages.filter(m => !m.error || m.content)
    .map(m => ({ role: m.role, content: m.role === 'assistant' ? lcStripThink(m.content) : m.content }))
    .filter(m => m.content.trim());
  const ans = { role: 'assistant', content: '', think: '', model: '' };
  c.messages.push(ans);
  c.updatedAt = new Date().toISOString();
  llmChats = [c, ...llmChats.filter(x => x !== c)];   // 最近使った会話を上に
  const ctrl = new AbortController();
  lcBusy = { chat: c, msg: ans, ctrl };
  renderLlmChat();
  try {
    const r = await fetch('/api/llm/chat', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: ctrl.signal,
      body: JSON.stringify({ messages: msgs, system: c.system || '', provider: llmProvider(), model: $('llmModel').value || undefined }),
    });
    if (!r.ok) throw new Error(errText(new Error(await r.text())));
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = '', last = 0;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let k;
      while ((k = buf.indexOf('\n')) >= 0) {
        const ln = buf.slice(0, k).trim(); buf = buf.slice(k + 1);
        if (!ln) continue;
        const ev = JSON.parse(ln);
        if (ev.wait) ans.wait = ev.wait;
        if (ev.model) { ans.model = ev.model; delete ans.wait; }
        if (ev.text) ans.content += ev.text;
        if (ev.think) ans.think += ev.think;
        if (ev.done) ans.finish = ev.finish || '';
        if (ev.error) ans.error = ev.error;
      }
      if (performance.now() - last > 50) { last = performance.now(); lcUpdateStreaming(); }
    }
  } catch (e) {
    if (e.name === 'AbortError') ans.stopped = true;
    else ans.error = e.message || String(e);
  } finally {
    delete ans.wait;
    if (!ans.think) delete ans.think;
    if (!ans.finish) delete ans.finish;
    lcBusy = null;
    persistLlmChats();
    if ($('tab-llm').classList.contains('active') && llmChatMode) renderLlmChat();
  }
}
function lcSend() {
  if (lcBusy) return;
  const text = $('lcInput').value.trim();
  if (!text) { $('lcInput').focus(); return; }
  const c = lcSelected() || lcNewChat();
  c.messages.push({ role: 'user', content: text });
  $('lcInput').value = '';
  lcAsk(c);
}
$('lcSend').onclick = lcSend;
$('lcStop').onclick = () => lcBusy?.ctrl.abort();
$('lcInput').addEventListener('keydown', e => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) { e.preventDefault(); lcSend(); }
});
$('lcNew').onclick = () => {
  const cur = lcSelected();
  if (cur && !cur.messages.length) { $('lcInput').focus(); return; }   // 空の会話は使い回す
  lcNewChat(cur?.system || ''); renderLlmChat(); $('lcInput').focus();
};
$('lcTitle').oninput = () => { const c = lcSelected(); if (!c) return; c.title = $('lcTitle').value.trim(); persistLlmChats(); renderLlmChatList(); };
$('lcSysBtn').onclick = () => { const t = $('lcSystem'); t.style.display = t.style.display === 'none' ? '' : 'none'; if (t.style.display === '') t.focus(); };
$('lcSystem').oninput = () => {
  const c = lcSelected(); if (!c) return;
  c.system = $('lcSystem').value; persistLlmChats();
  $('lcSysBtn').textContent = c.system.trim() ? '🧭 前提 ✓' : '🧭 前提';
};
$('lcDel').onclick = () => {
  const c = lcSelected(); if (!c) return;
  if (lcBusy?.chat === c) { alert('応答中の会話は削除できません（■ 停止してから）'); return; }
  if (c.messages.length && !confirm(`会話「${lcTitleOf(c)}」（${c.messages.length} 件）を削除しますか？`)) return;
  llmChats = llmChats.filter(x => x !== c); lcSel = ''; persistLlmChats(); renderLlmChat();
};
$('lcLog').addEventListener('click', async e => {
  const btn = e.target.closest('[data-lc]'); if (!btn) return;
  const c = lcSelected(), i = +btn.closest('.lc-msg').dataset.i, m = c?.messages[i];
  if (!m) return;
  const act = btn.dataset.lc, body = lcStripThink(m.content);
  if (act === 'copy') {
    try { await navigator.clipboard.writeText(body); status('コピーしました'); } catch (err) { status('コピーできません: ' + err.message); }
  } else if (act === 'free') {
    const sel = String(window.getSelection() || '').trim();
    $('frPrompt').value = sel && body.includes(sel) ? sel : body;
    document.querySelector('.tabs button[data-tab="free"]').click();
    status('チャットの返答をフリータブのプロンプトに入れました');
  } else if (act === 'retry') {
    if (lcBusy) return;
    c.messages.splice(i); persistLlmChats();
    if (c.messages.at(-1)?.role === 'user') lcAsk(c); else renderLlmChat();
  } else if (act === 'edit') {
    if (lcBusy) return;
    if (c.messages.length > i + 1 && !confirm('この発言から後ろを消して、入力欄に戻します。よろしいですか？')) return;
    $('lcInput').value = m.content; c.messages.splice(i); persistLlmChats(); renderLlmChat(); $('lcInput').focus();
  } else if (act === 'del') {
    if (lcBusy) return;
    c.messages.splice(i, 1); persistLlmChats(); renderLlmChat();
  }
});
