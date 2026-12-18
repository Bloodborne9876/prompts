'use strict';
// ============================================================
// フリータブ
// ============================================================
// ネガティブプリセットの選択肢 (フリータブ / レシピタブ) を settings から作り直す
function refreshNegPresetSelects(selected) {
  const keys = Object.keys(settings.negativePresets || {});
  const sel = selected ?? $('frNegPreset').value;
  $('frNegPreset').innerHTML = '<option value="">(直接入力)</option>' +
    keys.map(k => `<option value="${escHtml(k)}">${escHtml(k)}${k === settings.defaultNegative ? ' ★' : ''}</option>`).join('');
  $('frNegPreset').value = keys.includes(sel) ? sel : '';
  const rSel = $('rNeg').value;
  $('rNeg').innerHTML = keys.map(k => `<option value="${escHtml(k)}">${escHtml(k)}</option>`).join('');
  if (keys.includes(rSel)) $('rNeg').value = rSel;
}
// settings.json をディスクから読み直して mutate を適用し保存する (設定タブ・外部エディタでの変更を潰さないため)
async function updateSettingsOnDisk(mutate) {
  const latest = await api.get('/api/data/settings');
  mutate(latest);
  await api.put('/api/data/settings', latest);
  settings = latest;
  $('setJson').value = JSON.stringify(settings, null, 2);
  renderGlobalLoraBadge();
}
async function negPresetOp(fn, msg) {
  try { await fn(); $('frNegHint').textContent = msg; $('frNegHint').className = 'hint'; }
  catch (e) { $('frNegHint').textContent = 'エラー: ' + errText(e); $('frNegHint').className = 'hint error'; }
}
$('frNegSave').onclick = () => {
  const key = $('frNegPreset').value;
  if (!key) { $('frNegSaveAs').click(); return; }
  negPresetOp(async () => {
    await updateSettingsOnDisk(s => { s.negativePresets = { ...(s.negativePresets || {}), [key]: $('frNeg').value.trim() }; });
    refreshNegPresetSelects(key);
  }, `「${key}」を上書き保存しました`);
};
$('frNegSaveAs').onclick = () => {
  const key = (prompt('新しいネガティブプリセットの名前') || '').trim();
  if (!key) return;
  if (settings.negativePresets?.[key] !== undefined && !confirm(`「${key}」は既にあります。上書きしますか？`)) return;
  negPresetOp(async () => {
    await updateSettingsOnDisk(s => { s.negativePresets = { ...(s.negativePresets || {}), [key]: $('frNeg').value.trim() }; });
    refreshNegPresetSelects(key);
  }, `「${key}」を保存しました`);
};
$('frNegDefault').onclick = () => {
  const key = $('frNegPreset').value;
  if (!key) { alert('プリセットを選択してください'); return; }
  negPresetOp(async () => {
    await updateSettingsOnDisk(s => { s.defaultNegative = key; });
    refreshNegPresetSelects(key);
  }, `「${key}」を既定にしました`);
};
$('frNegDel').onclick = () => {
  const key = $('frNegPreset').value;
  if (!key) return;
  if (key === settings.defaultNegative) { alert('既定のプリセットは削除できません。先に別のプリセットを既定にしてください'); return; }
  if (!confirm(`ネガティブプリセット「${key}」を削除しますか？`)) return;
  negPresetOp(async () => {
    await updateSettingsOnDisk(s => { const p = { ...(s.negativePresets || {}) }; delete p[key]; s.negativePresets = p; });
    refreshNegPresetSelects('');
  }, `「${key}」を削除しました`);
};

function initFreeTab() {
  refreshNegPresetSelects(settings.defaultNegative);
  $('frSize').innerHTML = Object.keys(settings.sizes).map(k => `<option>${k}</option>`).join('');
  // Step数の既定値 = settings.generation.steps
  $('frSteps').value = settings.generation.steps;
  $('frStepsReset').title = `既定値 (${settings.generation.steps}) に戻す`;
  // プリセット選択時にネガティブ欄を書き換え
  if (!$('frNeg').value) {
    const def = settings.defaultNegative;
    $('frNeg').value = settings.negativePresets[def] || '';
  }
  renderStyleSelect();
}
$('frNegPreset').onchange = () => {
  const key = $('frNegPreset').value;
  if (key && settings.negativePresets[key]) $('frNeg').value = settings.negativePresets[key];
};
$('frStepsReset').onclick = () => { $('frSteps').value = settings.generation.steps; };
$('frSeedRandom').onclick = () => { $('frSeed').value = -1; };
$('frSeedDice').onclick = () => { $('frSeed').value = Math.floor(Math.random() * 2 ** 32); };

// ===== スタイル（よく使う） =====
function renderStyleSelect() {
  const sel = $('frStyleSel');
  const prev = sel.value;
  sel.innerHTML = styles.length
    ? styles.map((s, i) => `<option value="${i}">${s.name}</option>`).join('')
    : '<option value="">（スタイル未登録）</option>';
  if (prev && styles[prev]) sel.value = prev;
}
// text を el に挿入（mode: tail=末尾 / head=先頭 / cursor=カーソル位置）
function insertTag(el, text, mode) {
  if (!text) return;
  const cur = el.value;
  if (mode === 'head') {
    el.value = cur.trim() ? text + ', ' + cur : text;
  } else if (mode === 'cursor') {
    const p = el.selectionStart ?? cur.length;
    const before = cur.slice(0, p), after = cur.slice(p);
    const s1 = before.trim() && !/[,\s]$/.test(before) ? ', ' : (before && !/\s$/.test(before) ? ' ' : '');
    const s2 = after.trim() && !/^[,\s]/.test(after) ? ', ' : '';
    el.value = before + s1 + text + s2 + after;
  } else {
    el.value = cur.trim() ? cur.replace(/[,\s]*$/, '') + ', ' + text : text;
  }
}
async function saveStyles() { await api.put('/api/data/styles', { styles }); }

$('frStyleApply').onclick = () => {
  const i = $('frStyleSel').value;
  const s = styles[i];
  if (!s) { alert('スタイルが登録されていません'); return; }
  const mode = $('frStyleMode').value;
  insertTag($('frPrompt'), s.prompt || '', mode);
  // ネガティブは cursor 指定でも末尾追記（ネガはカーソル対象外）
  insertTag($('frNeg'), s.negative || '', mode === 'cursor' ? 'tail' : mode);
};
$('frStyleSave').onclick = async () => {
  const name = (prompt('スタイル名を入力') || '').trim();
  if (!name) return;
  const body = { name, prompt: $('frPrompt').value.trim(), negative: $('frNeg').value.trim() };
  const exist = styles.findIndex(s => s.name === name);
  if (exist >= 0) { if (!confirm(`「${name}」は既にあります。上書きしますか？`)) return; styles[exist] = body; }
  else styles.push(body);
  await saveStyles(); renderStyleSelect();
  $('frStyleSel').value = String(exist >= 0 ? exist : styles.length - 1);
  status(`スタイル「${name}」を保存しました`);
};
$('frStyleDel').onclick = async () => {
  const i = $('frStyleSel').value;
  const s = styles[i];
  if (!s) return;
  if (!confirm(`スタイル「${s.name}」を削除しますか？`)) return;
  styles.splice(i, 1);
  await saveStyles(); renderStyleSelect();
  status('スタイルを削除しました');
};

// 実行中1件 + 待機中キューの一覧を描画（レシピタブ/フリータブ共通。boxId で表示先を切り替え）
function renderFrQueue(p, boxId = 'frQueue') {
  const box = $(boxId);
  box.innerHTML = '';
  const row = (text, opts = {}) => {
    const d = document.createElement('div');
    d.style.cssText = 'display:flex;align-items:center;gap:8px;background:var(--bg2);border:1px solid var(--border);'
      + 'border-radius:6px;padding:4px 8px;margin-bottom:4px;font-size:12px'
      + (opts.running ? ';border-color:var(--accent)' : '');
    const s = document.createElement('span');
    s.textContent = text;
    s.style.cssText = 'flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap';
    d.appendChild(s);
    if (opts.id != null) {
      const b = document.createElement('button');
      b.className = 'ghost'; b.textContent = '✕'; b.title = 'この項目を取り消す';
      b.style.cssText = 'padding:2px 8px';
      b.onclick = async () => { await api.del('/api/queue/' + opts.id); b.disabled = true; };
      d.appendChild(b);
    }
    box.appendChild(d);
  };
  if (p.running && p.label) row('▶ 実行中: ' + p.label, { running: true });
  (p.queue || []).forEach((q, i) => row(`${i + 1}. ${q.label}（${q.count}枚）`, { id: q.id }));
}

let frPolling = false;
async function frPollProgress() {
  if (frPolling) return;
  frPolling = true;
  const anchor = { el: null };
  let shown = 0;
  try {
    while (true) {
      const p = await api.get('/api/progress');
      $('frBar').style.width = p.total ? (100 * p.done / p.total) + '%' : '0%';
      while (shown < p.images.length) addResultCard(p.images[shown++], anchor, 'free');
      renderFrQueue(p);
      if (p.running) {
        const wait = (p.queue || []).length;
        $('frStatus').textContent = `生成中 ${p.done}/${p.total}${wait ? `（待機 ${wait} 件）` : ''}: ${p.current}${fmtEta(p.eta_sec)}`;
      } else {
        $('frStatus').textContent = p.error
          ? `エラー: ${p.error}`
          : p.stopped ? `停止しました（${p.done}/${p.total} 枚で中断、キューは破棄）`
          : (p.total ? `完了: ${p.done}/${p.total} 枚（output\\_free に保存済み）` : '');
        break;
      }
      await new Promise(res => setTimeout(res, 800));
    }
  } catch (e) {
    $('frStatus').textContent = `進捗取得エラー: ${e.message}`;
  } finally {
    frPolling = false;
  }
}

document.getElementById('tab-free').addEventListener('keydown', e => {
  if (e.ctrlKey && e.key === 'Enter') { e.preventDefault(); $('frGenerate').click(); }
});

$('frGenerate').onclick = async () => {
  const prompt = $('frPrompt').value.trim();
  if (!prompt) { alert('プロンプトを入力してください'); return; }
  try {
    const r = await api.post('/api/generate-free', {
      prompt,
      negative: $('frNeg').value.trim(),
      size: $('frSize').value,
      count: parseInt($('frCount').value, 10) || 1,
      batchSize: parseInt($('frBatch').value, 10) || 1,
      steps: parseInt($('frSteps').value, 10) || settings.generation.steps,
      seed: parseInt($('frSeed').value, 10) || -1,
      hiresFix: $('frHires').checked,
      spectrum: $('frSpectrum').checked,
      faceFix: $('frFaceFix').checked,
      handFix: $('frHandFix').checked,
      model: $('frModel').value,
    });
    $('frStatus').textContent = `キューに追加しました（待機 ${r.queued} 件 / 合計 ${r.total} 枚）`;
    frPollProgress();
  } catch (e) {
    $('frStatus').textContent = `エラー: ${e.message}`;
  }
};
// 生成済み画像の infotext (parameters) → 同じ条件で作り直す /api/generate-free の body と、元画像の情報。
// プロンプトは展開済みのもの (ワイルドカード・LoRA タグ込み) を使うので、同じ seed なら同じ絵になる。
// モデルは infotext の Model: (stem) に一致する選択肢、無ければフリータブの選択。Spectrum・顔/手の修正はフリータブの値
function freeRegenBody(params) {
  params = params || '';
  const { pos, neg, seed } = parseInfotext(params);
  if (!pos || seed == null) throw new Error('この画像にはプロンプト/seed の情報がありません');
  const meta = params.slice(params.lastIndexOf('\nSteps:') + 1);
  const size = meta.match(/\bSize:\s*(\d+)x(\d+)/);
  const steps = meta.match(/\bSteps:\s*(\d+)/);
  const modelStem = (meta.match(/\bModel:\s*([^,\n]+)/) || [])[1]?.trim();
  const stemOf = v => v.split(/[\\/]/).pop().replace(/\.[^.]+$/, '');
  const opts = Array.from($('frModel').options).map(o => o.value).filter(Boolean);
  const model = (modelStem && opts.find(v => stemOf(v) === modelStem)) || $('frModel').value;
  const body = {
    prompt: pos, negative: neg, count: 1, batchSize: 1,
    seed: parseInt(seed, 10), hiresFix: /\bHires upscale:/.test(meta), spectrum: $('frSpectrum').checked, model,
    faceFix: $('frFaceFix').checked, handFix: $('frHandFix').checked,
  };
  if (size) { body.width = +size[1]; body.height = +size[2]; } else body.size = $('frSize').value;
  if (steps) body.steps = +steps[1];
  return {
    body, seed,
    hires: body.hiresFix,
    batchPos: parseInt((meta.match(/\bBatch pos:\s*(\d+)/) || [])[1] || '0', 10),
    // すでにかかっている Detailer (infotext の ADetailer model)
    detailers: [...meta.matchAll(/\bADetailer model(?: \w+)?:\s*([^,\n]+)/g)].map(m => m[1].trim()),
  };
}

// 生成済み画像 (output/ 相対パス) から、同じ条件で Hires ありの1枚をキューに積む
async function frRegenHires(relPath) {
  const info = await api.get('/api/imageinfo?path=' + encodeURIComponent(relPath) + '&src=output');
  const r0 = freeRegenBody(info.parameters);
  if (r0.hires && !confirm('この画像はすでに Hires 済みです。もう一度 Hires ありで生成しますか？')) return false;
  if (r0.batchPos > 0 && !confirm('この画像は同時生成の2枚目以降なので、seed だけでは同じ絵になりません。それでも生成しますか？')) return false;
  const r = await api.post('/api/generate-free', { ...r0.body, hiresFix: true });
  $('frStatus').textContent = `Hires で作り直しをキューに追加しました（seed ${r0.seed}、待機 ${r.queued} 件 / 合計 ${r.total} 枚）`;
  frPollProgress();
  return true;
}

$('frStop').onclick = async () => {
  const r = await api.post('/api/stop');
  $('frStatus').textContent = r && r.interrupt === false
    ? '停止しました（生成エンジンへの中断要求は失敗:' + (r.error || '') + '）'
    : '停止要求を送信しました（実行中の生成も中断します）';
};
$('frToSitu').onclick = () => {
  const prompt = $('frPrompt').value.trim();
  if (!prompt) { alert('プロンプトを入力してください'); return; }
  const seedVal = parseInt($('frSeed').value, 10);
  openSituWizard(prompt, { seed: Number.isFinite(seedVal) && seedVal >= 0 ? String(seedVal) : null, size: $('frSize').value });
};

// {}()[] の対応チェック（Dynamic Prompts の閉じ忘れ・型違いを検出する簡易版）
function checkBracketSyntax(str) {
  const closeToOpen = { '}': '{', ')': '(', ']': '[' };
  const stack = [];
  for (let i = 0; i < str.length; i++) {
    const ch = str[i];
    if (ch === '{' || ch === '(' || ch === '[') {
      stack.push({ ch, i });
    } else if (ch === '}' || ch === ')' || ch === ']') {
      const top = stack[stack.length - 1];
      if (!top || top.ch !== closeToOpen[ch]) {
        return { ok: false, pos: i, message: `${i + 1}文字目の '${ch}' に対応する '${closeToOpen[ch]}' がありません` };
      }
      stack.pop();
    }
  }
  if (stack.length) {
    const top = stack[stack.length - 1];
    return { ok: false, pos: top.i, message: `${top.i + 1}文字目の '${top.ch}' が閉じられていません` };
  }
  return { ok: true };
}
$('frSyntaxCheck').onclick = () => {
  for (const [label, id] of [['プロンプト', 'frPrompt'], ['ネガティブ', 'frNeg']]) {
    const el = $(id);
    const r = checkBracketSyntax(el.value);
    if (!r.ok) {
      el.focus();
      el.setSelectionRange(r.pos, r.pos + 1);
      $('frStatus').textContent = `⚠ ${label}: ${r.message}`;
      return;
    }
  }
  $('frStatus').textContent = '✓ 構文OK（{}()[] の対応に問題なし）';
};
