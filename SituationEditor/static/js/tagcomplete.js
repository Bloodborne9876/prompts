'use strict';
// ============================================================
// タグ補完 (tagcomplete の辞書をサーバー経由で検索)
// 対象: class="tagcomp" の textarea / input
// ============================================================
const TC = { box: null, items: [], sel: 0, target: null, tokenStart: 0, tokenEnd: 0, timer: null };

function tcToken(el) {
  const pos = el.selectionStart ?? el.value.length;
  const m = el.value.slice(0, pos).match(/[^,\n{}|()]*$/);
  return { start: pos - m[0].length, end: pos, raw: m[0], text: m[0].trim() };
}

// 補完候補の検索語: カンマ区切りトークン全体 + スペース区切りの後ろ側部分列
// 例 "black frame glasses" → ["black frame glasses", "frame glasses", "glasses"]
// 長い方を優先して並べる。start は置換開始位置 (後ろ側部分列は前の単語を残す)
function tcCandidates(tok) {
  const out = [{ start: tok.start, text: tok.text }];
  const re = /\s+(?=\S)/g;
  const lead = tok.raw.match(/^\s*/)[0].length;
  let m;
  while ((m = re.exec(tok.raw))) {
    const off = m.index + m[0].length;
    if (off <= lead) continue;
    out.push({ start: tok.start + off, text: tok.raw.slice(off).trim() });
  }
  // 単語が多すぎる場合は後ろ4語分まで
  return out.length > 4 ? [out[0], ...out.slice(-3)] : out;
}

const TC_KAOMOJI = /^[\^><o0;:@x+=._\-~]+$/i;
function tcFormat(tag) {
  const t = TC_KAOMOJI.test(tag) ? tag : tag.replace(/_/g, ' ');
  return t.replace(/([()])/g, '\\$1');   // WebUI流: 括弧はエスケープ
}

const tcCount = n => n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e3 ? Math.round(n / 1e3) + 'k' : String(n);

function tcRender() {
  const dim = s => ` <span style="color:var(--fg-dim);font-size:11px">${s}</span>`;
  TC.box.innerHTML = TC.items.map((it, i) =>
    `<div data-i="${i}" style="padding:4px 10px;cursor:pointer;display:flex;justify-content:space-between;gap:14px;${i === TC.sel ? 'background:var(--accent2);color:#fff' : ''}">
       ${it.lora
         ? `<span style="min-width:0"${it.notes ? ` title="${escHtml(it.notes)}"` : ''}>${escHtml(it.lora)}${it.folder ? dim(escHtml(it.folder)) : ''}${it.activation
             ? `<div title="${escHtml(it.activation)}" style="font-size:11px;white-space:normal;max-width:520px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;color:${i === TC.sel ? '#fff' : '#b9d4a3'}">${escHtml(it.activation)}</div>` : ''}</span>
            <span style="color:var(--fg-dim);font-size:11px;white-space:nowrap">${it.weight ? it.weight + ' / ' : ''}LoRA</span>`
         : `<span>${it.tag}${it.jp ? dim(it.jp.split(',')[0]) : ''}</span><span style="color:var(--fg-dim);font-size:11px">${tcCount(it.count)}</span>`}</div>`).join('');
  TC.box.querySelectorAll('[data-i]').forEach(d => {
    d.onmousedown = e => { e.preventDefault(); TC.sel = +d.dataset.i; tcAccept(); };
  });
  TC.box.style.display = 'block';
}

function tcPosition(el) {
  // ミラー要素でキャレットの画面座標を求める
  const rect = el.getBoundingClientRect();
  const stl = getComputedStyle(el);
  const div = document.createElement('div');
  for (const p of ['fontFamily', 'fontSize', 'fontWeight', 'lineHeight', 'letterSpacing', 'padding', 'borderWidth', 'boxSizing']) div.style[p] = stl[p];
  div.style.position = 'fixed'; div.style.visibility = 'hidden';
  div.style.whiteSpace = el.tagName === 'INPUT' ? 'pre' : 'pre-wrap';
  div.style.width = rect.width + 'px';
  div.textContent = el.value.slice(0, el.selectionStart ?? 0);
  const span = document.createElement('span'); span.textContent = '​';
  div.appendChild(span);
  document.body.appendChild(div);
  const lh = parseInt(stl.lineHeight, 10) || 20;
  const x = rect.left + span.offsetLeft - el.scrollLeft;
  const y = rect.top + span.offsetTop - el.scrollTop + lh;
  div.remove();
  TC.box.style.left = Math.max(8, Math.min(x, window.innerWidth - 320)) + 'px';
  TC.box.style.top = Math.min(y, window.innerHeight - 330) + 'px';
}

// LoRA 補完: キャレットの前が "<名前" / "<lora:名前" (閉じ > と重みの : がまだ無い) なら /api/loras を引く。
// 名前には括弧や空白が入るので、通常のタグのトークン区切り (tcToken) は使わない
function tcLoraToken(el) {
  const pos = el.selectionStart ?? el.value.length;
  const m = el.value.slice(0, pos).match(/<(lora:)?([^<>:,\n]*)$/i);
  if (!m || (!m[1] && !m[2].trim())) return null;   // "<" だけ (顔文字 >_< など) では出さない
  return { start: pos - m[0].length, end: pos, text: m[2].trim() };
}

function tcLoraQuery(el, tok) {
  const before = el.value.slice(0, tok.end);
  TC.timer = setTimeout(async () => {
    try {
      const list = await api.get(`/api/loras?q=${encodeURIComponent(tok.text)}&limit=20`);
      if (document.activeElement !== el || (el.selectionStart ?? el.value.length) !== tok.end
          || el.value.slice(0, tok.end) !== before) return;
      if (!list.length) { tcHide(); return; }
      // activation text が "a || b" (Civitai の trained words を衣装ごとに並べたもの) なら区切りごとに別の候補にする
      TC.items = list.flatMap(x => {
        const acts = (x.activation || '').split('||').map(s => s.trim().replace(/^,+|,+$/g, '').trim()).filter(Boolean);
        return (acts.length ? acts : [undefined]).map(a =>
          ({ lora: x.name, folder: x.folder, activation: a, weight: x.weight, notes: x.notes, start: tok.start }));
      });
      TC.sel = 0; TC.target = el;
      TC.tokenStart = tok.start; TC.tokenEnd = tok.end;
      tcRender(); tcPosition(el);
    } catch (e) { tcHide(); }
  }, 150);
}

function tcQuery(el) {
  clearTimeout(TC.timer);
  const lt = tcLoraToken(el);
  if (lt) { tcLoraQuery(el, lt); return; }
  const tok = tcToken(el);
  const minLen = q => /[^\x00-\x7F]/.test(q) ? 1 : 2;
  const cands = tcCandidates(tok).filter(c => c.text.length >= minLen(c.text));
  if (!cands.length) { tcHide(); return; }
  const before = el.value.slice(0, tok.end);
  TC.timer = setTimeout(async () => {
    try {
      const LIMIT = 10;
      const results = await Promise.all(cands.map(c =>
        api.get(`/api/tags?q=${encodeURIComponent(c.text)}&limit=${LIMIT}`)));
      // 入力が進んでいたら破棄 (新しい入力の問い合わせが別途走っている)
      if (document.activeElement !== el || (el.selectionStart ?? el.value.length) !== tok.end
          || el.value.slice(0, tok.end) !== before) return;
      const seen = new Set(), items = [];
      results.forEach((list, i) => {
        for (const it of list) {
          if (items.length >= LIMIT) break;
          if (seen.has(it.tag)) continue;
          seen.add(it.tag);
          items.push({ ...it, start: cands[i].start });
        }
      });
      if (!items.length) { tcHide(); return; }
      TC.items = items; TC.sel = 0; TC.target = el;
      TC.tokenStart = tok.start; TC.tokenEnd = tok.end;
      tcRender(); tcPosition(el);
    } catch (e) { tcHide(); }
  }, 150);
}

function tcAccept() {
  const el = TC.target, it = TC.items[TC.sel];
  if (!el || !it) { tcHide(); return; }
  const v = el.value;
  if (it.lora) {
    // 既存の <lora:旧名:0.8> の途中で選び直したときは閉じ > まで置き換え、重みは引き継ぐ
    // 新しく入れるときの重みは LoRA の json の preferred weight (無ければ 1)
    // json の activation text はタグの直後に入れる (同じ文がもう欄にあれば入れない)
    const rest = v.slice(TC.tokenEnd).match(/^[^<>,\n]*>/);
    const w = rest?.[0].match(/:(-?[\d.]+)(?::[^>]*)?>$/)?.[1] ?? (it.weight || 1);
    const end = TC.tokenEnd + (rest ? rest[0].length : 0);
    const act = it.activation && !v.includes(it.activation) ? ', ' + it.activation : '';
    const sep = /^\s*,/.test(v.slice(end)) ? '' : ', ';
    const ins = `<lora:${it.lora}:${w}>` + act + sep;
    el.value = v.slice(0, TC.tokenStart) + ins + v.slice(end);
    const np = TC.tokenStart + ins.length;
    el.setSelectionRange(np, np);
    el.dispatchEvent(new Event('change', { bubbles: true }));
    tcHide(); el.focus();
    return;
  }
  const start = it.start ?? TC.tokenStart;
  const leading = v.slice(start, TC.tokenEnd).match(/^\s*/)[0];
  const ins = leading + tcFormat(it.tag) + ', ';
  el.value = v.slice(0, start) + ins + v.slice(TC.tokenEnd);
  const np = start + ins.length;
  el.setSelectionRange(np, np);
  el.dispatchEvent(new Event('change', { bubbles: true }));   // 既存のフォーム反映を発火
  tcHide(); el.focus();
}

function tcHide() { if (TC.box) TC.box.style.display = 'none'; TC.target = null; }

(function tcInit() {
  TC.box = document.createElement('div');
  TC.box.style.cssText = 'position:fixed;z-index:200;background:var(--bg2);border:1px solid var(--accent);border-radius:6px;display:none;min-width:280px;max-height:310px;overflow-y:auto;font-size:13px;font-family:Consolas,monospace;box-shadow:0 4px 16px rgba(0,0,0,.5)';
  document.body.appendChild(TC.box);
  document.addEventListener('input', e => {
    if (e.target.matches?.('textarea.tagcomp, input.tagcomp')) tcQuery(e.target);
  });
  document.addEventListener('keydown', e => {
    if (TC.box.style.display === 'none') return;
    if (e.key === 'ArrowDown') { TC.sel = Math.min(TC.sel + 1, TC.items.length - 1); tcRender(); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { TC.sel = Math.max(TC.sel - 1, 0); tcRender(); e.preventDefault(); }
    else if (e.key === 'Tab' || e.key === 'Enter') { tcAccept(); e.preventDefault(); }
    else if (e.key === 'Escape') { tcHide(); e.stopPropagation(); }
  }, true);
  document.addEventListener('click', e => { if (!TC.box.contains(e.target)) tcHide(); });
  document.addEventListener('scroll', () => tcHide(), true);
})();
