"""keiba.go.jp 公式のデータダウンロード機能（月次 CSV）からレース結果を取り込む。

仕様と取得の決まりは公式の説明書にある:
https://www.keiba.go.jp/pdf/manual/data_pdf_manual.pdf

- プログラムでの取得が認められているのは**この機能だけ**。ほかのページは読みにいかない
- 月次ファイルは 1 日 1 回まで。別の月を続けて取るときは 10 秒以上空ける
- 月次ファイルは毎日 JST 2 時ごろに更新され、翌日以降の出馬表（結果は空）も含む

以前の HTML スクレイパーで貯めた DB と 2011-11・2026-08・2026-12 の 444 レースを突き合わせ、
レース・着順・払戻の全項目が一致することを確認している（2026-12-29）。

取れなかったことを成功扱いにしない: 列名や着差欄が想定と違えば例外で止め、あるはずの月に
ばんえいのレースが 1 つも無いときも止める（いつなら無くてよいかは _may_be_empty）。
"""

import csv
import datetime as dt
import io
import re
import sqlite3
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

import requests

from banei.config import CSV_CACHE_DIR, JST, RACES_DB
from banei.db.schema import RACES_SCHEMA, connect
from banei.net import Fetcher

URL = "https://www.keiba.go.jp/KeibaWeb/DataDownload/RaceDataDownload"
TRACK = "帯広ば"

# 着順の付かない馬は着差欄に理由が入る。右は DB の status に使ってきた表記
STATUS = {"出走取消": "取消", "競走除外": "除外", "競走中止": "中止", "失格": "失格"}

# (DB の券種名, 組番の列, 払戻金の列, 人気の列)
PAYOUT_COLUMNS: list[tuple[str, list[str], str, str]] = [
    ("単勝", ["単勝組番"], "単勝払戻金（円）", "単勝人気"),
    *[("複勝", [f"複勝組番{i}"], f"複勝払戻金{i}（円）", f"複勝人気{i}") for i in (1, 2, 3)],
    ("枠連複", ["枠複組番1", "枠複組番2"], "枠複払戻金（円）", "枠複人気"),
    ("枠連単", ["枠単組番1", "枠単組番2"], "枠単払戻金（円）", "枠単人気"),
    ("馬連複", ["馬複組番1", "馬複組番2"], "馬複払戻金（円）", "馬複人気1"),
    ("馬連単", ["馬単組番1", "馬単組番2"], "馬単払戻金（円）", "馬単人気1"),
    *[("ワイド", [f"ワイド組番{i}馬番1", f"ワイド組番{i}馬番2"],
       f"ワイド払戻金{i}（円）", f"ワイド人気{i}") for i in (1, 2, 3)],
    ("三連複", [f"３連複組番馬番{i}" for i in (1, 2, 3)], "３連複払戻金（円）", "３連複人気"),
    ("三連単", [f"３連単組番馬番{i}" for i in (1, 2, 3)], "３連単払戻金（円）", "３連単人気"),
]

Row = dict[str, str]


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def month_range(start: str, end: str) -> Iterator[tuple[int, int]]:
    """'YYYY-MM' から 'YYYY-MM' までの (年, 月) を順に返す。"""
    y, m = map(int, start.split("-"))
    ey, em = map(int, end.split("-"))
    while (y, m) <= (ey, em):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def parse_int(text: str) -> int | None:
    """数字の前に付く印（減量騎手の '☆630' など）は無視する。"""
    m = re.search(r"-?\d+", text)
    return int(m.group()) if m else None


def parse_time(text: str) -> tuple[str, float | None]:
    """'2043'（2 分 04 秒 3）を ('2:04.3', 124.3) にする。空なら ('', None)。"""
    if not text:
        return "", None
    m = re.fullmatch(r"(\d*?)(\d{1,2})(\d)", text)
    if not m or int(m.group(2)) >= 60:
        raise ValueError(f"想定外のタイム: {text!r}")
    minutes, seconds, tenth = int(m.group(1) or 0), int(m.group(2)), int(m.group(3))
    return f"{minutes}:{seconds:02d}.{tenth}", minutes * 60 + seconds + tenth / 10


def read_month(blob: bytes) -> dict[str, list[Row]]:
    """月次 ZIP の 3 つの CSV から、ばんえいの行だけを取り出す。"""
    tables = {}
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for kind in ("racelist", "horselist", "payback"):
            names = [n for n in z.namelist() if n.endswith(f"_{kind}.csv")]
            if len(names) != 1:
                raise ValueError(f"{kind} の CSV が 1 つに決まらない: {z.namelist()}")
            text = z.read(names[0]).decode("utf-8-sig")
            tables[kind] = [r for r in csv.DictReader(io.StringIO(text, newline=""))
                            if r["競馬場"] == TRACK]
    return tables


def _key(row: Row) -> tuple[str, int]:
    d = row["競走年月日"]
    return f"{d[:4]}-{d[4:6]}-{d[6:]}", int(row["レース番号"])


def _result(row: Row) -> tuple:
    """results の 1 行（race_date, race_no より後ろの列）。"""
    finish = parse_int(row["着順"])
    if finish is not None:
        status, margin = str(finish), row["着差"]
    elif row["着差"] in STATUS:
        status = STATUS[row["着差"]]
        # 取消・除外は走っていないので着差を空にする（これまでの DB と同じ持ち方）
        margin = "" if status in ("取消", "除外") else status
    else:
        raise ValueError(f"着順が無い理由が想定外: {row['着差']!r}（{_key(row)} {row['馬番']}番）")
    time_str, time_sec = parse_time(row["タイム"])
    return (
        int(row["馬番"]), None, parse_int(row["枠番"]), finish, status, row["馬名"],
        row["調教師所属"], row["性"], parse_int(row["齢"]), parse_int(row["負担重量"]),
        row["騎手名"], row["調教師"], parse_int(row["馬体重"]), parse_int(row["馬体重増減"]),
        time_str, time_sec, margin, parse_int(row["人気"]),
    )


def _payouts(rows: list[Row]) -> dict[tuple[str, str], tuple[int | None, int | None]]:
    """(券種, 組番) → (払戻金, 人気)。同着のレースは複数行に分かれるのでまとめる。"""
    out = {}
    for row in rows:
        for bet_type, combo, amount, popularity in PAYOUT_COLUMNS:
            numbers = [row[c] for c in combo if row[c]]
            # 的中票が無いときの特払いは、組番が空で払戻金だけが入る
            if numbers or row[amount]:
                out[bet_type, "-".join(numbers)] = (
                    parse_int(row[amount]), parse_int(row[popularity]))
    return out


def save_month(db: sqlite3.Connection, tables: dict[str, list[Row]], today: str) -> int:
    """終わった開催日を保存し、保存したレース数を返す。

    当日は未確定のレースが残りうるので扱わない。保存済みの日は、結果の入ったレース数が
    増えたとき（前回は途中までしか確定していなかったとき）だけ入れ直す。
    """
    horses, payouts = defaultdict(list), defaultdict(list)
    for row in tables["horselist"]:
        horses[_key(row)].append(row)
    for row in tables["payback"]:
        payouts[_key(row)].append(row)

    days: dict[str, list[Row]] = defaultdict(list)
    for row in tables["racelist"]:
        date, _ = _key(row)
        if date < today:
            days[date].append(row)

    total = 0
    for date, races in sorted(days.items()):
        finished = [r for r in races if any(h["着順"] for h in horses[_key(r)])]
        saved = db.execute(
            "SELECT n_races FROM scraped_days WHERE race_date=?", (date,)).fetchone()
        if saved and saved[0] >= len(finished):
            continue
        with db:  # 1 日ぶんをまとめて確定する。途中で例外が出たらその日は無かったことになる
            for table in ("races", "results", "payouts"):
                db.execute(f"DELETE FROM {table} WHERE race_date=?", (date,))
            for r in finished:
                key = _key(r)
                db.execute(
                    "INSERT INTO races VALUES (?,?,?,?,?,?,?)",
                    (*key, r["レース名"], parse_int(r["距離"]), r["天候"],
                     float(r["馬場"]) if r["馬場"] else None, r["条件"]))
                db.executemany(
                    "INSERT INTO results (race_date, race_no, horse_no, horse_id, bracket,"
                    " finish, status, horse_name, affiliation, sex, age, weight_carried,"
                    " jockey, trainer, horse_weight, horse_weight_diff, time_str, time_sec,"
                    " margin, popularity) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(*key, *_result(h)) for h in horses[key]])
                db.executemany(
                    "INSERT INTO payouts VALUES (?,?,?,?,?,?)",
                    [(*key, *k, *v) for k, v in _payouts(payouts[key]).items()])
            db.execute(
                "INSERT OR REPLACE INTO scraped_days VALUES (?,?,?)",
                (date, len(finished), _now().astimezone(JST).isoformat(timespec="seconds")))
        total += len(finished)
        note = "" if finished else "（中止か、ファイルがまだ更新されていない）"
        print(f"  {date}: {len(finished)}/{len(races)} レース保存{note}")
    return total


def _may_be_empty(year: int, month: int, today: str) -> bool:
    """その月のレースがまだ 1 つも無くてもおかしくないか。

    2007-04 以降、開催の無い月は無い。月の最初の開催日は、シーズンが下旬に始まる年の
    ある 4 月を除いて、どの月も 5 日までに来ている。余裕をみて 7 日までは待つ。
    """
    return f"{year}-{month:02d}" >= today[:7] and (month == 4 or int(today[8:]) <= 7)


def download(fetcher: Fetcher, year: int, month: int, cache_dir: Path) -> bytes:
    """月次 ZIP を返す。今日（JST）取ったものが手元にあれば使い、1 日 1 回の上限を守る。"""
    path = cache_dir / f"{year}{month:02d}_race.zip"
    today = _now().astimezone(JST).date()
    if path.exists() and dt.datetime.fromtimestamp(path.stat().st_mtime, JST).date() == today:
        print(f"{year}-{month:02d}: 今日取得したファイルを使う")
        return path.read_bytes()
    blob = fetcher.get(URL, {"type": "monthly", "k_year": year, "k_month": month})
    if not zipfile.is_zipfile(io.BytesIO(blob)):
        raise ValueError(f"{year}-{month:02d}: ZIP ではない応答（先頭 {blob[:60]!r}）")
    cache_dir.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    print(f"{year}-{month:02d}: 取得した（{len(blob):,} バイト）")
    return blob


def ingest(
    start: str,
    end: str,
    db_path: Path | str = RACES_DB,
    cache_dir: Path | str = CSV_CACHE_DIR,
) -> None:
    """start('YYYY-MM') から end('YYYY-MM') までのレース結果を取り込む。"""
    fetcher = Fetcher()
    # 開催日は JST。GitHub ランナーのローカル時刻は UTC なので、ローカル日付で判定しない。
    today = _now().astimezone(JST).date().isoformat()
    db = connect(db_path, RACES_SCHEMA)
    try:
        for year, month in month_range(start, end):
            may_be_empty = _may_be_empty(year, month, today)
            try:
                tables = read_month(download(fetcher, year, month, Path(cache_dir)))
            except requests.HTTPError as e:
                if may_be_empty and e.response is not None and e.response.status_code == 404:
                    print(f"警告 {year}-{month:02d}: 今月のファイルがまだ無い")
                    continue
                raise
            if not tables["racelist"] and not may_be_empty:
                raise ValueError(f"{year}-{month:02d}: {TRACK} のレースが 1 つも無い")
            print(f"{year}-{month:02d}: {save_month(db, tables, today)} レースを保存")
    finally:
        db.close()
