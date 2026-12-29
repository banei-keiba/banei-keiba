"""banei コマンドのエントリポイント。

分析系サブコマンド（backtest）は `ml` エクストラを必要とする。
収集系だけを回す CI で重い依存を入れずに済むよう、import は各ハンドラ内で行う。
"""

import argparse

from banei.config import RACES_DB, REQUEST_INTERVAL


def _add_interval(p: argparse.ArgumentParser) -> None:
    p.add_argument("--interval", type=float, default=REQUEST_INTERVAL,
                   help=f"リクエスト間隔秒 (default: {REQUEST_INTERVAL})")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="banei", description="ばんえい競馬のデータ収集・分析")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("scrape", help="レース結果を収集 (keiba.go.jp)")
    p.add_argument("--start", required=True, metavar="YYYY-MM")
    p.add_argument("--end", required=True, metavar="YYYY-MM")
    p.add_argument("--db", default=RACES_DB)
    _add_interval(p)

    p = sub.add_parser("export", help="公開用の集計を JSON へ書き出す")
    p.add_argument("--db", default=RACES_DB)
    p.add_argument("--out-dir", default="web/src/data")

    p = sub.add_parser("validate", help="収集したデータを検証（異常があれば非ゼロ終了）")
    p.add_argument("--db", default=RACES_DB)
    p.add_argument("--quiet", action="store_true", help="正常な項目を表示しない")

    p = sub.add_parser("backtest", help="払戻金ベースの戦略バックテスト")
    p.add_argument("--db", default=RACES_DB)

    return ap


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)

    if args.command == "export":
        from banei import export
        export.run(args.db, args.out_dir)
        return

    if args.command == "validate":
        from banei import validate
        raise SystemExit(validate.run(args.db, verbose=not args.quiet))

    if args.command == "scrape":
        from banei.ingest import results
        results.scrape(args.start, args.end, args.db, args.interval)
    elif args.command == "backtest":
        from banei.backtest import strategies
        strategies.run(args.db)


if __name__ == "__main__":
    main()
