# Muse Live2D アバター + 音声ブリッジ

現在はビューア（表情・モーション・手/ポーズ差分・口パク）と音声ブリッジ
（`bridge/`、FastAPI 3ポート構成）＋スマホアプリ
（MuseVoiceBridge）で、Museと音声会話できる段階です。
起動は `start-live2d.bat`（毎回ビルドしてからブリッジ起動）。
更新は `update-from-github.bat`、ビューア再ビルドまで一括で行う場合は `update-and-build.bat`（どちらもブリッジ停止中に実行）。
設定は `bridge/config.json`（雛形: `bridge/config.example.json`）、
トークンは初回起動時に `bridge/secrets.json` へ自動生成されます。
前提環境: Node.js / uv / WSL2（musegadget）/ MioTTS / Tailscale。


PC↔スマホ↔Muse の共有約束事（API・SSE・タグ辞書・アバター宣言・認証境界）は [CONTRACT.md](CONTRACT.md) が正本（機械可読版 `contract.json`）。契約に触れる変更は MuseVoiceBridge 側のコピーも同時に更新すること。

## ボイスとロール（全チャット共通）

ロール（キャラ・口調）はチャット別ではなく**ボイス別**に決まる
（先輩決定 2026-12-14）。どのチャットでも、現在選択中のボイスに
合わせて口調を切り替える。

- 女ボイス（`muse`）選択時: 後輩キャラの女性口調（語尾だけ女性寄り）。
  どのチャットでも同じ。
- 男ボイス（`muse-male`）選択時: 同じ後輩キャラの男性口調。
  どのチャットでも同じ。
- 登録ボイスはプリセットごとに `role`（id / version / label /
  address_user / tone）を持てる。表示は「女性ボイス（後輩）」形式。
  role無し・不正なroleは既定ロール（後輩）に落ちる。
  再登録で role を省略すると既存の role を引き継ぐ
  （変えたい場合は role を明示する）。

### 現在ロールの照会手順（Muse側・全チャット共通）

返答前に、ブリッジの muse 向け経路で現在ボイス／ロールを確認し、
口調を合わせる。

- `GET /api/voice`（museポート 8766、Tailscale Serve 経由、
  Bearer は muse_token）→
  `{"current": "<preset id>", "presets": [...], "role": {...全文...}}`
- `current` が `muse` なら女性口調、`muse-male` なら男性口調。
  `role.id` / `role.version` が前回と変わっていたら `role.tone` を
  読み直す。変わっていなければ前回の口調のままでよい。
- 照会できない場合（ブリッジ停止中等）は、直近に確認できた口調を
  維持する（勝手に切り替えない）。
- 音声窓口チャットへは、ブリッジが発話ごとに
  `[voice-role: <role id> v<version> preset=<preset id>]` を添付する。
  これが付いている場合は照会の代わりにこの行で判断してよい。
- スマホ向け `GET /api/voice`（phoneポート）とスマホへの
  `voice_changed` イベントでは、role は id / version / label のみに
  絞られる（tone 等の指示文は表示側に渡さない）。

---

# Live2D風アバター ビューア（第1段階）

検証済みの12レイヤーPNGを Iki（@ikijs/engine 0.14.0 / @ikijs/format 0.14.0）で自動リグした
アバターをブラウザで表示するビューアです。第1段階の範囲は
「待機（瞬き・呼吸・ ambient sway）・ポインタ／ドラッグ追従」までです。
表情・モーション・音声反応・cue 制御はまだ配線していません（モデル側には
自動リグが用意した表情7種とモーション6種が宣言だけ入っています）。

## 動かし方（Windows PC）

前提：Node.js LTS（18以上）が入っていること。無い場合は https://nodejs.org から
LTS をインストールしてください（これが唯一の事前準備です）。

### 開発サーバで開く（手軽）

```
npm install
npm run dev
```

→ ブラウザで http://127.0.0.1:5173/ を開く。

### ビルドして開く

```
npm install
npm run build
npm run preview
```

→ ブラウザで http://127.0.0.1:4173/ を開く。
`dist/` フォルダだけを任意の静的サーバで配信しても動きます
（`dist/index.html` と `dist/model.iki` が本体です）。

## 操作

- ポインタをキャンバス上で動かす／ドラッグすると、視線と顔がついてきます
  （左パネルの「ポインタに視線・顔が追従」で無効化できます）。
- 「待機モーション」チェックを外すと瞬き・呼吸・揺れが止まります。
- 左パネルのスライダーはパラメータの上書きで、モーション合成→物理の後に
  最終段で適用されます。行をダブルクリックするとその項目の上書きが解除されます。
- 右パネルは主要パラメータのライブ値です。背景は暗／明を切り替えられます。

## 構成

- `public/model.iki` — 自動リグ済みモデル（アトラス埋め込み済み、約1.8MB）。
  `tools/rig.mjs` が `@ikijs/mcp` の `autoRigFromLayers` で生成します。
- `tools/make-bakes.mjs` — カスタムパーツ（ツインテール×2、首掛けヘッドセット）の
  ベイク（アンカーの実測変位場）を `tools/bakes.json` に生成します。
  リグを作り直すときは先にこちらを実行してください（`npm run rig:bakes` → `npm run rig`）。
- `src/main.ts` — ビューア本体。`IkiPlayer` + `IkiMotion` を
  `player.start()` の前に rAF ループへ積む構成です。

## 既知の特性（第1段階）

- 目は「白目＋虹彩＋まつ毛」が1枚絵のため、黒目だけを動かすパラメータ
  （ParamEyeBallX/Y）はモデルにありません。ポインタ追従は視線ターゲットに
  頭が追従する形で実現しています。黒目の単独移動が要る場合は、
  虹彩レイヤーを分けて再リグします。
- 閉眼（EyeOpen=0）では目全体が下辺のラインへ潰れます。中間（0.25付近）では
  半閉じの目として自然に見えます。瞬きの通過としては成立していますが、
  閉じまつ毛を線として残したい場合は閉眼用レイヤーが別途必要です。
- 首は独立パーツにせず顔レイヤーに含めたままです（仕様の neck 独立化は未実施）。
