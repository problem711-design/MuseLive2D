# アバターデータ設計

## 棲み分け

- **モーションID**（`salute` / `wave` / `double-peace` 等）は共通の語彙。
  Muse 側のタグ・cue はこのIDで指定する。
- **フレーム素材**はキャラクター固有なので、アバターパッケージ側に置く。
  同じモーションIDでもアバターごとに絵が違う。
- **アバター**は `avatar.json` で「使えるモーション」を宣言する。
  宣言に無いモーションは引かず、`fallbacks` を辿って代替する。
  代替も無ければ何も再生しない（エラーにしない）。

新規アバター追加 = `public/avatars/<id>/` に `avatar.json` と素材を置き、
`public/avatars/index.json` に1行足す。
モーションセット追加 = そのアバターの `motions` に項目とフレームを足す。
他のアバターには影響しない。

## パッケージ構成

```
public/avatars/
  index.json                  # アバター一覧（id / label / motions）
  <avatar-id>/
    avatar.json               # 宣言（下記）
    base.png                  # 立ち絵
    base-noarms.png           # 腕消し立ち絵（モーション再生中の土台）
    motions/<motion>_<n>.png  # 腕フレーム（切り抜き済み、オフセット付き）
```

素材は切り抜き＋最適化して置く（オリジナル原寸はリポジトリに入れない）。
現行 `operator-01` は半分サイズ（352×704）で合計約1.6MB。

## avatar.json

```json
{
  "schema": 1,
  "id": "operator-01",
  "label": "オペレーター",
  "stage": { "width": 352, "height": 704 },
  "base": "base.png",
  "baseNoArms": "base-noarms.png",
  "motions": {
    "salute": {
      "label": "敬礼",
      "frames": [{ "file": "motions/salute_1.png", "x": 0, "y": 0, "w": 0, "h": 0 }],
      "frameMs": 120,
      "holdMs": 600
    }
  },
  "fallbacks": { "salute": "wave" }
}
```

`x` / `y` / `w` / `h` はステージ座標でのフレーム配置。

## 配信（ブリッジ経由）

スマホは GitHub から直接引かず、PC ブリッジから取得する
（将来リポジトリが非公開化してもスマホ側の対応が不要）。

- `GET /api/avatars` — 一覧＋現在の選択（モーション宣言付き）
- `POST /api/avatar` — 現在のアバター切替（`avatar_changed` を SSE 配信）
- `GET /api/avatars/{id}` — ダウンロード用マニフェスト
  （宣言＋ファイル一覧＋サイズ＋SHA-256）
- `GET /api/avatars/{id}/files/{path}` — ファイル本体

認証は既存方式に合わせる（PC: local token / スマホ: phone token または派生Cookie）。
スマホはマニフェストのハッシュを全ファイル照合してから追加する。

## 再生方式

土台（腕消し立ち絵）は常時不透明で固定し、フレーム遷移は
次フレームを不透明で下に置いて前フレームだけフェードアウトさせる。
両方向クロスフェードは中間の合成不透明度が落ちて裏の髪が透けるため禁止
（モーションチェック Space で実証済み）。


## 画像素材の配布形式（.png.b64）

GitHubコネクタのsnapshot pushがバイナリを送れないため、リポジトリ上では
アバター画像を `*.png.b64`（base64テキスト）で保持する。PC側は
`update-from-github.bat` が更新時に `.png` へ復元する。手動で復元する場合は
base64デコードして同名の `.png` に書き出すこと。素材を差し替えたら
`.png.b64` も再生成すること。

## Cubismモデル（kind: "cubism"）

本物の Live2D Cubism モデル（.moc3）もアバターとして切り替えられる。
宣言は `kind: "cubism"` と `model`（model3.json への相対パス）を持ち、
モーションはフレームの代わりに `cubismIndex`（model3.json 内の通し番号）で宣言する。
待機モーションは `idleMotion`（motions のキー）で宣言し、モーション終了後と
表示開始時にそこへ戻す（省略時は `idle` / `*-idle` を探す）。model3.json に
待機グループ "Idle" が無いモデルは、これが無いと終了時のポーズで止まる。
表示は PixiJS + pixi-live2d-display（MIT）を CDN から遅延読み込みする。
Cubism Core は Live2D 社のプロプライエタリ・ランタイムのため
リポジトリへ同梱せず、公式 CDN（cubism.live2d.com）から読み込む。
オフラインで使いたい場合は Cubism SDK for Web から
`live2dcubismcore.min.js` を取り出して `public/live2dcubismcore.min.js`
へ置く（gitignore 済み。あれば CDN より優先される）。

### ハル（受付バージョン）の配置手順

公式サンプル素材は再配布を避けるためリポジトリに入れていない
（`public/avatars/haru-greeter/runtime/` は gitignore 済み）。
使う場合は各自で公式ページからダウンロードし、ZIP 内の
`runtime/` フォルダの中身をそのまま
`public/avatars/haru-greeter/runtime/` へ置く。
更新バッチ（robocopy）は削除を行わないため、配置済み素材は更新後も残る。
配置後は `update-and-build.bat` で再ビルドすると dist へ入り、
スマホへもブリッジ経由でダウンロードできる（自分の端末への配信のみ）。
素材が無い状態でハルを選ぶと、読み込み失敗として現在のアバターを維持する。

ライセンス: ハルは Live2D オリジナルキャラクターで、一般ユーザー・
小規模事業者（直近売上1,000万円未満）は無償提供素材使用許諾＋
サンプルデータ利用規約への同意で商用・非商用とも利用可。
ただし素材そのものの再配布はしない（上記のローカル配置方式）。
SDK の出版許諾契約も一般ユーザー・小規模事業者は免除される
（拡張性アプリケーションを除く）。

### モーション説明と意味タグの割り当て

`motions.<id>.description` に動作の説明を持てる（対応表）。
ビューアのモーションチップ（ツールチップ含む）に出すのは
動作名 `label` だけ。`description` の全文は UI には出さず、
宣言とブリーフ（`~/workspace/chat-briefs/muse-talk.md`）に残して
Muse が番号と動きを確認する用に引く。ハル（受付）の1〜26番は
実機確認した対応表を宣言に登録済み
（`public/avatars/haru-greeter/avatar.json`）。

Cubism モデルは表情とモーションがセットで作られているため、
モーション再生中は表情タグのパラメータ上書きを止めて
モーション側の顔をそのまま出す（視線の顔角度・頷き等の波形も同様。
目玉追従と口パクは続ける）。モーションが無い文では表情タグで顔を作る。
差分アバターは従来通り表情＋モーションの組み合わせ。

意味タグの割り当ては宣言で持つ:

- `fallbacks`: 腕モーションタグ（共通語彙）→ そのアバターの近似モーション。
  ハルは `thinking→haru-m03`、`clasped→haru-m23`、`point-front→haru-m06`、
  `thumbs-up→haru-m22`、`guts→haru-m21`、`wave/stretch→haru-m12`、
  `salute→haru-m08`。等価物が無いもの（ピース系）は割り当てず無再生。
- `expressionMotions`: 表情タグ単独（モーション指定なし）の文で引く
  モーション。ハルは `laugh→haru-m21`、`angry→haru-m24`、`sad→haru-m26`、
  `surprised→haru-m05`、`shy→haru-m18`。頻出する穏やかな表情
  （`smile` / `relieved` / `nervous`）は割り当てず顔だけ変える。

番号指定（`[haru-m12]` 等）は従来通りそのまま使える。

### ずんだもんの配置手順

ずんだもん（Cubism 5.0、moc3 ver5）は公式 CDN の Cubism Core 5.1.0 で
そのまま読める（Core のローカル配置は不要）。素材は再配布を避けるため
リポジトリに入れていない（`public/avatars/zundamon/runtime/` は
gitignore 済み）。使う場合は公式ページからダウンロードし、ZIP 内の
`runtime/` フォルダの中身をそのまま
`public/avatars/zundamon/runtime/` へ置く。配置後は
`update-and-build.bat` で再ビルドすると dist へ入り、スマホへも
ブリッジ経由でダウンロードできる（自分の端末への配信のみ）。
素材が無い状態でずんだもんを選ぶと、読み込み失敗として
現在のアバターを維持する。

ライセンス: ずんだもんは社外ライセンスキャラクターで、
「東北ずん子・ずんだもんプロジェクト キャラクター利用の手引き」
（https://zunko.jp/guideline.html）が適用される。非商用は事前申請なしで
利用でき、東北6県の企業・個人事業主・クリエイターは商用も無料。
イメージを損なう利用・政治・宗教まわりは禁止。素材そのものの
再配布はしない（上記のローカル配置方式）。

モーション23本（全身18＋顔5）は名前付きで、宣言
`public/avatars/zundamon/avatar.json` に動作名ラベルと説明を登録済み
（`zunda-wave` / `zunda-think` 等のタグで引ける。宣言IDはブリッジが
タグ辞書へ自動取り込みする）。待機モーションが無く、素材上は
全モーションがループ仕様のため、宣言の `durationMs`（1周の長さ）を
過ぎたらパラメータをデフォルト値へフェードさせてニュートラルへ戻す。

モデルキャンバス（1082×1594）は上部に大きな余白があり絵柄が下寄りの
ため、宣言の `view`（絵柄の中心と範囲の割合）で配置を合わせている。
モーション終了時は宣言表情（ポーズ含む）も解除してデフォルトへ戻す
（ポーズが残ると表情マネージャが腕パラメータを書き戻し、復帰を
打ち消すため）。

表情ファイル32種（表情19＋ポーズ13）も宣言の `expressions` に
タグID→表情名で登録済み（`zunda-exp-angry` / `zunda-pose-cross` 等）。
チップにも動作名ラベルで並び、クリックで適用できる。解除は
表情ボタンの「通常」から（ニュートラル表情ファイルが無いため
表情リセットで戻す）。表情ファイルは1つだけ適用される仕様のため、
顔の表情とポーズは同時には重ねられない。

意味タグの割り当て: `fallbacks` は
`thinking→zunda-think`、`point-front→zunda-point`、`wave→zunda-wave2`、
`thumbs-up→zunda-yes`、`guts→zunda-wave3`、`stretch→zunda-wave`、
`salute→zunda-point3`（ピース系・手を組むは等価物が無く無割り当て）。
`expressionMotions` は `laugh→zunda-laugh`、`angry→zunda-angry`、
`sad→zunda-face-sad`、`surprised→zunda-face-surprise`、
`shy→zunda-face-shy`。`smile` / `relieved` / `nervous` は顔だけ変える。
