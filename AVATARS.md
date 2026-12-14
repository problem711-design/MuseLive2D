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
