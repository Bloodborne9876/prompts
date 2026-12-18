'use strict';
// シード解決・プロンプト合成はサーバー側 (app/recipes.py の resolve_jobs) が行う

// サーバーへ生成を依頼し、進捗をポーリングして結果カードを表示する
const fmtEta = s => s == null ? '' : ` 残り目安 ${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;

// path: ルート (output または galleryExtraDirs) 以下の相対パス、src: 'output' | 'ext0' 等
function showParamsModal(path, src) {
  src = src || 'output';
  const ov = document.createElement('div');
  ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.80);z-index:150;display:flex;align-items:center;justify-content:center';
  ov.onclick = e => { if (e.target === ov) ov.remove(); };
  const box = document.createElement('div');
  box.style.cssText = 'background:var(--bg2);border:1px solid var(--border);border-radius:10px;padding:20px;max-width:760px;width:95vw;max-height:85vh;overflow-y:auto;position:relative';
  box.innerHTML = '<p class="hint">読み込み中...</p>';
  const closeBtn = document.createElement('button');
  closeBtn.textContent = '✕'; closeBtn.className = 'ghost';
  closeBtn.style.cssText = 'position:absolute;top:12px;right:12px;padding:2px 10px';
  closeBtn.onclick = () => ov.remove();
  box.appendChild(closeBtn);
  ov.appendChild(box);
  document.body.appendChild(ov);

  api.get('/api/imageinfo?path=' + encodeURIComponent(path) + '&src=' + encodeURIComponent(src)).then(info => {
    const params = info.parameters || '(パラメータなし)';
    // "Negative prompt:" で分割して色分け表示
    const posEnd = params.indexOf('\nNegative prompt:');
    const stepsStart = params.lastIndexOf('\nSteps:');
    const pos = posEnd >= 0 ? params.slice(0, posEnd) : (stepsStart >= 0 ? params.slice(0, stepsStart) : params);
    const neg = posEnd >= 0 ? params.slice(posEnd + 1, stepsStart >= 0 ? stepsStart : undefined) : '';
    const meta = stepsStart >= 0 ? params.slice(stepsStart + 1) : '';
    box.innerHTML = '';
    box.appendChild(closeBtn);

    const section = (title, text, color) => {
      if (!text.trim()) return;
      const h = document.createElement('div');
      h.style.cssText = `color:var(--fg-dim);font-size:11px;margin:12px 0 4px`;
      h.textContent = title;
      const pre = document.createElement('pre');
      pre.style.cssText = `margin:0;white-space:pre-wrap;word-break:break-all;font-size:12px;color:${color};background:var(--bg3);border-radius:6px;padding:8px`;
      pre.textContent = text.trim();
      const copyBtn = document.createElement('button');
      copyBtn.textContent = 'コピー'; copyBtn.className = 'ghost';
      copyBtn.style.cssText = 'padding:1px 8px;font-size:11px;margin-top:4px';
      copyBtn.onclick = () => { navigator.clipboard.writeText(text.trim()); copyBtn.textContent = '✓'; setTimeout(() => { copyBtn.textContent = 'コピー'; }, 1500); };
      box.append(h, pre, copyBtn);
    };
    section('ポジティブプロンプト', pos, '#b9d4a3');
    section(neg.startsWith('Negative prompt:') ? 'ネガティブプロンプト' : '', neg.replace(/^Negative prompt:\s*/, ''), '#d08080');
    section('生成パラメータ', meta, 'var(--fg-dim)');
    if (!pos && !neg && !meta) box.innerHTML += '<p class="hint">パラメータ情報が埋め込まれていません</p>';
  }).catch(e => { box.innerHTML = `<p style="color:var(--danger)">エラー: ${e.message}</p>`; box.appendChild(closeBtn); });
}

// メタデータを除去してダウンロード（canvasで再エンコードするとPNGテキストチャンクが消える。PNGは可逆なので画素は保持）
function downloadStripped(url, filename) {
  const im = new Image();
  im.onload = () => {
    const cv = document.createElement('canvas');
    cv.width = im.naturalWidth; cv.height = im.naturalHeight;
    cv.getContext('2d').drawImage(im, 0, 0);
    cv.toBlob(blob => {
      if (!blob) { alert('画像の変換に失敗しました'); return; }
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = filename || 'image.png';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    }, 'image/png');
  };
  im.onerror = () => alert('画像の読み込みに失敗しました');
  im.src = url;
}

// 画像ファイルを実際に削除する（settings.confirmBeforeDelete が true の場合のみ確認ダイアログを表示）
// paths: 相対パス文字列（output ルート扱い）または {src, path} オブジェクトの配列
// 戻り値: {deleted, errors} または キャンセル/失敗時は null
async function deleteOutputFiles(paths, alreadyConfirmed) {
  if (!paths.length) return null;
  const items = paths.map(p => typeof p === 'string' ? { src: 'output', path: p } : p);
  const msg = items.length === 1
    ? `このファイルを削除しますか？\n${items[0].path}\n（元に戻せません）`
    : `選択中の ${items.length} 枚を削除しますか？\n（元に戻せません）`;
  if (!alreadyConfirmed && settings?.confirmBeforeDelete && !confirm(msg)) return null;
  try {
    const res = await api.post('/api/delete-images', { items });
    if (res.errors?.length) alert(`${res.errors.length} 件の削除に失敗しました:\n` + res.errors.map(e => e.path).join('\n'));
    return res;
  } catch (e) {
    alert('削除エラー: ' + e.message);
    return null;
  }
}

// mode: 'recipe' | 'free'  — シード反映先を切り替える
function addResultCard(img, anchor, mode) {
  const bustUrl = img.url + '?t=' + Date.now();
  const card = document.createElement('div');
  card.style.cssText = 'width:230px;background:var(--bg2);border:1px solid var(--border);border-radius:8px;padding:6px;position:relative';
  const im = document.createElement('img');
  im.src = bustUrl; im.loading = 'lazy';
  im.style.cssText = 'width:100%;border-radius:4px;cursor:zoom-in;display:block';
  im.onclick = () => {
    const container = $(mode === 'free' ? 'frResults' : 'testResults');
    const imgs = Array.from(container.querySelectorAll('img'));
    showLightbox(imgs.map(x => x.src), imgs.indexOf(im));
  };

  // オーバーレイボタン群（右上: 🔍、右上-2: 🌱）
  const btnBase = 'position:absolute;background:rgba(0,0,0,.65);border:none;border-radius:4px;padding:2px 6px;cursor:pointer;font-size:14px;line-height:1';

  const infoBtn = document.createElement('button');
  infoBtn.title = 'プロンプト・パラメータを表示';
  infoBtn.textContent = '🔍';
  infoBtn.style.cssText = btnBase + ';top:10px;right:10px';
  infoBtn.onclick = () => showParamsModal(img.url.replace(/^\/output\//, ''), 'output');
  card.appendChild(infoBtn);

  // シード反映ボタン（サムネイル右上に重ねる）
  if (img.seed != null) {
    const seedBtn = document.createElement('button');
    seedBtn.title = `seed ${img.seed} をフォームに反映`;
    seedBtn.textContent = '🌱';
    seedBtn.style.cssText = btnBase + ';top:10px;right:42px';
    seedBtn.onclick = () => {
      if (mode === 'free') {
        $('frSeed').value = img.seed;
      } else {
        $('rSeed').value = img.seed;
        $('rSeedMode').value = 'fixed';
        saveRecipeForm();
      }
      seedBtn.textContent = '✓';
      setTimeout(() => { seedBtn.textContent = '🌱'; }, 1500);
    };
    card.appendChild(seedBtn);
  }

  // ⬇ メタデータ除去ダウンロード（🌱の左）
  const dlBtn = document.createElement('button');
  dlBtn.title = 'メタデータを除去してダウンロード';
  dlBtn.textContent = '⬇';
  dlBtn.style.cssText = btnBase + ';top:10px;right:74px';
  dlBtn.onclick = () => downloadStripped(bustUrl, img.url.split('/').pop());
  card.appendChild(dlBtn);

  // ⬆HR 同じプロンプト・seed・サイズで Hires あり生成をキューに積む（⬇の左、フリーのみ）
  if (mode === 'free') {
    const hrBtn = document.createElement('button');
    hrBtn.title = '同じプロンプト・seed・サイズ・steps・モデルで Hires あり生成し直す';
    hrBtn.textContent = '⬆HR';
    hrBtn.style.cssText = btnBase + ';top:10px;right:106px;font-size:12px;color:#fff;font-weight:bold';
    hrBtn.onclick = async () => {
      hrBtn.textContent = '⏳';
      try {
        const ok = await frRegenHires(img.url.replace(/^\/output\//, ''));
        hrBtn.textContent = ok ? '✓' : '⬆HR';
        if (ok) setTimeout(() => { hrBtn.textContent = '⬆HR'; }, 1500);
      } catch (e) {
        hrBtn.textContent = '⚠'; hrBtn.title = e.message;
        $('frStatus').textContent = `Hires 作り直しエラー: ${e.message}`;
        setTimeout(() => { hrBtn.textContent = '⬆HR'; }, 2000);
      }
    };
    card.appendChild(hrBtn);
  }

  const cap = document.createElement('div');
  cap.className = 'hint';
  cap.style.cssText = 'display:flex;justify-content:space-between;align-items:center;margin-top:4px;gap:6px';
  const open = document.createElement('a');
  open.textContent = '開く'; open.href = bustUrl; open.target = '_blank';
  open.style.cssText = 'color:var(--accent);text-decoration:none;border:1px solid var(--accent);border-radius:4px;padding:1px 8px';
  const del = document.createElement('button');
  del.textContent = '×'; del.className = 'ghost'; del.style.padding = '0 7px';
  del.title = '一覧から非表示（ファイルは削除されません）';
  del.onclick = () => card.remove();
  const trash = document.createElement('button');
  trash.textContent = '🗑'; trash.className = 'danger'; trash.style.padding = '0 7px';
  trash.title = 'ファイル自体を削除（元に戻せません）';
  trash.onclick = async () => {
    const relPath = img.url.replace(/^\/output\//, '');
    const res = await deleteOutputFiles([relPath]);
    if (res && !res.errors?.length) card.remove();
  };
  const label = mode === 'free' ? `seed ${img.seed}` : `${img.label} / seed ${img.seed}`;
  cap.append(Object.assign(document.createElement('span'), { textContent: label }), open, trash, del);
  card.append(im, cap);
  if (anchor.el) anchor.el.after(card); else $(mode === 'free' ? 'frResults' : 'testResults').prepend(card);
  anchor.el = card;
}

let polling = false;
async function pollProgress() {
  if (polling) return;
  polling = true;
  const anchor = { el: null };
  let shown = 0;
  try {
    while (true) {
      const p = await api.get('/api/progress');
      $('genBar').style.width = p.total ? (100 * p.done / p.total) + '%' : '0%';
      while (shown < p.images.length) addResultCard(p.images[shown++], anchor, 'recipe');
      renderFrQueue(p, 'rQueue');
      if (p.running) {
        const wait = (p.queue || []).length;
        $('testStatus').textContent = `生成中 ${p.done}/${p.total}${wait ? `（待機 ${wait} 件）` : ''}: ${p.current}${fmtEta(p.eta_sec)}（${p.title} / ${p.mode}）`;
      } else {
        $('testStatus').textContent = p.error
          ? `エラー: ${p.error}`
          : p.stopped ? `停止しました（${p.done}/${p.total} 枚で中断、キューは破棄）`
          : (p.total ? `完了: ${p.done}/${p.total} 枚（output\\${p.title}${p.toTest ? '\\_test' : ''} に保存済み）` : '');
        break;
      }
      await new Promise(res => setTimeout(res, 800));
    }
  } catch (e) {
    $('testStatus').textContent = `進捗取得エラー: ${e.message}`;
  } finally {
    polling = false;
  }
}

async function startGeneration(body, confirmMsg) {
  saveRecipeForm();
  const r = recipes[curRecipeName]; if (!r) return;
  if (!characters.some(c => c.id === r.character)) { alert(`キャラ id「${r.character}」が見つかりません`); return; }
  if (confirmMsg && !confirm(confirmMsg)) return;
  try {
    const res = await api.post('/api/generate', { recipe: r, ...body });
    $('testStatus').textContent = `キューに追加しました（待機 ${res.queued} 件 / 合計 ${res.total} 枚）`;
    pollProgress();
  } catch (e) {
    $('testStatus').textContent = `エラー: ${e.message}`;
  }
}

async function testStep(i) {
  await startGeneration({ mode: 'step', stepIndex: i });
}
// 特定 step の特定 variation 行だけを生成（toTest=true は _test、false は本番フォルダ）
async function generateVariation(stepIdx, varIdx, count, toTest) {
  const r = recipes[curRecipeName]; if (!r) return;
  const confirmMsg = toTest ? null
    : `step ${String(stepIdx + 1).padStart(2, '0')} の variation #${varIdx + 1} を ${count} 枚、本番フォルダに生成します。よろしいですか？`;
  await startGeneration({ mode: 'variation', stepIndex: stepIdx, variationIndex: varIdx, count, toTest }, confirmMsg);
}
$('genFull').onclick = async () => {
  saveRecipeForm();
  const r = recipes[curRecipeName]; if (!r) return;
  const total = r.steps.reduce((a, s) => a + (s.count || 0), 0);
  if (!await persistRecipe()) return;   // 本生成前にレシピを保存
  startGeneration({ mode: 'full' }, `「${r.title}」を ${total} 枚生成します。よろしいですか？`);
};
$('genResume').onclick = () => startGeneration({ mode: 'full', resume: true });
$('genStop').onclick = async () => {
  const r = await api.post('/api/stop');
  $('testStatus').textContent = r && r.interrupt === false
    ? '停止しました（生成エンジンへの中断要求は失敗:' + (r.error || '') + '）'
    : '停止要求を送信しました（実行中の生成も中断します）';
};
$('genPlan').onclick = async () => {
  saveRecipeForm();
  const r = recipes[curRecipeName]; if (!r) return;
  try { $('rPreview').textContent = await api.text('/api/plan', { recipe: r }); }
  catch (e) { $('rPreview').textContent = 'エラー: ' + e.message; }
};
$('genLastReq').onclick = async () => {
  try {
    const lr = await api.get('/api/last_request');
    if (!lr.payload) { $('rPreview').textContent = 'まだAPIリクエストを送っていません（生成後に押してください）'; return; }
    $('rPreview').textContent =
      `# ${lr.time}  ${lr.file}\n\n## 送信ペイロード (WebUI: POST /sdapi/v1/txt2img / ComfyUI: ワークフロー JSON → POST /api/v2/jobs)\n`
      + JSON.stringify(lr.payload, null, 2)
      + `\n\n## infotext (WebUI: 返却値 / ComfyUI: サーバー合成)\n${lr.infotext || '(なし)'}`
      + `\n\n※ 全履歴: output\\<作品名>\\api_log.jsonl`;
  } catch (e) { $('rPreview').textContent = 'エラー: ' + e.message; }
};
$('testClear').onclick = () => { $('testResults').innerHTML = ''; $('testStatus').textContent = ''; $('genBar').style.width = '0%'; };

// 画面リロード時に実行中ジョブがあれば進捗表示を再開

// ----- 🔄 再起動: POST /api/restart → 起動し直したサーバー (startedAt が変わる) に応答が戻ったら画面を読み直す
async function restartServer() {
  if (!confirm('サーバーを再起動しますか？\n保存していない入力は消えます。')) return;
  const btn = $('restartBtn');
  let before;
  try { before = (await api.get('/api/ping')).startedAt; } catch { alert('サーバーに接続できません'); return; }
  const post = force => fetch('/api/restart', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ force }) });
  try {
    let r = await post(false);
    if (r.status === 409) {
      const msg = (await r.json().catch(() => ({}))).detail || '処理中';
      if (!confirm(`${msg}\n止めて再起動しますか？（生成キューは消えます）`)) return;
      r = await post(true);
    }
    if (!r.ok) { alert('再起動できません: ' + ((await r.json().catch(() => ({}))).detail || r.status)); return; }
  } catch (e) { alert('再起動できません: ' + e.message); return; }
  btn.disabled = true;
  $('status').textContent = '再起動中…';
  const t0 = Date.now();
  while (Date.now() - t0 < 60000) {
    await new Promise(res => setTimeout(res, 1000));
    try { const p = await api.get('/api/ping'); if (p.startedAt !== before) { location.reload(); return; } } catch {}
  }
  btn.disabled = false;
  $('status').textContent = '再起動後のサーバーに接続できません（コンソールを確認）';
}
$('restartBtn').onclick = restartServer;

// ----- モデル選択 (comfyui のみ): レシピタブ (rModel → recipe.model) とフリータブ (frModel → localStorage。
// LLM作成の画像生成もこれを使う) に置く。空 = テンプレのモデルのまま。生成 API には body.model で送る
const modelLabel = m => String(m || '').replace(/\.(safetensors|ckpt|pt|pth|bin|gguf)$/i, '');
const FR_MODEL_KEY = 'situEditor.frModel';
let modelList = null;   // GET /api/models の結果
function fillModelSelect(sel, value) {
  const box = sel.closest('[data-model-box]');
  if (!modelList || !modelList.supported) { if (box) box.style.display = 'none'; sel.innerHTML = '<option value=""></option>'; sel.value = ''; return; }
  const r = modelList, v = value || '';
  const tpl = r.templateDefault ? `テンプレのまま (${modelLabel(r.templateDefault)})` : 'テンプレのまま';
  const opts = [`<option value="">${escHtml(tpl)}</option>`];
  if (v && !r.models.includes(v)) opts.push(`<option value="${escHtml(v)}">⚠ ${escHtml(modelLabel(v))} (ComfyUI に無い)</option>`);
  opts.push(...r.models.map(m => `<option value="${escHtml(m)}">${escHtml(modelLabel(m))}</option>`));
  sel.innerHTML = opts.join('');
  sel.value = v;
  sel.title = v || r.templateDefault || '';
  if (box) box.style.display = '';
}
function refreshModelSelects() {
  fillModelSelect($('rModel'), (recipes[curRecipeName] || {}).model);
  let fr = ''; try { fr = localStorage.getItem(FR_MODEL_KEY) || ''; } catch { }
  fillModelSelect($('frModel'), fr);
}
async function loadModels() {
  try { modelList = await api.get('/api/models'); } catch { modelList = null; }
  refreshModelSelects();
  // 顔・手の修正 (Detailer) も comfyui のときだけ出す (/api/models の supported = comfyui)
  document.querySelectorAll('[data-comfy-box]').forEach(b => { b.style.display = modelList?.supported ? '' : 'none'; });
}
$('frModel').addEventListener('change', () => {
  try { localStorage.setItem(FR_MODEL_KEY, $('frModel').value); } catch { }
  $('frModel').title = $('frModel').value;
});
