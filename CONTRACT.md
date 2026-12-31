# 共有契約（PC ↔ スマホ ↔ Muse）

MuseLive2D（PCビューア＋ブリッジ）と MuseVoiceBridge（Android）の
共有約束事の正本。**正本は MuseLive2D 側のこのファイルと `contract.json`**。
MuseVoiceBridge 側には同一内容のコピーを置く。

## 更新手順

契約に触れる変更（APIパス・SSEイベント・ペイロードキー・タグ辞書・
アバター宣言形式・認証境界）をしたら、**同じ作業で両リポジトリの
`CONTRACT.md` と `contract.json` を両方更新**し、両側の契約テストを
通してからコミットする。片側だけの更新は禁止（コピーがずれたら
レビューで弾く。機械チェックは各リポジトリ内のみで、リポジトリ間の
同一性はこの手順で守る）。

- PC側テスト: `cd bridge && uv run python -m unittest discover -s tests`
  （`uv run` 前提。`httpx` を含むプロジェクト依存を解決した環境で実行する。
  `test_contract.py` がルート・イベント・タグ・宣言と契約の一致を見る）
- スマホ側テスト: `./gradlew testDebugUnitTest`
  （`ContractTest` が呼び出しパス・SSE処理・契約コピーの一致を見る）

## 通信面（サーフェス）と認証境界

ブリッジは3つの FastAPI アプリを別ポートで立てる。トークンは面ごとに別で、
ある面のトークンは他の面では通らない。

| 面 | ポート | クライアント | 認証 |
|---|---|---|---|
| local | 8765 | PCビューア | localhost のみ＋`local_token`（`/api/local-auth` で配布、Host検証あり。health/wav は localhost のみでトークン不要） |
| muse | 8766 | Muse VM／シロ（課長側Muse） | `muse_token`＋localhost/Tailscale IP（`allowed_muse_ips` 設定時はその範囲）。シロは用途限定の `peer_token`（下記） |
| phone | 8767 | Android／スマホWebView／MuseCityスペース | `phone_token`（Bearer、一部GETは `?token=` 可）。GET系の一部は派生Cookieでも可。MuseCityスペースは用途限定の `space_token`（下記） |

派生Cookie `muse_avatar_session` は `phone_token` から導出した用途限定値で、
生トークンは入れない。WebViewのサブリソース（ビューア資産・WAV・SSE・
アバター取得）にヘッダを付けられないためのもので、**GET系のみ**許可する。
状態を変えるPOST（voice/route/jiritsu/talk/stop/avatar/approval応答/
playback_started/heartbeat）は常に `phone_token` 本体が要る
（talk のみ `space_token` でも可。下記）。
`/avatar/...` への初回アクセス（Bearer付き）でCookieが発行される。

`space_token` は MuseCity スペース専用の用途限定トークンで、phone面の
`GET /api/health`・`GET /api/chats`・`GET /api/roles`・`POST /api/talk`・
`GET /api/recent` のルートだけ通る。`space_token` 時は公開範囲の絞り込みが入る（下記）。
他のphone面ルートでは401。`secrets.json` に無ければ起動時に自動生成され、
既存トークンは保持される。

`peer_token` はシロ（課長側Muse）専用の用途限定トークンで、muse面の
`POST /api/speak/prepare`・`POST /api/speak-audio`・`POST /api/chats/sync`
のルートだけ通る。他のmuse面ルートでは401。発話範囲は住人表で
`role="shiro"` かつ `mode="fixed"` のチャット、または
`resident_id="shiro"` 指定だけに絞られ、それ以外（他ロール・未登録・
未設定チャット、他住人の `resident_id`）は403。未登録チャットは
発話時に自動登録されず、シロ側が `POST /api/chats/sync` で課長側
チャット一覧を定期syncして登録する。peer経由のsyncで登録・更新できる
のは `role="shiro"` のエントリのみ（name/mode/preset/avatar/roleだけ反映）。
他ロールエントリの混入・他ロール既存登録の上書きは全体403で部分適用
なし。syncに含まれない既存登録は削除・変更されない。接続元IPの許可リストは
`allowed_peer_ips` で `allowed_muse_ips` と分離する（空ならTailscale IP判定のみ）。
`secrets.json` に無ければ起動時に自動生成され、既存トークンは保持される。
発話ログには認証種別（muse / peer）が残る。

## APIルート


### local（8765）

| メソッド | パス | 認証 |
|---|---|---|
| GET | `/api/health` | localhost |
| GET | `/api/local-auth` | localhost+host |
| GET | `/api/channels` | local_token |
| GET | `/api/voice` | local_token |
| POST | `/api/voice` | local_token |
| GET | `/api/route` | local_token |
| POST | `/api/route` | local_token |
| GET | `/api/jiritsu` | local_token |
| POST | `/api/jiritsu` | local_token |
| POST | `/api/talk` | local_token |
| POST | `/api/stop` | local_token |
| POST | `/api/shutdown` | local_token |
| GET | `/api/events` | local_token |
| GET | `/api/wav/{filename}` | localhost |
| GET | `/api/avatars` | local_token |
| POST | `/api/avatar` | local_token |
| GET | `/api/avatars/{avatar_id}` | local_token |
| GET | `/api/avatars/{avatar_id}/files/{rel_path:path}` | local_token |
| POST | `/api/playback_finished` | localhost |
| GET | `/api/chats` | local_token |
| GET | `/api/roles` | local_token |
| PUT | `/api/chats/{chat_id}` | local_token |
| DELETE | `/api/chats/{chat_id}` | local_token |

### muse（8766）

| メソッド | パス | 認証 |
|---|---|---|
| POST | `/api/speak` | muse_token |
| POST | `/api/speak/prepare` | muse_or_peer_token |
| POST | `/api/speak-audio` | muse_or_peer_token |
| GET | `/api/chats` | muse_token |
| POST | `/api/chats/sync` | muse_or_peer_token |
| GET | `/api/roles` | muse_token |
| POST | `/api/roles/sync` | muse_token |
| PUT | `/api/chats/{chat_id}` | muse_token |
| GET | `/api/voice` | muse_token |
| POST | `/api/voice` | muse_token |
| POST | `/api/voice/register` | muse_token |
| DELETE | `/api/voice/{preset_id}` | muse_token |
| POST | `/api/approval` | muse_token |
| GET | `/api/approval/{approval_id}` | muse_token |

### phone（8767）

| メソッド | パス | 認証 |
|---|---|---|
| GET | `/api/health` | phone_or_space_token |
| POST | `/api/heartbeat` | phone_token |
| POST | `/api/playback_started` | phone_token |
| POST | `/api/playback_finished` | phone_token_or_cookie |
| GET | `/api/events` | phone_token_or_cookie |
| GET | `/api/wav/{filename}` | phone_token_or_cookie |
| GET | `/api/voice` | phone_token_or_cookie |
| POST | `/api/voice` | phone_token |
| GET | `/api/route` | phone_token_or_cookie |
| POST | `/api/route` | phone_token |
| GET | `/api/jiritsu` | phone_token_or_cookie |
| POST | `/api/jiritsu` | phone_token |
| GET | `/api/channels` | phone_token_or_cookie |
| POST | `/api/talk` | phone_or_space_token |
| POST | `/api/stop` | phone_token |
| POST | `/api/approval/{approval_id}/respond` | phone_token |
| GET | `/api/avatars` | phone_token_or_cookie |
| POST | `/api/avatar` | phone_token |
| GET | `/api/avatars/{avatar_id}` | phone_token_or_cookie |
| GET | `/api/avatars/{avatar_id}/files/{rel_path:path}` | phone_token_or_cookie |
| GET | `/avatar/{asset_path:path}` | phone_token_or_cookie |
| GET | `/api/chats` | phone_or_space_token_or_cookie |
| GET | `/api/roles` | phone_or_space_token_or_cookie |
| GET | `/api/recent` | phone_or_space_token |
| PUT | `/api/chats/{chat_id}` | phone_token |
| DELETE | `/api/chats/{chat_id}` | phone_token |

主なリクエスト/レスポンス:

- `POST /api/speak`（muse）: `{text, turn_id?, expression?, motion?, handL?, handR?, pose?, chat_id?, chat_name?, resident_id?}`。`resident_id` が既知の住人なら対応表より優先してその住人の声で解決し、未登録チャットでも発話できる（MuseCity雑談用）。それ以外は `chat_id` を正本 `chat_residents.json` と完全一致で解決する（`chat_name` フォールバック無し）。`mode:"fixed"` は対応表の声（と任意のアバター）・`mode:"selected"` は選択中の声で発話し、グローバルな選択中プリセット・`avatar_state.json` は変更しない。`chat_id` 未指定・不正形式・未知（`unassigned` として遅延登録）・`invalid_preset` の場合は発話・字幕・`seen_turn` 記録をすべて抑止し、HTTP 200 `{ok:false, spoken:false, reason, chat_id, registered, message}` を返す。成功時は `{ok, chunks, preset}`、`turn_id` 重複は `{ok, deduped:true}`。
- `POST /api/talk`（local/phone）: `{text, channel?, turn_id?, chat_id?, origin?,
  resident_id?}` → `{ok, chunks, reply, tags, chat_id?}`。
  phone側は config の `allow_phone_talk` が無効だと403（`space_token` 経由も同じ）。
  `chat_id`（UUID形式、不正は400）を指定すると channel表を引かず、その
  セッションへ直接送る。`channel` との同時指定は400。`origin` / `resident_id`
  は `^[a-z0-9][a-z0-9_-]{0,31}$` のみ（不正は400）。既知の住人指定時は
  原則として本文だけを送るが、未登録・共有チャット（MuseCity雑談）や固定
  割り当てと違う住人の場合は、受け側がロールと声を判断できるよう本文先頭に
  `[musecity resident=...]` の最小行だけを付ける（subtitle表示には含めない）。応答の `tags` は返事チャンクの表情タグid列
  （順序どおり、連続重複は畳む）、`chat_id` は指定時のみエコー。
  `turn_id` 重複は `{ok, deduped:true}`。phone面で `space_token` 経由かつ
  `chat_id` 指定時は、非公開の話題へ409、アーカイブ済み/見つからない話題へ
  410（いずれも日本語detail）で拒否する。
- `GET /api/recent`（phone）: `?since=<seq>` 以降の speak イベント
  `{ok, cursor, events:[{id, text, expression, preset, chat_id}]}`。
  `space_token` 時は公開・activeな話題のイベントだけに絞る。
- `GET /api/voice` → `{current, presets:[{id,label,role?,engine?,speaker_id?,credit?}], role}`。
  `engine:"voicevox"` のプリセット（ずんだもん）はVOICEVOXエンジンで合成し、
  `credit`（例 `VOICEVOX:ずんだもん`）を選択中は表示する。
  phone面では role を `{id,version,label}` に絞る（tone等は渡さない）。
  `POST /api/voice` は `{preset}` → `{ok, current, presets, role}`＋`voice_changed` 配信。
- `POST /api/speak/prepare`（muse面。peer_token可、範囲は上記）: `/api/speak` と同じ入力で、合成・再生せず
  声の解決とチャンク分割だけを行う。解決失敗時は `/api/speak` と同じく HTTP 200 `{ok:false, spoken:false, reason, ...}`。成功応答 `{ok, chat_id, mode, role, preset, engine, avatar, display_text,
  chunks:[{display_text,speech_text,expression,motion,handL,handR,pose}]}`。
  外部生成（VM側合成）用。`turn_id` 重複排除は行わない。
- `POST /api/speak-audio`（muse面。peer_token可、範囲は上記）: `{turn_id?, chat_id?, chat_name?, resident_id?, subtitle_text?, preset?, avatar?, chunks:[{display_text,
  speech_text, wav_base64, expression?, motion?, handL?, handR?, pose?}]}`。
  `chat_id` による対応表解決を必須とし、既知の `resident_id` 指定時は対応表より優先してその住人の声を使う。`mode:"fixed"` の場合はリクエストの `preset`/`avatar` を無視して対応表の値を使う（すり抜け防止）。`mode:"selected"` では有効な `req.preset` があれば尊重し、省略時は選択中の声。外部生成済みWAV（チャンクごと0.1〜60秒・10MBまで、合計32MBまで、最大24チャンク）を再生キューへ入れる。再生速度は等倍固定（生成側で速度・感情を付ける）。応答 `{ok, chunks, preset}`、`turn_id` 重複は `{ok, deduped:true}`。
- `GET /api/chats`（local/muse/phone）: `{schema_version:1, unassigned_count, chats:[{chat_id, name, mode, preset, avatar, role, scope, sort_order, is_default, expose_to_space, chat_status, role_source, role_valid, assignment_source, name_source, preset_valid, created_at, updated_at, last_seen_at, last_blocked_at, blocked_count}], roles:[...]}`。住人一覧・割り当て・話題候補の正本はこの対応表。`scope` は `resident`（住人の話題）/`common`（全住人共通）、`chat_status` は `active`/`archived`/`missing`、`role_source` は `manual`/`inferred`/`none`。phone面で `space_token` の場合は公開（`expose_to_space`）かつ `active` で、有効ロールか `common` の話題だけを最小列 `{chat_id, name, role, scope, sort_order, is_default}` で返し、`roles` も active のみ最小列にする。
- `GET /api/roles`（local/muse/phone）: `{ok, roles:[{role_id, display_name, default_voice, default_avatar, active}]}`。ロールカタログ（住人一覧）の読み取り。`space_token` 時は active のみ最小列。
- `POST /api/roles/sync`（museのみ）: `{roles:[{role_id, display_name, default_voice?, default_avatar?, active?}], force?}`。カタログ全件を正として upsert し、載っていない既存ロールは物理削除せず `active:false` にする。空配列・active大幅減（半減未満）は `force` 無しで400。変更時は `chat_residents_changed` 配信。カタログ同期後は、カタログに無い `role` の保存を拒否する（既存の未知値は保持し `role_valid:false` で警告）。
- `POST /api/chats/sync`（muse。peer_token可、範囲は上記）: `{chats:[{chat_id, name?, mode?, preset?, avatar?, role?, scope?, sort_order?, is_default?, expose_to_space?, chat_status?, role_source?}]}`。メタデータ（scope/公開/状態等）は割り当て所有権と独立に反映されるため、名前＋`chat_status:"archived"` のsyncでアーカイブ化を流せる → 1件ごとに競合判定（`assignment_source=="app"` / `name_source=="app"` は保護し、`"muse"`/`"migrated"`/`"auto"` は更新可）を行い、`{ok, summary, results, unassigned_count}` を返す。変更時は `chat_residents_changed` 配信。
- `PUT /api/chats/{chat_id}`（local/muse/phone）: `{name?, mode?, preset?, avatar?, role?, scope?, sort_order?, is_default?, expose_to_space?, chat_status?, role_source?}`。`expose_to_space:true` には有効なロールか `scope:"common"` が必須（カタログ同期後）。`is_default:true` は他エントリの既定を外す。local/phone は `source="app"`（常に優先）、muse は `source="muse"`（アプリ設定済み項目は保護）。応答は `GET /api/chats` と同じ一覧スナップショット `{schema_version, unassigned_count, chats:[...]}`。変更時は `chat_residents_changed` 配信。
- `DELETE /api/chats/{chat_id}`（local/phone）: 指定エントリを削除（`phone_token` / `local_token` 必須）。応答は同じく一覧スナップショット。変更時は `chat_residents_changed` 配信。
- `POST /api/voice/register`（museのみ）: `{id,label,wav_base64,role?}`。
  id は `^[a-z0-9-]{1,32}$`、WAV 1〜30秒・10MBまで、内蔵プリセット上書き不可（409）。
  `engine:"external"` の場合は `wav_base64` 不要（参照音声はVM側に置き、ブリッジは
  名前・表示・ロールだけを持つ）。声の追加・差し替えはVM側登録のみで完結する。
  `DELETE /api/voice/{preset_id}`（museのみ）: 内蔵・使用中は削除不可。
- `GET /api/avatars` → `{current, avatars:[{id,label,motions:[id...],fallbacks}]}`。
  `POST /api/avatar` は `{avatar}` → `{ok, current, avatars}`＋`avatar_changed` 配信。
  未知IDは404。
- `GET /api/avatars/{id}` → ダウンロード用マニフェスト
  `{id,label,motions,fallbacks,declaration,files:[{path,size,sha256}],total_size}`。
  スマホは全ファイルのサイズとSHA-256を照合してから追加する。
  `GET /api/avatars/{id}/files/{path}` がファイル本体（トラバーサル防止あり）。
- `POST /api/approval`（muse）: `{title,detail?,level?}`（level は L1/L2/L3、既定L1）
  → `{ok,id,title,detail,level,code,expires_at,status:"pending"}`＋`approval_request` 配信。
  `GET /api/approval/{id}`（muse）→ `{id,title,detail,level,expires_at,status}`（codeは含まない）。
  `POST /api/approval/{id}/respond`（phone）: `{decision,code?,via?}` → `{id,status,level,via}`。
  L3は音声応答不可（サーバ側でも403）。期限切れ410、確定済み409。
- `POST /api/playback_started`（phone）: `{seq}`（正の整数必須、他は400）
  → `playback_started` 配信。WebViewビューアの口パク同期用。
- `POST /api/playback_finished`（local/phone）: リクエスト本文は使わない
  → `playback_finished` 配信（payloadは空 `{}`）。WebViewビューアの口パク同期用。
- `POST /api/heartbeat`（phone）: 本文任意 `{muted?,playing?}` → routeスナップショット＋`jiritsu`。
- `GET /api/route` → `{override,target,pc_online,phone_online,phone_muted,phone_playing}`。
  `POST /api/route` は `{mode: auto|pc|phone|mute}`。
- `GET/POST /api/jiritsu` → 自立モード状態（下記イベントと同形。POST応答は `ok` 付き）。
- `GET /api/channels` → `{default, channels:[{id,label,tts_mode}]}`。
- `GET /api/events` → SSE（下記）。local は `client=pc`、phone は `client=phone`、
  スマホWebView内ビューアは `client=avatar`（presenceを乱さない）。
- `GET /avatar/{path}`（phone）: dist のビューア資産配信。`?embed=phone` で
  スマホ埋め込み表示。ダウンロード済みアバター素材はスマホ側が
  `/avatar/avatars/...` をローカルファイルで横取りして再生する
  （ビューア本体・SSE・音声はブリッジ経由のまま）。

## SSEイベント

接続直後に `status`→`route_changed`→`voice_changed`→`jiritsu_changed`→
`avatar_changed`→`chat_residents_changed` の現在状態が順に送られ、以降は変化のたびに配信される。
15秒ごとに `: keepalive` コメント行。未知イベントは受信側で無視してよい
（前方互換のため、イベント追加は破壊的変更ではない。ただし契約と
両側テストへの登録は必須）。

| イベント | ペイロードキー | 備考 |
|---|---|---|
| `status` | state | state: idle/thinking/speaking |
| `subtitle` | turn_id, role, text, channel? | role: user/muse/system。channel は talk 経由の muse 行のみ |
| `speak` | seq, wav_url, text, speech_text, expression, motion, handL, handR, pose, target, expires_at, playback_speed, avatar?, preset?, chat_id? | target: pc/phone/none。none の時は wav_url=null。avatar は再生中の一時表示切替用 |
| `stop` | generation | generation が進む。古い seq は捨てる |
| `error` | message | 表示用メッセージ |
| `route_changed` | override, target, pc_online, phone_online, phone_muted, phone_playing | override: auto/pc/phone/mute、target: pc/phone/none |
| `voice_changed` | current, presets, role | phone購読者には role を id/version/label に絞る |
| `jiritsu_changed` | enabled, interval_min, min_interval_min, max_interval_min, hourly_cap, fires_last_hour, consecutive_failures, in_flight, next_due_in_sec, next_due_blocked_reason | next_due_in_sec は抑制中 null |
| `avatar_changed` | current, avatars | avatars[].motions はID一覧、fallbacks 付き |
| `approval_request` | id, title, detail, level, code, expires_at, status | code を含む（下記注意） |
| `approval_resolved` | id, status, level, via | status は確定結果 |
| `playback_started` | seq | スマホ実再生開始。口パク同期用 |
| `playback_finished` | （空 `{}`） | スマホ実再生終了。口パク同期用 |
| `chat_residents_changed` | schema_version, unassigned_count, chats, roles | チャット住人対応表の一覧と未設定件数 |

スマホネイティブが処理するイベント: status / subtitle / route_changed /
voice_changed / jiritsu_changed / stop / speak / approval_request /
approval_resolved / error / chat_residents_changed。
`avatar_changed` と `playback_started` と `playback_finished` は WebView内ビューア向けで、
ネイティブは意図的に無視する（既知の差異: PC側でアバターを切り替えても
スマホの選択表示は追従しない）。

注意: `approval_request` は全購読者に配信されるため、承認コードは
PCビューア（localhost）にも届く。PC側は表示しないが、境界としては
「コードは muse と phone と localhost の範囲」と理解すること。

## タグ辞書

発話テキスト中の `[tag]` はブリッジ（text_splitter）が解釈し、
タグ位置で文を分割して各チャンクに付ける。複合タグ `[smile:nod]`、
キー指定 `[motion=wave]` `[expr=smile]` `[pose=crossed]` `[handL=peace]`
も可。未知タグは本文から除去されるだけ（エラーにしない）。

- 表情: smile / laugh / angry / sad / surprised / nervous / relieved / shy / normal
- 頭モーション: nod→Nod / shake→Shake / tilt→Tilt / flinch→Flinch / bounce→Bounce / droop→Droop
- 腕モーションプリセット（共通語彙）: peace-chest / point-front / thumbs-up /
  thinking / clasped / guts / wave / double-peace / salute / stretch
- 手: point / fist / peace / open / normal（無指定側は右手、normal は両手）
- ポーズ: crossed / hips / normal
- 宣言モーションID: 全 `avatar.json` の `motions` キーを自動取り込みする
  （例 `[haru-m12]`）。タグ側は小文字化して引き、送る値は宣言表記のまま。
  アバター追加時の辞書登録作業は不要。固定プリセット一覧は宣言が
  読めない場合のフォールバック。
- 宣言表情ID: 全 `avatar.json` の `expressions` キーも同様に自動取り込み
  する（例 `[zunda-exp-angry]`、`[zunda-pose-cross]`）。

解決規則（ビューア／スマホ共通）: 現在アバターの宣言にモーションがあれば
それを再生し、無ければ `fallbacks` を辿り、代替も無ければ何も再生しない
（エラーにしない）。表情タグ単独の文では宣言 `expressionMotions` の
割り当てがあればモーションごと再生する（Cubism向け）。

## アバター宣言

`public/avatars/index.json`: `{schema:1, avatars:[{id,label,motions:[id...]}]}`。
index の motions は宣言の motions キーと一致させる（契約テストで検査）。

`public/avatars/<id>/avatar.json`:

- 必須: `schema`（1）/ `id`（`^[a-z0-9][a-z0-9-]{0,31}$`、ディレクトリ名と一致）/
  `label` / `stage:{width,height}` / `motions`
- 任意: `kind`（省略時は差分フレーム方式、`"cubism"` は .moc3 モデル）/
  `model`（cubism時の model3.json 相対パス）/ `idleMotion`（motions のキー。
  省略時は `idle` / `*-idle` を探す）/ `base` / `baseNoArms` /
  `fallbacks`（共通語彙→近似モーション）/ `expressionMotions`（表情ID→モーションID）/
  `expressions`（表情ファイル宣言。下記）/ `view`（cubism時の絵柄範囲。下記）
- `motions.<id>`: `label`（チップ表示はこれだけ）/ `description`（対応表。
  UIには出さない）/ 差分方式は `frames:[{file,x,y,w,h}]`＋`frameMs`/`holdMs`、
  cubism方式は `cubismIndex`（model3.json 内通し番号、0以上の整数）＋
  任意で `durationMs`（1周の長さ。待機モーションが無いモデルで、経過後に
  宣言表情（ポーズ含む）も解除してニュートラルへフェード復帰するため）
- `expressions.<id>`: `name`（model3.json 内の表情名）/ `label`（チップ
  表示）/ `description`（対応表。UIには出さない）。表情ファイルは同時に
  1つだけ適用され、顔＋ポーズの重ねは不可。解除は「通常」（リセット）。
  タグIDは宣言モーションIDと同様に自動取り込みされる
- `view`: cubism方式の任意キー。モデルキャンバス内で絵柄が占める範囲を
  キャンバス寸法に対する割合 `{centerX, centerY, width, height}` で宣言する。
  余白が大きく絵柄が偏るモデル（ずんだもんは上部余白で下寄り）で、
  絵柄中心を画面中心へ合わせ大きさの基準にする。中心はキャンバス内
  （0〜1）、大きさはキャンバス比1以下。絵柄自体がキャンバス外へ
  はみ出すモデル（ずんだもんの足先等）では範囲もはみ出してよい。
  省略時・不正値はキャンバス全体（0.5, 0.5, 1, 1）として扱う。
  スマホ側は宣言をそのままビューアへ渡すだけで解釈しない
  （avatar.json はファイルのままダウンロードされ、未知キーも保持される）
- 再生可能判定（ブリッジ・ビューア・スマホ共通）: `cubismIndex` が0以上の
  整数、または `frames` が非空で全要素に `file` 文字列があること。
  不正なモーションは宣言から落としてフォールバックに回す。
- `fallbacks` / `expressionMotions` の行き先と `idleMotion` は宣言内の
  モーションを指すこと（契約テストで検査）。
- 未実装（main時点）: `cubismGroup`。入れる時はこの契約と両側テストを
  先に更新する。

素材はブリッジ経由でのみスマホへ渡る（GitHubから直接引かない）。
公式サンプル素材はリポジトリに入れずローカル配置（詳細は AVATARS.md）。

## 既知の差異・注意（2026-12-15 時点）

- スマホネイティブは `avatar_changed` を無視する（PC切替に追従しない）。
- `GET /api/avatars` の一覧には `kind` / `idleMotion` / `expressionMotions`
  を含めない。スマホが持つのは motions と fallbacks のみで、宣言全文は
  マニフェストの `declaration` とダウンロード済み `avatar.json` で得る。
- `speak` の target=none 時は seq を進めず `seq+1` を送るため、直後の
  実再生チャンクと seq が重なり得る。受信側は target で判別すること。
- 承認コードは全SSE購読者に届く（上記注意）。
