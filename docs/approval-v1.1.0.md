# KTRS-A-003-01　第2承認判断資料

2026-12-29 JST。対象は KTRS v1.1.0。GitHub 統合、公開、本番配備、初回削除、自動運転再開、PP 配信の可否を区別する。本書は実行記録ではない。

## 固定候補と同一性

- 実装固定 SHA は 7ec7c7b4d69aaba73fdc70e7c1d55cd07cf2f410。基準は v1.0.0 の 3eadeb70403557e70e90a125f4641e6db93c393b。受入済み開発版は b1b9c8b065810b176a8a74a7f18d0dcfd5627116。後続の判断資料コミットは docs のみ。
- [SHA256SUMS](evidence/v1.1.0/SHA256SUMS) に wheel と git archive のソースを固定。ubsv の /home/ai/projects/ktrs-a-003/dist/ に保管。Git のソースアーカイブはビルド済み sdist ではない。
- Python 3.14.4 x86_64、setuptools 78.1.1、インストール用 pip 25.1.1。実行時は Python 3.11 以上、外部依存なし。3.14.4 で検証。TZ=UTC、SOURCE_DATE_EPOCH=1798509729 で固定 SHA の git archive を別々の空ディレクトリに展開し各々で下記を実行。2つの wheel がバイト一致。外部取得なしの空 venv にインストールし ktrs --version が 1.1.0。
- [同一性記録](evidence/v1.1.0/identity.log) のとおり dev0 と同じ14モジュール中12件がバイト一致。変更は __init__.py の版数、portal.py の出力異常処理。検索・同期・DELETE・復旧・台帳・CLI・ロックは同一。開発版と wheel 全体の同一性は主張しない。

```bash
TZ=UTC SOURCE_DATE_EPOCH=1798509729 python3 -B -c 'from setuptools.build_meta import build_wheel; build_wheel("dist")'
```

## 証跡と追加検証

[前回の検証](verification.md)の83件、MI 6件、実 Komga 1.30.3 隔離試験、旧読込試験を再利用。[今回の候補 wheel 試験](evidence/v1.1.0/tests.log) は追加7件と変更箇所の既存2件、計9件合格。前回の E2E 全体や実 MI 起動は再実行していない。

| 条件 | 証拠と結論 |
|---|---|
| 他リスト保護 | 既存 test_all_excluded_preserves_stale_membership_then_resumes と隔離 work:control の不変を再確認 |
| 検索0件、所有権不一致 | 既存隔離試験で exit 2。追加で total=2、受領1件の対象検索を実クライアントへ渡し、一覧取得・DELETE 前に拒否 |
| 削除前後の異常停止 | 追加で DELETE 直前と直後に SystemExit を注入し、ディスク再読込後の pending と最終的な DELETE 1回を確認。プロセス強制終了や電源断試験ではない |
| 保存失敗・外部削除 | 既存 test_intent_save_failure、test_final_save_failure、隔離の応答喪失と外部404を再利用。計画のない404は停止 |
| 重複作成 | 同名手動作成、POST 応答喪失、ID 確定後の検証失敗は既存試験。ID 不明なら再送禁止 |
| 旧版 | v1.0.0 が active と empty を受理し pending を拒否。旧版による再作成後の retired_tags 優先順位も既存試験済み |
| 公開出力 | 事前置換失敗なら旧ファイルを取り下げて exit 2。取下げ不能なら時刻を延長せず旧 ID の可能性を警告し同期禁止。削除後の最終置換失敗は旧 ID なし、次回 empty に回復 |
| PP 未配備 | 配信先なし・private ディレクトリなしで CLI 正常終了。PP 接続不要。ローカル出力失敗は MI でも失敗扱い。既存 MI は自動再試行なし |

## 統合と公開計画

1. 承認後に GitHub の対象リポジトリ・既定ブランチ・既存タグ・Release を確認。main が基準から進んでいれば差分評価まで停止。v1.1.0 の既存タグや同名資産は上書きしない。
2. 候補と判断資料だけを統合用ブランチに載せ、差分、CI、秘密混入なし、wheel の同一性を確認して PR 統合。統合 SHA と固定 SHA の src、pyproject、README、LICENSE、tests、integration、deploy の差分ゼロを確認する。差異があれば再固定・再検証。統合後の証跡追記でソース ZIP 全体のハッシュが変わることに注意。
3. 正式公開承認があれば確認済み統合 SHA に v1.1.0 を付与。[変更履歴](../CHANGELOG.md) の 1.1.0 節を公開用に使い、ID 変更、旧版復旧条件、PP が独立配備である点を明記。検証済み wheel とチェックサム、固定ソースの由来を提示し、公開後に再取得して照合する。

## 本番変更窓と初回同期

1. 承認対象に wheel ハッシュ、予定 ID、所属集合、検索集合、除外規則、許可する初回タグと自動運転の範囲を含める。A-002 の no-chara-tag、0S0VPGBS1NWXA、所属8・検索937・全件除外は過去の照合値。差分があれば削除せず再承認。no-work-tag は現行除外なし、削除対象に含めない。
2. 本番変更承認後に MI の Komga 配送を担当と調整して新規起動を抑止し処理中ゼロを確認。定時 timer の有効・稼働状態を記録して一時停止し、手動同期と外部編集も止める。service、ジョブ、ロックの競合なら待機、既存処理を強制停止しない。ロックだけでは後続の MI 起動を防げない。
3. ai の既存 venv-library-scope は実ディレクトリ。systemd、/usr/local/bin/ktrs、taka の sudoers は同一絶対パスを参照。実効 ExecStart、ExecStartPre、drop-in、設定、台帳、権限、旧版、対象一覧と所属順を private に保全。対象タグ・Library 以外の変更や pending、秘密の公開があれば停止。
4. 新 venv を独立した固定の最終パスで作成し、チェックサム確認済み wheel を --no-index --no-deps でインストールする。移動で shebang を壊さない。新環境の絶対パスで版、import 元、コード一致を検査。次の確認は ai として実施。実行前に資格情報の内容を表示せず、設定と環境の参照元を照合する。

```bash
set -eu
cfg=/home/ai/.config/ktrs/config.toml
: "${candidate:?set approved absolute path to new venv bin/ktrs}"
/usr/bin/python3 -B /usr/local/libexec/ktrs-library-scope.py "$cfg" /etc/ktrs/library-scope.json
"$candidate" --version
"$candidate" --config "$cfg" sync --tag no-work-tag --dry-run
"$candidate" --config "$cfg" sync --tag no-chara-tag --dry-run
```

5. 全体 dry-run も保守時間内に確認。切替は同一 FS で旧実ディレクトリを予約済みの退避名へ移し、一時シンボリックリンクを既存パスへ rename する案。2操作間は起動禁止。2操作目の失敗時は旧ディレクトリを直ちに戻す。sudoers の実パス解決と unit 実行権限を再確認し、不一致なら同期しない。
6. **初回実行直前**に既存絶対パスから scope 検査と no-chara-tag の単独 dry-run を再実施する。dry-run の books は除外後件数。検索総数・所属集合は別の読取照合で確認。期待は would_delete、承認済み ID と removed 数、books=0、追加なし。正の検索総数、全件の除外根拠、所有権、一意性、対象外不変も一致が必要。通信失敗、検索0、計画の変動、対象外変更、競合、PP 出力不能なら停止。dry-run は計画を拘束しない。
7. 全条件成立かつ削除承認時だけ既存絶対パスの ktrs に同じ --config と sync --tag no-chara-tag を渡して1回実行。通常の全体 sync を先行させない。想定外なら再送せず下記へ。
8. 旧 ID の404・一覧不在、台帳の retired_tags、pending なし、empty/0/null、再 dry-run の empty、他リスト、Book、タグ、原本不変を照合。対象復帰を本番で人工的に起こさない。自動運転再開承認後に timer と MI を元の状態へ戻す。次の自然な定時・MI 実行で新しい起動時刻、InvocationID、Result、終了コード、所要時間と両タグの出力を確認。PP 未配備なら配信検証は別工程。

## 復旧・不可逆性

[状態別手順](lifecycle.md)を適用。失敗時は起動抑止を保ち、台帳と API を再照合する。POST 不明は再送せず、削除 pending は新版でのみ確定する。旧版復帰前に公開リンクを止め、現台帳を旧読込と dry-run で確認。新リンクの向きが計画と一致する場合のみリンクを退避し、旧実ディレクトリを元の絶対パスへ戻す。版、import、scope、sudoers、台帳とサービス経路の正常確認後に元の運転を再開する。

旧版復帰で削除済みリストの旧 ID・作成日時・外部ブックマークは復元できない。所属順を保存しても再作成は新 ID。手元の台帳だけを巻き戻さない。外部編集と最終 GET の競合、意図保存後の外部削除、読取専用障害時の古い JSON は残留リスク。

## PP との境界

[契約・サンプル・権限](portal.md) を PP-A に引き渡す。PP-A-001 e312bb7 は単一 /status/ktrs.json、camelCase、15分、英数字1〜64桁の模擬契約。v1 とは非互換。PP 配信承認には2ファイル、4状態、26時間境界、13桁、時刻、片側失敗、クリック時再取得、専用読取権限の突合と PP 側の結合検証が必要。PP 側の切替なしでも KTRS 自体は運転可能。
