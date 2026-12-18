'use strict';
// ============================================================
// ヘルプ（各画面の ❓ ボタン → モーダル）
// ============================================================
const HELP = {
  llm: `<h2>🤖 LLM作成タブ</h2>
    <p>自然文の依頼をローカルLLM（Strata など OpenAI 互換サーバー）に送り、返ってきた下書きを確認・修正してから登録します。</p>
    <h3>画面の見方</h3>
    <ul>
      <li><b>上</b>: 何を作るか（🎬 シチュ / 👤 キャラ / 👗 服装）を選ぶ。右端は接続中の LLM（クリックで接続の設定）</li>
      <li><b>左</b>: その種類の依頼一覧（新しい順）。状態は 未作成 / 作成中 / 未登録 / 登録済み。登録済みは既定で隠す</li>
      <li><b>右</b>: 選んだ依頼を上から順に進める
        <ol>
          <li><b>① 依頼する</b>: ルール・キャラ・服装・状況などを入れて <b>🤖 LLM で作成</b>。シチュは「案の数」で同じ依頼から複数案を作れる（2案目以降は一覧に並ぶ）。<b>📚 前の指示を呼び出す</b>で登録した指示・送信履歴を読み込める</li>
          <li><b>② 結果を直す</b>: 返ってきた下書きはすべて手で直せる。⚠ = タグ辞書（tagcomplete の danbooru.csv）に無いタグ。モデルに効かないことが多いので、近い候補を押して差し替える／「辞書で探す」で打って差し替える／✕ で消す／固有名など意図したものは「このまま」。⛔ = 除外したタグ / ℹ = 別名の置き換えなど（件数をクリックで一覧）</li>
          <li><b>③ 使う</b>: <b>📝 登録</b>で characters.json / situations.json に追加。<b>🎨 画像を生成</b>でフリー生成キューへ（シチュは variations を上から全コマ、×枚はコマごと）。「作成したら自動で生成」で ① の作成後にそのまま積む。<b>🧪 フリーで試す</b>でフリータブに入れる</li>
        </ol>
      </li>
      <li>依頼は <code>data/llm_requests.json</code> に自動保存され、再読込しても残ります。⧉ 複製で同じ入力の新しい依頼を作れます</li>
    </ul>
    <h3>💬 チャット</h3>
    <ul>
      <li>依頼とは別に、LLM と自由に会話できます（タグの相談・シチュの案出し・英訳など）。Ctrl+Enter で送信、■ 停止で途中まで残して止める</li>
      <li><b>🧭 前提</b>: その会話のシステムプロンプト。＋ 新しい会話は今の会話の前提を引き継ぐ</li>
      <li>返答の <b>🧪 フリーへ</b> でフリータブのプロンプト欄に入れる（返答の一部を選択してから押すとそこだけ）。<b>↻ 作り直す</b> / <b>✎ 書き直す</b> で会話をやり直せる</li>
      <li>接続先・モデルは依頼と同じ（⚙）。温度・最大トークンは settings の <code>llm.chat</code>（<code>temperature</code> / <code>maxTokens</code>）で会話用に上書きでき、無ければ <code>llm</code> と同じ。ローカルLLM のときは画像生成と GPU を譲り合います。会話は <code>data/llm_chats.json</code> に保存</li>
    </ul>
    <h3>⚙ ルール・指示・接続</h3>
    <ul>
      <li><b>ルール</b>（= システムプロンプト、LLM に毎回渡す決まり事）を種類ごとに複数登録し、① の「ルール」で選ぶ。「標準」は <code>data/llm/&lt;種類&gt;.md</code> の <code>## system</code>。登録したルールは標準を丸ごと置き換えるので、「＋ 新規（標準ルールから）」で作って決まり事を書き足すのがおすすめ。<code>{{変数}}</code> も置換され、末尾に JSON 出力の固定規則が自動で付きます</li>
      <li><b>登録した指示</b>: ① の「💾 この指示を登録」や送信履歴の「💾 登録」で名前を付けて保存したもの。<b>送信履歴</b>: LLM に送った指示（状況・コマ数・カテゴリ / 作品名・キャラ名・補足 / 服装の説明）が自動で残る。保存先は <code>data/llm_prompts.json</code> / <code>data/llm_history.json</code></li>
      <li><b>接続</b>: 設定タブの <code>llm</code>（<code>baseUrl</code> 既定 <code>http://127.0.0.1:8080/v1</code> / <code>model</code> / <code>temperature</code> / <code>maxTokens</code> / <code>timeoutSec</code> / <code>variationCount</code>）。<b>☁ OpenRouter を使う</b>で送信先が <code>llm.openrouter</code> に切り替わります（API キーは git に入らない <code>data/secrets.json</code> の <code>openrouterApiKey</code> か環境変数 <code>OPENROUTER_API_KEY</code>）。OpenRouter 使用中は GPU を使わないので画像生成と並行して送れます</li>
    </ul>`,
  variations: `<h2>variations の使われ方</h2>
    <p><b>1行 = 1パターンのポーズ／差分</b>のリストです。シチュエーションの中で「変化する部分」を行ごとに列挙します。</p>
    <h3>生成時の合成</h3>
    <pre>品質ヘッダ
キャラbase, 服装
表情, base, ★variations の1行★, commonTail</pre>
    <p><code>base</code>（全画像共通）＋ <code>variations の1行</code>（その画像固有）が合体して1枚分のプロンプトになります。</p>
    <h3>どの行が選ばれるか（レシピ step の variation 列）</h3>
    <ul>
      <li><b>cycle</b>（既定）: 上から順に使い、末尾まで行くと先頭に戻る。<br>例) 3行・10枚 → 1,2,3,1,2,3,1,2,3,1</li>
      <li><b>random</b>: 毎回ランダムに1行</li>
    </ul>
    <h3>base と variations の使い分け</h3>
    <ul>
      <li>全パターン共通にしたいタグ → <b>base</b></li>
      <li>パターンごとに変えたいポーズ・構図 → <b>variations</b> の各行</li>
    </ul>
    <p>行内に <code>{a|b}</code> や <code>__wildcard__</code> を書くと、生成のたびにさらにランダム展開されます（同じ行でも絵が変わる）。</p>
    <p class="hint">「📝 シチュエーション化」で追記すると、採用タグが variations の末尾に1行追加されます。育てるほど引き出しが増えます。</p>`,

  situations: `<h2>シチュエーションタブ</h2>
    <p>キャラ非依存の「シーン定義」を編集します。生成時に任意のキャラ・服装・品質ヘッダと再合成されます。</p>
    <ul>
      <li><b>base</b>: そのシチュ共通のタグ</li>
      <li><b>variations</b>: パターン別のポーズ集（詳細は variations の ❓ 参照）</li>
      <li><b>カテゴリ</b>: 分類（候補は設定タブの <code>situationCategories</code> で編集）。一覧の並びにも使われる</li>
      <li><b>既定の服装/表情/サイズ</b>: レシピ側で未指定のときに使われる初期値</li>
      <li><b>追加ネガティブ</b>: このシチュだけに足すネガティブ（例: <code>text, watermark</code>）</li>
      <li><b>メモ</b>: 運用ノート。生成には使われない</li>
    </ul>
    <p>保存で <code>data/situations.json</code> に書き込まれます。</p>`,

  recipes: `<h2>レシピタブ</h2>
    <p>「キャラ × step（シチュエーション）」で1作品ぶんを一括生成する設計図です。</p>
    <h3>step 行</h3>
    <ul>
      <li><b>枚数</b>: その step で生成する枚数。variations から cycle/random で選ばれる</li>
      <li><b>服装状態</b>: 選択した状態のタグを服装ブロック（キャラbase+服装の直後）に追加するセレクト。ここでの選択は step 全体の既定値で、「途中の行から状態を変える」ようにしたい場合は 🔬 で行ごとに上書きする。選択肢そのもの（キー・表示名・追加されるタグ）は<b>設定タブ</b>の JSON にある <code>clothesStateTags</code> で自由に追加・編集できる。例:
        <pre style="margin:4px 0">"clothesStateTags": {
  "wet":   { "label": "💧 濡れ",   "tag": "wet clothes" },
  "dirty": { "label": "🟤 汚れ",   "tag": "dirty clothes" }
}</pre>
        <code>label</code> がレシピ画面のセレクトに表示される名前、<code>tag</code> が選んだ時に実際にプロンプトへ追加される内容。キーを増やせばセレクトの選択肢も自動的に増える（コード側の変更は不要）</li>
      <li><b>variation</b>: cycle（順番）/ random（毎回ランダム）</li>
      <li><b>シード列</b>: 一括（上の設定に従う）/ 固定 / INC（行内+1）/ 乱</li>
    </ul>
    <h3>シード（一括）</h3>
    <ul>
      <li><b>ランダム</b>: 毎回バラバラ</li>
      <li><b>固定</b>: 全画像同じシード</li>
      <li><b>インクリメント</b>: 通しで +1（レシピ全体を再現可能）</li>
    </ul>
    <h3>ボタン</h3>
    <ul>
      <li><b>🧪</b>(行): その行だけ枚数ぶんテスト生成 → <code>output/作品名/_test/</code></li>
      <li><b>🔬</b>(行): variation を1行ずつ展開。その場でテキスト編集・追加・削除ができ、🧪/▶ を押すと自動で situations.json に保存してから生成（シチュエーションタブに移動しなくてよい）。各行に表情セレクト・服装状態セレクトがあり、行ごとに上書きできる（例: 表情は前半は微笑み、後半は驚き／服装状態は前半は通常のまま、4行目以降だけ濡れにする、など）。服装状態セレクトの「継承」は「この行では上書きしない＝左のstep側セレクトの設定をそのまま使う」という意味。優先順位は <b>行の上書き &gt; step の設定 &gt; なし</b>。行の上書きはこのレシピだけに保存され、situations.json 側は変わらない</li>
      <li><b>📄 DryRun</b>: 全プロンプト＋シードをプレビュー表示（生成しない）</li>
      <li><b>🔍 API生データ</b>: 直近にWebUIへ送った生リクエストJSON</li>
      <li><b>▶ 本生成</b>: 保存して全 step 生成</li>
      <li><b>⏩ 再開</b>: 既存ファイルをスキップして続行 / <b>⏹ 停止</b>（実行中の中断＋待機中キュー全破棄）</li>
    </ul>
    <p class="hint">🧪/▶/⏩ などの生成系ボタンは生成中でも続けて押せます。実行中は待機キューに積まれ、上から順に消化されます（フリータブと共通のキュー。サーバー再起動で消えます）。</p>
    <p class="hint">出力ファイル名は <code>YYYYMMDD_HHMMSS_シード値_ハッシュ8桁.png</code> に統一されています。</p>`,

  free: `<h2>フリータブ</h2>
    <p>レシピを使わず、プロンプトを直接打って生成する WebUI 的なモードです。構図やタグの試行錯誤に使います。</p>
    <ul>
      <li><b>プロンプト/ネガティブ</b>: タグ補完対応（日本語1文字・英語2文字〜）</li>
      <li><b>枚数</b>: シードを +1 しながら連番生成</li>
      <li><b>Ctrl+Enter</b>: 生成キューに追加</li>
      <li><b>生成キュー</b>: 生成中でも続けて追加でき、上から順に消化されます。待機中の項目は一覧の ✕ で個別取り消し、<b>⏹ 停止</b>は実行中の中断＋キュー全破棄（キューはサーバー再起動で消えます）</li>
      <li><b>📝 シチュエーション化</b>: 今のプロンプトをシチュエーションに登録（キャラ・品質・服装・表情タグは自動で除外候補に）</li>
      <li><b>スタイル（よく使う）</b>: 名前付きの ポジ+ネガ を保存し、適用位置（末尾/先頭/カーソル）を選んで現在のプロンプトに追記。WebUI の style と同じ。<code>data/styles.json</code> に保存</li>
    </ul>
    <p>出力先は <code>output/_free/YYYYMMDD/</code>、ファイル名は <code>YYYYMMDD_HHMMSS_シード値_ハッシュ8桁.png</code>。</p>
    <h3>シチュエーション化の差分採用</h3>
    <p>2回目以降は<b>前回プロンプトとの差分（今回追加・変更したタグ）だけを自動採用</b>します。ベースから数タグ足して育てる作業向け。モーダル上部の「全採用 / 全除外 / 差分のみ」で切替できます。</p>`,

  gallery: `<h2>ギャラリータブ</h2>
    <p><code>output/</code> 配下の生成画像をサムネイル一覧で確認します。設定タブの <code>galleryExtraDirs</code>（例: <code>[{"name": "旧作", "path": "D:\\\\old_output"}]</code>）に追加すると、output/ 以外のフォルダも横断して表示できる（フォルダ選択には <code>[名前] フォルダ名</code> の形で並ぶ）。</p>
    <ul>
      <li><b>フォルダ別に表示</b>: 既定はオフ＝全フォルダの画像をまとめて表示。チェックを入れるとフォルダ▼が現れ、1フォルダだけに絞り込める</li>
      <li><b>フォルダ▼ / 日付</b>: 表示する作品フォルダ（「フォルダ別に表示」時のみ）と更新日で絞り込み（既定は当日）。「全日付」で解除</li>
      <li><b>検索</b>: ファイル名で絞り込み</li>
      <li>サムネイルクリック: 拡大表示（◀/▶ボタン・矢印キー・画像の左右クリックで前後の画像に移動）</li>
      <li><b>表示中の非Hiresを削除</b>: 現在の絞り込み表示の中から、Hires fix を使わずに生成された画像だけを一括削除（要確認）</li>
    </ul>
    <h3>📊 スコア・似た画像（ボタンで開閉）</h3>
    <p>CLIP で画像ごとに「見栄え」（良い絵/悪い絵を表す文との近さの差）と「一致」（画像とプロンプトの近さ ×100）を出し、並び替え・絞り込み・似た画像のまとめに使う目安。<b>手や顔の崩れは分からない</b>ので、消す前に目で確かめる。計算結果は <code>output/.image_scores.npz</code> にキャッシュする（画像が書き換わったら計算し直し）。</p>
    <ul>
      <li><b>📊 表示中を計算</b>: 表示中の画像のうち未計算の分を計算する。初回は CLIP モデル（既定 <code>openai/clip-vit-large-patch14</code>、約 1.7GB）をダウンロードする。LLM の実行中は待つ</li>
      <li><b>並び / 見栄え下限</b>: スコア順に並べる。下限を入れると未満の画像と未計算の画像を隠す</li>
      <li><b>似た画像をまとめる</b>: 「似ている度」以上似ている画像を1グループにし、見栄えスコア最大の1枚だけ表示する（既定 0.96 = ほぼ同じ構図、0.92 = 同じ場面の別ポーズまで、0.88 = 同じキャラ・シチュ全体）。×N で全部表示。「代表以外を削除」はまとめた残りを一括削除（要確認）</li>
      <li>設定は settings.json の <code>scoring</code>（<code>model</code> / <code>device</code>: auto・cuda・cpu / <code>auto</code>: true で生成直後に計算 / <code>similarThreshold</code> / <code>aestheticPositive</code>・<code>aestheticNegative</code>: 見栄えの判定に使う文）</li>
    </ul>
    <h3>🎯 狙いタグ確認（ボタンで開閉）</h3>
    <p>WD14 タガー（CPU で動く。1枚 1〜2 秒）が絵から読み取ったタグと、プロンプトのタグを突き合わせる。確かめるのはタガーが知っているタグだけ（品質タグ・キャラ名・語彙に無いタグは数えない）。結果は <code>output/.image_tags.json</code> にキャッシュする。</p>
    <ul>
      <li><b>🎯 表示中を確認</b>: 表示中の画像のうち未確認の分を確かめる（途中でも 30 秒ごとに結果を読み直す）</li>
      <li><b>表示</b>: 出なかったタグあり / 3割以上が出なかった / 全部出た / 未確認 で絞り込む。カードに「外れ 3/15: …」と出る（マウスを載せると読み取りの確率）</li>
      <li><b>出なかったタグ</b>: そのタグを書いたのに出なかった画像だけにする。雲のタグをクリックしても入る。LLM で作ったコマ（立つ → 座る → おじぎ）が描けているかの確認向け</li>
      <li>表情・気分のタグ（embarrassed など）は絵に出ていても読み取られにくい。確かめないタグは settings.json の <code>tagger.ignore</code> に書く。しきい値は <code>tagger.threshold</code>（既定 0.35）</li>
    </ul>
    <h3>🏷 タグ検索（常用ではないので既定は非表示。ボタンで開閉）</h3>
    <p>フォルダ/日付/ファイル名で絞り込んだ「表示中」の画像だけが対象（output/ 全体は毎回走査しない）。PNG のプロンプトから抽出したタグは <code>output/.gallery_index.json</code> にキャッシュされ、次回以降は変更のあった画像だけ読み直す。反映がおかしい時だけ「♻ 再構築」でキャッシュを作り直す。</p>
    <ul>
      <li><b>タグ雲</b>: 表示中の画像で出現数の多いタグ順に一覧表示。クリックで 1回目=含む(AND) → 2回目=除外(-tag) → 3回目=解除</li>
      <li><b>検索欄</b>: <code>a, b, -c</code> のようにカンマ区切りで直接入力も可（含む=AND、<code>-tag</code>/<code>!tag</code>=除外）。チップ操作と検索欄は連動</li>
      <li><b>チップの✕ / 非表示タグ欄</b>: <code>best quality</code> のように常にほぼ全部の画像に付いているタグはタグ雲に出しても邪魔なので、常時非表示に登録できる（ブラウザに保存、初回は品質ヘッダのタグを自動で非表示化）</li>
    </ul>
    <h3>カードのボタン</h3>
    <ul>
      <li><b>🔍</b>: ポジ/ネガ/パラメータを表示（コピー可）</li>
      <li><b>➕</b>: プロンプト・シードをフリータブにコピーして移動</li>
      <li><b>📝</b>: そのプロンプトをシチュエーション化</li>
      <li><b>⬇</b>: メタデータ（プロンプト等）を除去してダウンロード</li>
      <li><b>左上チェック</b>: 選択して「選択削除」で一括削除（元に戻せません）</li>
    </ul>`,
};

function showHelp(key) {
  const body = HELP[key];
  if (!body) return;
  const ov = document.createElement('div');
  ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.80);z-index:170;display:flex;align-items:center;justify-content:center';
  ov.onclick = e => { if (e.target === ov) ov.remove(); };
  const boxEl = document.createElement('div');
  boxEl.className = 'help-modal';
  boxEl.style.cssText = 'background:var(--bg2);border:1px solid var(--border);border-radius:10px;padding:24px 28px;max-width:680px;width:92vw;max-height:86vh;overflow-y:auto;position:relative;line-height:1.7';
  boxEl.innerHTML = `<button class="ghost" style="position:absolute;top:12px;right:12px;padding:2px 10px">✕</button>` + body;
  boxEl.querySelector('button').onclick = () => ov.remove();
  ov.appendChild(boxEl);
  document.body.appendChild(ov);
}
// 委譲: data-help を持つ要素のクリックでヘルプを開く
document.addEventListener('click', e => {
  const btn = e.target.closest('.help-btn');
  if (btn) { e.preventDefault(); e.stopPropagation(); showHelp(btn.dataset.help); }
});
