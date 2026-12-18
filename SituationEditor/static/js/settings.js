'use strict';
// ============================================================
// 設定タブ
// ============================================================
$('setSave').onclick = async () => {
  let parsed;
  try { parsed = JSON.parse($('setJson').value); }
  catch (e) { $('setHint').textContent = 'JSON エラー: ' + e.message; $('setHint').className = 'hint error'; return; }
  try {
    await api.put('/api/data/settings', parsed);
  } catch (e) {
    $('setHint').textContent = '保存エラー: ' + e.message;
    $('setHint').className = 'hint error';
    return;
  }
  settings = parsed;
  $('setHint').textContent = '保存しました';
  $('setHint').className = 'hint';
  status('settings.json を保存しました');
  renderSituList(); renderSteps(); refreshNegPresetSelects(); renderGlobalLoraBadge();
};

// 画面を閉じる前の確認 (settings.confirmBeforeClose が true の場合のみ)
window.addEventListener('beforeunload', (e) => {
  if (!settings || !settings.confirmBeforeClose) return;
  e.preventDefault();
  e.returnValue = '';
});
