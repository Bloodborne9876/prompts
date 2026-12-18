'use strict';
// ============================================================
// テスト生成（API直接呼び出し → 画面内に表示）
// ============================================================
// src: 単一URL文字列、または URL配列。list指定時は startIndex から開始し、
// ◀/▶ボタン・矢印キー・画像の左右クリックで前後の画像に移動できる。
function showLightbox(src, startIndex) {
  const list = Array.isArray(src) ? src : [src];
  let index = ((startIndex || 0) % list.length + list.length) % list.length;

  const ov = document.createElement('div');
  ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.85);z-index:100;display:flex;align-items:center;justify-content:center;cursor:zoom-out';
  const im = document.createElement('img');
  im.style.cssText = 'max-width:95vw;max-height:95vh;border-radius:6px;user-select:none';
  im.draggable = false;
  const update = () => { im.src = list[index]; };
  update();
  ov.appendChild(im);

  const close = () => { document.removeEventListener('keydown', onKey); ov.remove(); };
  const go = dir => { index = (index + dir + list.length) % list.length; update(); };

  if (list.length > 1) {
    im.style.cursor = 'pointer';
    im.title = '左右クリックで前後の画像へ';
    im.onclick = e => {
      e.stopPropagation();
      const rect = im.getBoundingClientRect();
      go((e.clientX - rect.left) < rect.width / 2 ? -1 : 1);
    };
    const navBtn = (dir, symbol) => {
      const b = document.createElement('button');
      b.textContent = symbol;
      b.style.cssText = `position:fixed;top:50%;${dir < 0 ? 'left' : 'right'}:18px;transform:translateY(-50%);` +
        'background:rgba(0,0,0,.55);color:#fff;border:none;border-radius:50%;width:44px;height:44px;font-size:20px;cursor:pointer;z-index:101';
      b.onclick = e => { e.stopPropagation(); go(dir); };
      return b;
    };
    ov.append(navBtn(-1, '◀'), navBtn(1, '▶'));
  }

  const onKey = e => {
    if (e.key === 'Escape') close();
    else if (e.key === 'ArrowLeft' && list.length > 1) go(-1);
    else if (e.key === 'ArrowRight' && list.length > 1) go(1);
  };
  document.addEventListener('keydown', onKey);
  ov.onclick = e => { if (e.target === ov) close(); };
  document.body.appendChild(ov);
}
