# KTRS 目的別コマンドリファレンス

対象は [v1.2.0](https://github.com/TakahiroEndo2023/komga-tag-readlist-sync/releases/tag/v1.2.0)。2026-12-29 の ubsv 実効版も v1.2.0（74a6d28）。[変更履歴](../CHANGELOG.md)も参照。

| 目的 | 操作 |
|---|---|
| 日常利用 | [入口と結果](#status)・[人物と作品](#favorites)・[定時とMI](#automatic)・[PP表示](#portal) |
| 管理保守 | [対象範囲](#scope)・[手動同期](#sync)・[登録と除外](#settings)・[Bookタグ](#mark) |
| 障害復旧 | [初動](#incident)・[空リストと再作成](#empty)・[移行と復旧](#recovery) |
| 開発試験 | [隔離確認](#tests) |

CHECK は状態確認・計画、APPLY は変更操作。APPLY は承認した対象と保守時間に限り、必要な操作を一つずつ選ぶ。例は架空。サービスユーザーは非公開設定・状態ディレクトリの読書き権限を持つ。通常の systemd 同期では状態領域だけを書込み可能にする。実行結果・台帳・監査記録は非公開で扱い、秘密値や実データを貼らない。

## 日常利用

<a id="status"></a>
### 版・登録・前回結果を確認する（CHECK）

ubsv の Bash で、一般運用者は既設の許可を持つ場合に /usr/local/bin/ktrs を使う。ラッパーは sudo -n でサービスユーザーとして実行する。以下の関数は許可済み運用者が同じシェルで先に定義する。管理者は下記のサービスユーザー直接入口を使う。パスは ubsv 専用。権限エラー時は管理者に確認し、設定の権限を緩めない。

```bash
ktrs_prod() {
  if [ "$(id -un)" = ai ]; then
    /home/ai/.local/share/ktrs/venv-library-scope/bin/ktrs --config /home/ai/.config/ktrs/config.toml "$@"
  else
    /usr/local/bin/ktrs --config /home/ai/.config/ktrs/config.toml "$@"
  fi
}
ktrs_prod --version
ktrs_prod --help
ktrs_prod list
ktrs_prod status
ktrs_prod exclusion list
```

サービスユーザー自身の入口は /home/ai/.local/share/ktrs/venv-library-scope/bin/ktrs。直接使うときも同じ --config をサブコマンドの前に置く。省略時は実行主体の XDG_CONFIG_HOME（既定 ~/.config）配下の ktrs/config.toml。任意のサブコマンドに --help を付けて構文を確認できる。

以上はローカル読取のみ。Komga 通信を伴う操作は設定済みの管理 API 権限を使う。認証情報を引数に渡さない。標準設定は要求ごとのタイムアウト30秒、取得ページ100件。list は登録、status は台帳上の管理数・作成/削除保留・前回時刻とタグ別結果、exclusion list は明示規則のみ。登録数は変動し、never は未実行。last_sync_at だけで成功を判断しない。保留があれば[初動](#incident)へ。

<a id="favorites"></a>
### 人物・作品がリストに入る条件を調べる

登録済みの chara:sample_person、character:sample_person、work:sample_title は別々の完全一致タグ。値は空白・制御文字を含まない非空文字列。大文字小文字も区別する。自動検出は Library が対象で、お気に入りは自動登録されない。

対象 Library の Book に登録タグがあり、対応する除外規則に該当しないときに採用する。Book の登録日時降順、同時刻は ID 昇順。初回は同名衝突がなく所有を確立できる場合だけ作成。既存は所有証明・ID・作成日時・名前・説明・順序設定を照合し、所属または順序が変わったときだけ更新する。追加・削除数がともに0でも順序変更に注意する。

<a id="automatic"></a>
### 定時同期と MI 起動を見分ける（CHECK）

```bash
systemctl list-timers --all ktrs-sync.timer
systemctl is-enabled ktrs-sync.timer
systemctl show ktrs-sync.service -p User -p DropInPaths -p ExecStartPre -p ExecStart
systemctl show ktrs-sync.service -p ActiveState -p InvocationID -p ExecMainStartTimestamp -p ExecMainExitTimestamp -p ExecMainStatus -p Result
```

どちらも同じサービスユーザーで通常の ktrs-sync.service（oneshot、全件 APPLY）を起動する。timer は毎日16時 JST、精度1分、Persistent=true で停止中の未実行分が起動時に走り得る。timer 待機と実行成功は別。完了後の inactive は正常でも生じる。

MI で連携有効時、Komga 配送のタグ処理後や対象の重複補正で変更があった場合に、MI サービスが許可済み systemctl start を呼ぶ。検証用 unit を通常運用に使わない。起動の再現目的で再投入しない。MI は start 成功、要求時刻以降の ExecMainStartTimestampMonotonic と Result=success を確認する。以前の実行への合流・タイムアウト・証跡不足は成功にしない。MI 側の処理時刻と対応付ける。unit の最終結果だけでは起動元を特定できない。

<a id="portal"></a>
### ブックマークの状態を確かめる（CHECK）

ubsv のサービスユーザーまたは管理者が公開用2件だけを確認する。台帳・資格情報は開かない。

```bash
findmnt -M /var/lib/portal-ktrs -no TARGET,OPTIONS
stat -c '%a %G %i' /var/lib/portal-ktrs/no-{chara,work}-tag.json
python3 - <<'PY'
from pathlib import Path
from datetime import datetime, timezone
import json
for tag in ("no-chara-tag", "no-work-tag"):
    row = json.loads(Path("/var/lib/portal-ktrs", tag + ".json").read_text())
    stamp = row["checked_at"]
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds() if stamp else None
    print(tag, "schema", row["schema_version"], "tag_ok", row["tag"] == tag,
          "status", row["status"], "books", row["book_count"],
          "has_id", row["readlist_id"] is not None, "fresh", age is not None and 0 <= age < 93600)
PY
```

本人の PP で /status/no-chara-tag.json と /status/no-work-tag.json を開き、[6項目の契約](portal.md)と照合する。GET のみ。UTC の checked_at から26時間未満、未来不可。active は正の冊数・英大文字数字13桁の ID、empty は0冊・IDなしで未処理なし。failed、unknown、期限外、不整合は状態不明。両方の有効 ID が同じ場合も遷移禁止。PP は60秒ごと・表示復帰時に再取得し、/go/no-chara-tag/ または /go/no-work-tag/ で再確認して別タブ内で遷移する。公開 JSON の直接編集は禁止。

## 管理保守

<a id="scope"></a>
### 明示指定と自動検出の範囲を照合する（CHECK）

サービスユーザーが ubsv で unit の事前検査を個別に確認する。両方ともローカル読取で、実際の API 可視性は次の dry-run で確認する。

```bash
/usr/bin/python3 -B /usr/local/libexec/ktrs-library-scope.py /home/ai/.config/ktrs/config.toml /etc/ktrs/library-scope.json
/home/ai/.local/share/ktrs/venv-library-scope/bin/ktrs --config /home/ai/.config/ktrs/config.toml check-scope --policy /etc/ktrs/library-scope.json
```

両検査の PASS を確認。前者は明示 ID と検証用の分離、後者は必須 --policy と設定・ポリシーの整合。直 CLI は systemd の ExecStartPre を通らない。同期時にも検出有効ならロック内でポリシーを検査する。

| 区分 | no-chara-tag の reviewed | no-work-tag の reviewed |
|---|---|---|
| 既存の明示7作者別 Library | 除外 | **除外しない** |
| 明示外で新規検出した作者別 Library | 除外 | 除外 |
| その他の明示 Library | 明示規則のみ | 明示規則のみ |

- 通常同期ごとに明示 ID と名称が正確に 10_ で始まる Library の和集合を使う。重複は明示扱い。空白除去や表記正規化はしない。新規作成・改名は対象を変え得る。同期中の新規追加は次回に回る。
- v1.2.0 導入時は明示12（既知404の1件を含む）＋純増1。承認済み missing_explicit だけを維持し、その ID の Book 混入や再出現、新規欠落、検証用 ID 混入、名前・root の不一致では停止する。例外を追加して検査を通さない。
- reviewed は該当 Library 内の Book タグ完全一致。人物・作品のお気に入り全体には適用しない。同期で reviewed は付与されない。既存7件への作品側除外拡大は未採用。[検出・境界・復旧](discovery.md)を参照。

<a id="sync"></a>
### 手動で差分を確認して同期する

**CHECK** 登録と境界を確認し、単一または全件を選ぶ。--tag は登録済みの1件、既定は全件。--dry-run は任意で、**省略すると適用**。Komga の GET と検索 POST が発生し、全件は高負荷になり得る。プレビューは既存ロックを共有取得し、台帳・公開 JSON・Komga を変更しない。計画は予約されない。

```bash
ktrs_prod sync --tag no-chara-tag --dry-run
```

```bash
ktrs_prod sync --dry-run
```

effective_library_ids、対象タグ、books（除外後）、added、removed、result と dry-run 表示を照合。created、updated、unchanged、would_delete、would_recreate、empty、skipped_all_excluded を区別する。CLI 集計だけで削除対象の同一性や所属集合を確定できない。予定外の縮小・競合・failed は停止する。

**APPLY** 定時・MI・手動起動と外部編集の競合を排除し、対象、削除可否、直前の計画、復旧先を確認。以下は相互に代替する操作。通常同期は台帳・ロック・選択した未処理タグの JSON を更新し、Komga の Reading List を作成・更新・条件付き削除する。Book タグは変更しない。

単一タグを適用する場合のみ。

```bash
ktrs_prod sync --tag no-chara-tag
```

定時と同じ全件を適用する場合のみ、管理者が実行する。

```bash
sudo systemctl start ktrs-sync.service
```

直 CLI の全件構文は `ktrs_prod sync`。unit 起動と重ねない。直 CLI は直後の終了コードと出力、unit は新しい実行時刻・InvocationID・Result=success・ExecMainStatus=0 を確認。双方で status の対象別結果、保留なし、Komga の ID・所属順と PP を照合する。適用結果は deleted、recreated も含む。同条件で再プレビューし、意図した unchanged または empty 等を確認する。失敗時は次章へ。

<a id="settings"></a>
### お気に入りと明示除外を管理する

**CHECK** 運用者が list と次の一覧を確認。favorite は一覧のみ省略可。実際の登録タグと明示 Library ID を照合し、運用中の7件の例外を変えない。

```bash
ktrs_prod exclusion list no-chara-tag
```

**APPLY** 次の各行は独立例。対象の1操作だけを実行する。登録・解除にはタグが必須。新規登録は Komga の Book タグ一覧を取得し、完全一致時だけ設定を保存する。登録済みの再追加と未登録の解除は変更なし。解除は対応規則も外し、既存リスト・所有記録は残す。

- 登録 `ktrs_prod add chara:sample_person`
- 解除 `ktrs_prod remove chara:sample_person`
- 除外追加 `ktrs_prod exclusion add work:sample_title --exclude-tag sample_done --library-id 0123456789ABC`
- 一部解除 `ktrs_prod exclusion remove work:sample_title --exclude-tag sample_done`（他の除外タグが残る場合）
- 規則全解除 `ktrs_prod exclusion clear work:sample_title`

除外編集は登録済みタグ必須。初回は両オプション、既存規則の追加・削除では片方以上が必要。各指定は反復可。指定 Library 集合と除外タグ集合の組合せ全体に効く。最後の値は clear で解除する。自動検出による reviewed はこの一覧や clear の対象外。解除・除外編集は Komga 通信なし。設定は排他下で原子的に保存し、未処理タグの解除・規則変更では先に該当 PP 出力を unknown にする。自動同期は起動しない。結果と一覧を再確認し、次の同期前に差分を確認する。

<a id="mark"></a>
### Book にタグを一括追加する

**CHECK** 通常同期の Library 範囲は適用されない。付与タグ、完全一致の --library（複数可）、--filter-tag または --all の一方が必須。--all は指定 Library の全非削除 Book を含む。既定は dry-run。API 検索負荷と排他ロックファイルへの書込みがあり、Book は変更しない。

```bash
ktrs_prod mark-tag reviewed --library '10_Sample' --filter-tag no-chara-tag --dry-run
```

**APPLY** 対象集合・既存タグを照合し、MI・タグ付け処理・WebUI・メタデータ更新など他の書込元を排除できる場合だけ実施。--apply と --dry-run は排他。実行時に再検索される。

```bash
ktrs_prod mark-tag reviewed --library '10_Sample' --filter-tag no-chara-tag --apply
```

既付与はスキップ。matched は対象数、planned は追加予定、skipped は既付与。追加予定0なら監査ファイルを新設せず終了する。変更がある場合はタグ配列を PATCH して再取得・検証し、台帳の隣の mark-tag-audit に非公開監査記録を残す。終了0・updated が予定件数と一致・failed=0・検証完了を確認。同期は別操作。中断時は intent と verified を照合し、未確認分は現物確認まで再送しない。[監査と復旧](../README.md#audit-retry-and-rollback)を参照。

## 障害復旧

<a id="incident"></a>
### 失敗した実行と影響を切り分ける（CHECK）

管理者またはログ閲覧権限のある運用者が実行時刻と unit のログを照合する。以下は直近2時間の例。端末内だけで確認する。

```bash
journalctl -u ktrs-sync.service --since '2 hours ago' --no-pager
ktrs_prod status
```

通常の検査・引数エラーは終了2。外部事前検査 ktrs-library-scope.py の境界不一致は終了1。mark-tag の割込みは130。非ゼロ、保留、完了証跡欠落なら後続操作を止める。排他競合は進行中の実行を確認し、ロックを削除しない。先行タグは反映済みの場合がある。失敗したタグは failed、未到達タグは unknown のままになり得る。過去の成功を今回の完了とみなさない。

- 境界異常は一覧、個別取得、権限、名前・root とポリシーを照合。403 と404を区別し、不可視を削除と断定しない。自動で範囲を縮めない。
- PP 異常は生成時刻、原本と bind の inode、0640・専用グループ、読取専用マウント、本人経路の順で確認。生成不能で旧値が残り得る場合は PP 担当へ公開停止を依頼する。最終保存失敗でも Komga は変更済みの場合がある。
- MI のタイムアウトは結果不明。MI 担当と unit の対象時刻・完了と実際の所属を突き合わせ、ジョブ再投入や手動同期で上書きしない。

<a id="empty"></a>
### 空リストと再作成を区別する

| 状況 | 動作と確認点 |
|---|---|
| 除外前の検索が0件・不完全 | 停止。削除せず検索条件と権限を確認 |
| 検証済みの非空検索から全件除外、未処理2タグ | 所有・同名・再検索を確認できた管理リストだけ削除し、空を公開。未管理で衝突なしなら empty |
| 同じく全件除外、その他のタグ | skipped_all_excluded。警告して続行し所属を維持。表示が古い場合がある |
| 計画削除後に有効 Book が復帰 | 衝突なしなら再作成して新 ID を公開。PP 固定URLを使用 |
| 管理 ID の予期しない消失 | 自動再作成せず停止。同名リストを引き取らない |

<a id="recovery"></a>
### 保留・旧形式・切り戻しを扱う

**CHECK** [保留別の復旧](lifecycle.md)で creation_pending の確定 ID・所有証明、deletion_pending の対象・現存・一覧を確認する。POST の成否不明時は再送しない。削除保留は対応版で解消する。台帳編集や履歴だけの巻き戻しは禁止。

**APPLY** 旧所有形式を検証できた移行案件に限る。引数なし・プレビューなし。通常の障害復旧には使わない。

```bash
ktrs_prod migrate-summaries
```

登録対象について Komga の説明とローカル所有記録を更新する。終了0、GET 検証とタグ別結果を確認する。切り戻しは PP 公開を先に停止し、全起動元を調整して保留を解消後、[検出設定と旧版復帰](discovery.md#activation-and-recovery)に従う。旧版・設定・ポリシー・事前検査の組合せを戻し、最新台帳のまま再計画する。旧 ID は復元できない。

## 開発試験

<a id="tests"></a>
### 製品コードを隔離環境で確認する（CHECK）

開発者が v1.2.0 のリポジトリルートで Python 3.11 以上を使用する。本番設定・資格情報を持ち込まない。次はモック単体試験のみ。作業用一時ファイルを使用し実 Komga には接続しない。版表示と unittest の OK を確認し、失敗時は対象の検査を解決するまで配備しない。

```bash
PYTHONPATH=src python3 -B -m ktrs --version
PYTHONPATH=src python3 -B -m unittest discover -s tests -v
```
