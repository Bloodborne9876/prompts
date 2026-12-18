'use strict';
// 起動 (最後に読む)。ほかの js は関数・状態の宣言とイベントの登録だけにし、起動時に動かす処理はここに置く

loadAll().catch(e => { status('読込エラー'); $('welcome').innerHTML = `<p>読込エラー: ${e.message}</p>`; });
document.querySelector('.tabs button').click();
api.get('/api/progress').then(p => { if (p.running) pollProgress(); }).catch(() => {});
api.get('/api/ping').then(p => { if (p.canRestart) $('restartBtn').style.display = ''; }).catch(() => {});
loadModels();
