'use strict';
// ============================================================
// 表情タブ
// ============================================================
let curFace = null;
function renderFaceList() {
  const q = $('fFilter').value.toLowerCase();
  const list = $('fList'); list.innerHTML = '';
  faces.forEach(f => {
    if (q && !`${f.name} ${f.id}`.toLowerCase().includes(q)) return;
    const d = document.createElement('div');
    d.textContent = f.name; d.title = `${f.id}\n${f.tags}`;
    if (f === curFace) d.classList.add('sel');
    d.onclick = () => { saveFaceForm(); curFace = f; renderFaceList(); renderFaceDetail(); };
    list.appendChild(d);
  });
}
$('fFilter').oninput = renderFaceList;

function renderFaceDetail() {
  const f = curFace; if (!f) return;
  $('fId').value = f.id; $('fName').value = f.name || ''; $('fTags').value = f.tags || '';
}
function saveFaceForm() {
  const f = curFace; if (!f) return;
  const id = $('fId').value.trim();
  if (id && slugOk(id)) f.id = id;
  f.name = $('fName').value.trim() || f.name;
  f.tags = $('fTags').value.trim();
}
['fId','fName','fTags'].forEach(id => $(id).addEventListener('change', () => { saveFaceForm(); renderFaceList(); }));

wireCrud({
  newBtn: 'fNew', dupBtn: 'fDup', delBtn: 'fDel',
  arr: () => faces, setArr: a => faces = a,
  cur: () => curFace, setCur: v => curFace = v,
  saveForm: saveFaceForm, renderList: renderFaceList, renderDetail: renderFaceDetail,
  makeNew: () => ({ id: 'face_' + Date.now() % 100000, name: '新規表情', tags: '' }),
  dupTransform: obj => { obj.id += '_copy'; obj.name += ' (複製)'; },
  delMsg: item => `表情「${item.name}」を削除しますか？`,
});
$('fSave').onclick = async () => {
  saveFaceForm();
  const dup = dupId(faces);
  if (dup) { alert(`id が重複しています: ${dup}`); return; }
  await api.put('/api/data/faces', { faces });
  status('faces.json を保存しました');
  renderFaceList(); renderSituList(); renderSteps();   // 各selectの選択肢を更新
};
