# KTRS-A-003 隔離検証記録　2026-12-29 JST

判定 PASS。範囲は開発版 1.1.0.dev0 の隔離検証と配備準備。
[wheel SHA256](evidence/SHA256SUMS)。wheel 内の ktrs/*.py と開発ソースは全件バイト一致。
本番の site-packages/ktrs と MI-D-015 の保管ソースを比較し、キャッシュを除き差分なし。開発起点のローカル Git は 3eadeb7。

| 検証 | 結果 |
|---|---|
| [KTRS](evidence/ktrs.log) | 既存69＋追加14、83件成功。検索変動、通信、所有権、同名、台帳保存前後の障害、再作成の確認失敗、ロック、公開情報の置換失敗を含む |
| [MI](evidence/mi.log) | 既存 test_ktrs_client.py 6件成功。systemctl の呼出、開始時刻・結果検証。実サービスは未起動 |
| [隔離 Komga](evidence/komga.log) | 本番と同一のローカルイメージ 1.30.3、network none、設定は tmpfs、合成 CBZ 2冊のみ read-only mount |
| [旧版読込](evidence/rollback.log) | 初回隔離試験で採取した台帳を MI-D-015 の v1.0.0 で読込。active、empty は受理。deletion_pending は拒否 |

## 隔離試験の判定方法

合成 Book 2冊に対象2タグと work:control を設定し、片方だけ reviewed を付けて基準を取得。読み取り専用原本の SHA-256 と Book 詳細全体を各同期後に比較。除外規則を reviewed → work:control → reviewed と切り替え、両対象で 1冊→全件除外→1冊を再現。テスト中の Book タグ操作は不要。実際の本番設定にはこの規則切替を適用しない。

ログの exit 2 は意図した障害注入。順に検索 0 件、DELETE 成功直後の応答喪失、summary 外部変更、外部削除、再作成 POST 成功直後の応答喪失、その次の再作成拒否。API 呼出後にクライアント例外を注入した。回線断の実測ではない。削除応答喪失後は次の同期で不在を確認。作成 ID 不明時は停止し、同名リストの取得・重複作成なし。

両タグの新 ID、旧所属の復元、対照リスト不変、連続 empty と unchanged、両 dry-run の全ファイル更新時刻不変、公開 JSON の ID・件数・失敗・未確認を assert した。コンテナは終了時に破棄。本番、共有検証用 unit、PP 配信とブラウザーは試験対象外。

## 再現

専用 checkout で Python 3.14、setuptools 78.1.1、既存ローカルイメージ、sudo docker と nsenter を使用。イメージのフル ID は integration/verify.sh に固定。外部 pull は行わない。

```bash
python3 -B -c 'from setuptools.build_meta import build_wheel; build_wheel("dist")'
wheel=dist/komga_tag_readlist_sync-1.1.0.dev0-py3-none-any.whl
PYTHONPATH="$PWD/$wheel" python3 -B -m unittest discover -v
bash integration/verify.sh "$wheel"
```

再ビルドは ZIP 時刻差でハッシュが変わり得る。保管済み成果物の確認には checkout 直下で `sha256sum -c docs/evidence/SHA256SUMS` を使う。
