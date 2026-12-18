'use strict';
// ============================================================
// 常時 LoRA (settings.globalLoras) のヘッダー表示
// 生成時に app/globallora.py がすべてのプロンプトへ足す。プレビューには出ないので、ここで設定中だと分かるようにする
// ============================================================
const GLORA_RE = /<lora:([^:>]+?)(?::(-?[\d.]+))?(?::[^>]*)?>/gi;   // app/backends/comfy.py の LORA_TAG と同じ

function globalLoraTags() {
  const text = (settings && typeof settings.globalLoras === 'string') ? settings.globalLoras : '';
  return [...text.matchAll(GLORA_RE)].map(m => ({ tag: m[0], name: m[1].trim().split(/[\\/]/).pop(), weight: m[2] ?? '1' }));
}

function renderGlobalLoraBadge() {
  const el = $('globalLoraBadge');
  if (!el) return;
  const tags = globalLoraTags();
  el.style.display = tags.length ? '' : 'none';
  el.textContent = '常時LoRA: ' + tags.map(t => `${t.name}:${t.weight}`).join(', ');
  el.title = 'すべての生成のプロンプト末尾に足す LoRA (settings.json の globalLoras)\n'
    + tags.map(t => t.tag).join('\n') + '\nクリックで設定タブを開く';
}

$('globalLoraBadge').onclick = () => document.querySelector('.tabs button[data-tab="settings"]').click();
