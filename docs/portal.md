# PP 担当向け　未処理リスト JSON v1

[運用確認](commands.md#portal)。ubsv では PP v1.4.1 と連携。以下の公開経路は PP 側で管理する。

## 配置と配信

public/index.html が同一オリジンの /status/overview.json を fetch する。公開側は /srv/personal-portal/current/public/status/overview.json から /var/lib/portal-status/overview.json へのリンク。既存 collector は 0644 で os.replace し、Caddy が owner 限定、Cache-Control no-store で配信する。

KTRS は state_file の親の portal/ に、no-chara-tag.json と no-work-tag.json を個別に生成する。標準の本番パスは /home/ai/.local/state/ktrs/portal/。非公開のままでも動作する。各ファイルは 0640、同一ディレクトリ内の一時ファイル、fsync、replace、ディレクトリ fsync の順で置換する。

portal/ だけをサービスユーザー所有、専用読取グループ portal-ktrs-read、2750 に設定し、/var/lib/portal-ktrs/ にディレクトリ単位で読み取り専用 bind する。個別ファイルの bind は置換に追従できない。Caddy にグループ読取・通過のみ許可し、PP の各 release に次の2ファイルのリンクだけを配置する。台帳親の公開、ディレクトリ全体の配信、資格情報の引渡しは行わない。既存の owner 制限と no-store を継承する。

- /status/no-chara-tag.json → /var/lib/portal-ktrs/no-chara-tag.json
- /status/no-work-tag.json → /var/lib/portal-ktrs/no-work-tag.json

## 読取契約

全6キー必須。schema_version は整数 1。tag はファイル名の拡張子を除いた値。checked_at は UTC の ISO 8601。例は架空の ID と時刻。

| status | readlist_id | book_count | checked_at | 表示 |
|---|---|---|---|---|
| active | 英大文字・数字13桁 | 正整数 | 確認時刻 | 冊数とリンク |
| empty | null | 0 | 確認時刻 | 0冊、リンクなし |
| failed | null | null | 失敗判定時刻 | 同期失敗 |
| unknown | null | null | null | 未確認 |

```json
{"schema_version":1,"tag":"no-chara-tag","status":"active","readlist_id":"0123456789ABC","book_count":8,"checked_at":"2026-12-29T07:00:00+00:00"}
```
```json
{"schema_version":1,"tag":"no-chara-tag","status":"empty","readlist_id":null,"book_count":0,"checked_at":"2026-12-29T07:00:04+00:00"}
```
```json
{"schema_version":1,"tag":"no-work-tag","status":"failed","readlist_id":null,"book_count":null,"checked_at":"2026-12-29T07:00:05+00:00"}
```
```json
{"schema_version":1,"tag":"no-work-tag","status":"unknown","readlist_id":null,"book_count":null,"checked_at":null}
```

- 通常 sync は対象を先に unknown にし、実行結果保存後に判定済みタグを更新する。全体同期が中断した場合の後続タグは unknown。単一タグ同期は他方を触らない。お気に入り削除・除外設定変更時も該当ファイルを無効化する。dry-run は更新しない。2ファイル間の同時性は保証しない。
- 先に既存リンクを外し、表示時・復帰時・クリック直前に cache: no-store で再取得する。新しい取得に古い応答が上書きしないようにする。active で全項目が妥当な場合だけ、PP 側で固定した Komga 基点の /readlists/{id} を組み立てる。旧 ID や名前検索へのフォールバックは禁止。
- 欠落、HTTP エラー、不正形式、対象違い、未来時刻、期限超過は未確認。有効期間は 0 秒以上 93600 秒未満（26時間）。26時間到達時に無効。期限内でも外部削除や同期開始前の障害は検知できない。より厳密な即時性が必要なら遷移時の API 確認を別途設計する。
- 基点は http://komga.home.arpa。failed・unknown は状態不明、empty は未処理なし。両タグの有効 ID が重複したら両方とも遷移禁止。KTRS 先行で配備し、切り戻しは PP のリンク提供を先に止める。

## 出力障害の扱い

PP 未配備でも KTRS は自分の台帳側に非公開ディレクトリを作成し、PP への接続や配信確認は行わない。初回は 0700。配信開始時だけ別承認で 2750 と専用グループを設定する。消費側がいなくてもローカル出力は安全条件。

- 同期前の unknown への原子置換に失敗した場合、当該 JSON のみを取り下げ、同期を開始せず exit 2。ディレクトリまで書込不能なら古い JSON が残り得る。旧時刻を延長しない。監視で検知したら PP 側でも該当リンクを停止する。読取専用障害と外部変更が重なれば、26時間以内の古い値を静的 JSON 単独で検出することはできない。
- 最終置換に失敗した場合、置換前なら unknown のまま。置換後の fsync 失敗時は新しい結果が見える場合もある。同期自体は exit 2。Komga 変更済みの可能性があるため、再実行前に台帳と実体を照合する。MI は非ゼロを失敗と判定し自動再試行しない。
- JSON 例は [samples](samples/) に収録。試験では時刻を固定した時計に合わせて置換する。26時間ちょうど、未来、不正形式、取得タイムアウト、リンク片側欠落、両タグの ID 重複も PP 側の結合検収に含める。
