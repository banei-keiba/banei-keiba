# banei-keiba

ばんえい競馬（帯広）のデータ収集・分析。

レース結果を収集して SQLite に蓄積し、LightGBM で勝率モデルを学習して
バックテストする。将来的にはここで得られた集計・分析結果を Web サイトとして公開する。

技術方針とロードマップは [docs/architecture.md](docs/architecture.md) を参照。

## データ公開方針

**収集した生データをそのまま表示・配布しない。** 公開するのは集計値・派生指標・
分析結果のみで、個別レースの着順表やオッズ一覧は出さない。判断基準は「そのページを全部
集めれば元のデータベースが復元できてしまうか」。詳細は
[docs/architecture.md §3.4](docs/architecture.md)。

このリポジトリに `.db` ファイルは含まれない（`data/` は .gitignore 済み）。

## セットアップ

```bash
uv sync --all-extras
```

収集だけを行う場合は重い ML 依存を省ける。

```bash
uv sync
```

## 使い方

データは既定で `data/` 配下に置かれる（`BANEI_DATA_DIR` で変更可）。

```bash
# レース結果を取り込む（keiba.go.jp 公式の月次 CSV）
uv run banei ingest --start 2024-01 --end 2024-12

# 払戻金ベースの戦略バックテスト
uv run banei backtest

# 収集したデータを検証（異常があれば非ゼロ終了）
uv run banei validate
```

月次ファイルは公式の決まりで 1 日 1 回まで。その日に取ったファイルは `data/nar/` から使い回し、
月と月の間は 12 秒空ける。取り込み済みの開催日はスキップするので、中断しても再実行すればよい。

## データ

| DB | テーブル | 内容 |
|---|---|---|
| `banei.db` | `races` | レース情報（レース名・距離・天候・**馬場水分**・条件） |
| | `results` | 着順（馬名・性齢・積載重量・騎手・調教師・馬体重・タイム・人気） |
| | `payouts` | 払戻金（単勝〜三連単、100円あたり） |
| | `scraped_days` | 取得済み開催日の管理 |

主キーは `(race_date, race_no [, horse_no])`。着順が付かない馬は `finish` が NULL で
`status` に理由（取消・除外・中止・失格）が入る。

オッズは収集していない（理由は [CLAUDE.md](CLAUDE.md) の「オッズは持たない」）。

## バックアップ

生データは非公開リポジトリのリリースアセットへ退避する。

```bash
./scripts/backup-db.sh
```

`VACUUM INTO` で一貫性のあるスナップショットを取り（収集中でも安全）、`integrity_check` を
通してから gzip して上げる。92MB → 22MB。復元は:

```bash
gh release download latest --repo banei-keiba/banei-db-backup --dir data --pattern banei.db.gz
gunzip data/banei.db.gz
```

詳細は [docs/architecture.md](docs/architecture.md) の Phase 0 を参照。

## 自動収集

`.github/workflows/daily.yml` が毎日 JST 03:30 に実行する。

```
バックアップから DB を復元 → ingest → validate → バックアップ
```

検証を通ったデータだけが書き戻される。

動作には `BACKUP_TOKEN` シークレットが必要（バックアップ用の非公開リポジトリへの
Contents: Read and write 権限）。詳細は [docs/architecture.md](docs/architecture.md) の Phase 1 を参照。

## 開発

```bash
uv run ruff check .
uv run pytest
```

## 注意

- 取得するのは公式のダウンロード機能の月次ファイルだけ（[説明書](https://www.keiba.go.jp/pdf/manual/data_pdf_manual.pdf)
  の決まりに従う）。User-Agent に本リポジトリの URL を含めている
- バックテストの結果は的中を保証するものではない
