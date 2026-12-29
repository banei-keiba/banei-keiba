"""公式 CSV の取り込みのテスト。

public リポジトリなので実データは置かない。列名と値の形だけを公式の説明書と同じにした
架空の行を、テストの中で ZIP にして使う。実データとの一致は別に確かめてある
（nar_csv.py の冒頭）。
"""

import csv
import datetime as dt
import io
import os
import sqlite3
import zipfile

import pytest
import requests

from banei import net
from banei.ingest import nar_csv
from banei.validate import run as validate

RACELIST = ["競馬場", "競走年月日", "レース番号", "レース名", "距離", "天候", "馬場", "条件"]
HORSELIST = [
    "競馬場", "競走年月日", "レース番号", "枠番", "馬番", "馬名", "性", "齢", "騎手名", "負担重量",
    "調教師", "調教師所属", "馬体重", "馬体重増減", "着順", "タイム", "着差", "人気",
]
PAYBACK = ["競馬場", "競走年月日", "レース番号"] + list(dict.fromkeys(
    c for _, combo, amount, pop in nar_csv.PAYOUT_COLUMNS for c in (*combo, amount, pop)))

# JST では 10/11 05:27、UTC ではまだ 10/10。日次は JST の未明に UTC のランナーで動く
RUNNER_NOW = dt.datetime(2026, 10, 10, 20, 27, tzinfo=dt.UTC)


def race(date="20261010", no="1", track="帯広ば", **kw):
    return {"競馬場": track, "競走年月日": date, "レース番号": no, "レース名": "テスト特別Ａ１",
            "距離": "200", "天候": "晴", "馬場": "2.4", "条件": "混合　３歳以上 規定"} | kw


def horse(no, finish, date="20261010", race_no="1", track="帯広ば", **kw):
    return {"競馬場": track, "競走年月日": date, "レース番号": race_no, "枠番": no, "馬番": no,
            "馬名": f"テストウマ{no}", "性": "牡", "齢": "4", "騎手名": "騎手甲", "負担重量": "600",
            "調教師": "調教乙", "調教師所属": "ばんえい", "馬体重": "1005", "馬体重増減": "+7",
            "着順": finish, "タイム": "2043" if finish else "", "人気": no} | kw


def payback(date="20261010", no="1", track="帯広ば", **kw):
    return {"競馬場": track, "競走年月日": date, "レース番号": no,
            "単勝組番": "1", "単勝払戻金（円）": "230", "単勝人気": "1"} | kw


def make_zip(races, horses, paybacks, horse_columns=HORSELIST):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for kind, columns, rows in (("racelist", RACELIST, races),
                                    ("horselist", horse_columns, horses),
                                    ("payback", PAYBACK, paybacks)):
            text = io.StringIO(newline="")
            w = csv.DictWriter(text, columns, restval="", extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
            z.writestr(f"202610_{kind}.csv", text.getvalue().encode("utf-8-sig"))
    return buf.getvalue()


def one_race(**kw):
    return make_zip([race(**kw)], [horse("1", "1", **kw), horse("2", "2", **kw)], [payback(**kw)])


class FakeFetcher:
    """月ごとの応答を返す Fetcher の代役。例外を入れておくとそれを投げる。"""

    def __init__(self, by_month):
        self.by_month, self.calls = by_month, []

    def get(self, url, params=None):
        assert url == nar_csv.URL and params["type"] == "monthly"
        month = f"{params['k_year']}-{params['k_month']:02d}"
        self.calls.append(month)
        if isinstance(self.by_month[month], Exception):
            raise self.by_month[month]
        return self.by_month[month]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """ingest を、通信なし・時刻固定で動かす。"""
    class World:
        db = tmp_path / "banei.db"
        cache = tmp_path / "nar"
        now = RUNNER_NOW

        def ingest(self, by_month, start="2026-10", end="2026-10", keep_cache=False):
            if not keep_cache:
                for p in self.cache.glob("*.zip"):
                    p.unlink()
            fetcher = FakeFetcher(by_month)
            monkeypatch.setattr(nar_csv, "Fetcher", lambda: fetcher)
            monkeypatch.setattr(nar_csv, "_now", lambda: self.now)
            nar_csv.ingest(start, end, self.db, self.cache)
            return fetcher.calls

        def rows(self, sql):
            con = sqlite3.connect(self.db)
            try:
                return con.execute(sql).fetchall()
            finally:
                con.close()

    return World()


def http_error(status):
    resp = requests.Response()
    resp.status_code = status
    return requests.HTTPError(f"{status}", response=resp)


class TestParse:
    @pytest.mark.parametrize(("text", "expected"), [
        ("2043", ("2:04.3", 124.3)), ("1054", ("1:05.4", 65.4)),
        ("422", ("0:42.2", 42.2)), ("9599", ("9:59.9", 599.9)), ("", ("", None))])
    def test_time(self, text, expected):
        assert nar_csv.parse_time(text) == (expected[0], pytest.approx(expected[1]))

    @pytest.mark.parametrize("text", ["2:04.3", "1754", "取消"])
    def test_unexpected_time_stops(self, text):
        with pytest.raises(ValueError, match="想定外のタイム"):
            nar_csv.parse_time(text)

    @pytest.mark.parametrize(("text", "expected"), [
        ("☆630", 630), ("+12", 12), ("-8", -8), ("0", 0), ("", None)])
    def test_int(self, text, expected):
        assert nar_csv.parse_int(text) == expected

    def test_month_range_crosses_year(self):
        assert list(nar_csv.month_range("2025-11", "2026-02")) == [
            (2025, 11), (2025, 12), (2026, 1), (2026, 2)]


class TestSavedRows:
    def test_race_and_result(self, world):
        world.ingest({"2026-10": one_race()})
        assert world.rows("SELECT * FROM races") == [
            ("2026-10-10", 1, "テスト特別Ａ１", 200, "晴", 2.4, "混合　３歳以上 規定")]
        assert world.rows("SELECT * FROM results WHERE horse_no=1") == [
            ("2026-10-10", 1, 1, None, 1, 1, "1", "テストウマ1", "ばんえい", "牡", 4, 600,
             "騎手甲", "調教乙", 1005, 7, "2:04.3", 124.3, "", 1)]

    def test_other_tracks_are_ignored(self, world):
        blob = make_zip([race(), race(track="門別")],
                        [horse("1", "1"), horse("1", "1", track="門別", 馬名="ヨソノウマ")],
                        [payback(), payback(track="門別", **{"単勝払戻金（円）": "990"})])
        world.ingest({"2026-10": blob})
        assert world.rows("SELECT horse_name FROM results") == [("テストウマ1",)]
        assert world.rows("SELECT amount FROM payouts") == [(230,)]

    @pytest.mark.parametrize(("reason", "status", "margin"), [
        ("出走取消", "取消", ""), ("競走除外", "除外", ""),
        ("競走中止", "中止", "中止"), ("失格", "失格", "失格")])
    def test_horse_without_finish(self, world, reason, status, margin):
        blob = make_zip([race()], [horse("1", "1"), horse("2", "", 着差=reason)], [payback()])
        world.ingest({"2026-10": blob})
        assert world.rows("SELECT finish, status, margin, time_sec FROM results WHERE horse_no=2") \
            == [(None, status, margin, None)]

    def test_unknown_reason_stops_and_saves_nothing_of_the_day(self, world):
        blob = make_zip([race(), race(no="2")],
                        [horse("1", "1"), horse("1", "1", race_no="2"),
                         horse("2", "", race_no="2", 着差="未知の理由")],
                        [payback(), payback(no="2")])
        with pytest.raises(ValueError, match="未知の理由"):
            world.ingest({"2026-10": blob})
        for table in ("races", "results", "payouts", "scraped_days"):
            assert world.rows(f"SELECT COUNT(*) FROM {table}") == [(0,)]

    def test_dead_heat_payouts_span_two_rows(self, world):
        combo = {"馬複組番1": "1", "馬複組番2": "2", "馬複払戻金（円）": "400", "馬複人気1": "2"}
        blob = make_zip([race()], [horse("1", "1"), horse("2", "1", 着差="同着")], [
            payback(**combo),
            payback(**combo | {"単勝組番": "2", "単勝払戻金（円）": "310", "単勝人気": "3"})])
        world.ingest({"2026-10": blob})
        assert world.rows("SELECT bet_type, combination, amount, popularity FROM payouts"
                          " ORDER BY 1, 2") == [
            ("単勝", "1", 230, 1), ("単勝", "2", 310, 3), ("馬連複", "1-2", 400, 2)]

    def test_special_payout_has_no_combination(self, world):
        """的中票が無いと 70 円の特払いになり、組番が空のまま払戻金だけが入る。"""
        blob = make_zip([race()], [horse("1", "1")],
                        [payback(**{"３連単払戻金（円）": "70"})])
        world.ingest({"2026-10": blob})
        assert world.rows("SELECT combination, amount, popularity FROM payouts"
                          " WHERE bet_type='三連単'") == [("", 70, None)]

    def test_saved_db_passes_validation(self, world):
        world.ingest({"2026-10": one_race()})
        assert validate(world.db, verbose=False) == 0


class TestWhichDays:
    def test_yesterday_in_jst_is_saved_and_today_is_not(self, world):
        """ランナーの日付（UTC）で判定すると 10/10 が「今日」になり、1 日遅れる。"""
        blob = make_zip([race(), race(date="20261011")],
                        [horse("1", "1"), horse("1", "1", date="20261011")],
                        [payback(), payback(date="20261011")])
        world.ingest({"2026-10": blob})
        assert world.rows("SELECT race_date FROM scraped_days") == [("2026-10-10",)]

    def test_day_is_filled_in_when_results_arrive_later(self, world):
        races = [race(), race(no="2")]
        half = make_zip(races, [horse("1", "1"), horse("1", "", race_no="2")], [payback()])
        full = make_zip(races, [horse("1", "1"), horse("1", "1", race_no="2")],
                        [payback(), payback(no="2")])
        world.ingest({"2026-10": half})
        assert world.rows("SELECT race_no FROM races") == [(1,)]
        world.ingest({"2026-10": full})
        assert world.rows("SELECT race_no FROM races") == [(1,), (2,)]
        assert world.rows("SELECT n_races FROM scraped_days") == [(2,)]

    def test_saved_day_is_left_alone(self, world):
        """取り込み済みの日は、ファイルの中身が減ったり変わったりしても書き換えない。"""
        world.ingest({"2026-10": one_race()})
        before = world.rows("SELECT * FROM scraped_days")
        world.now = RUNNER_NOW + dt.timedelta(days=1)
        world.ingest({"2026-10": make_zip([race()], [horse("1", "")], [])})
        world.ingest({"2026-10": make_zip([race(レース名="別名")], [horse("1", "1")], [])})
        assert world.rows("SELECT * FROM scraped_days") == before
        assert world.rows("SELECT name FROM races") == [("テスト特別Ａ１",)]
        assert world.rows("SELECT COUNT(*) FROM payouts") == [(1,)]

    def test_day_without_results_is_recorded_as_zero(self, world):
        world.ingest({"2026-10": make_zip([race()], [horse("1", "")], [])})
        assert world.rows("SELECT race_date, n_races FROM scraped_days") == [("2026-10-10", 0)]
        assert world.rows("SELECT COUNT(*) FROM races") == [(0,)]


class TestFailuresAreVisible:
    """取れなかったのに成功に見えると、オッズのときのように何か月も気づけない。"""

    EMPTY = make_zip([race(track="門別")], [], [])

    @pytest.mark.parametrize("status", [403, 404, 500])
    def test_http_error_stops(self, world, status):
        with pytest.raises(requests.HTTPError):
            world.ingest({"2026-10": http_error(status)})

    @pytest.mark.parametrize("answer", [EMPTY, http_error(404)])
    def test_missing_month_is_tolerated_only_early_in_the_month(self, world, answer):
        world.now = dt.datetime(2026, 11, 6, 20, 0, tzinfo=dt.UTC)  # JST 11/7
        world.ingest({"2026-10": one_race(), "2026-11": answer}, "2026-10", "2026-11")
        world.now = dt.datetime(2026, 11, 7, 20, 0, tzinfo=dt.UTC)  # JST 11/8
        with pytest.raises((ValueError, requests.HTTPError)):
            world.ingest({"2026-11": answer}, "2026-11", "2026-11")

    def test_april_starts_late(self, world):
        world.now = dt.datetime(2027, 4, 20, 20, 0, tzinfo=dt.UTC)
        world.ingest({"2027-04": self.EMPTY}, "2027-04", "2027-04")
        with pytest.raises(ValueError, match="1 つも無い"):
            world.ingest({"2027-03": self.EMPTY}, "2027-03", "2027-03")

    def test_early_403_is_not_tolerated(self, world):
        world.now = dt.datetime(2026, 11, 1, 20, 0, tzinfo=dt.UTC)
        with pytest.raises(requests.HTTPError):
            world.ingest({"2026-11": http_error(403)}, "2026-11", "2026-11")

    def test_html_answer_stops_and_is_not_cached(self, world):
        with pytest.raises(ValueError, match="ZIP ではない"):
            world.ingest({"2026-10": b"<html>maintenance</html>"})
        assert not list(world.cache.glob("*"))

    def test_renamed_column_stops(self, world):
        columns = ["着 順" if c == "着順" else c for c in HORSELIST]
        blob = make_zip([race()], [horse("1", "1")], [payback()], horse_columns=columns)
        with pytest.raises(KeyError, match="着順"):
            world.ingest({"2026-10": blob})


class TestOncePerDay:
    def test_same_day_reuses_the_file(self, world):
        assert world.ingest({"2026-10": one_race()}) == ["2026-10"]
        path = world.cache / "202610_race.zip"
        os.utime(path, (RUNNER_NOW.timestamp(),) * 2)
        assert world.ingest({}, keep_cache=True) == []

    def test_next_day_fetches_again(self, world):
        world.ingest({"2026-10": one_race()})
        path = world.cache / "202610_race.zip"
        # JST で日付が変わる前（10/10 23:59）に取ったファイル
        os.utime(path, (dt.datetime(2026, 10, 10, 14, 59, tzinfo=dt.UTC).timestamp(),) * 2)
        assert world.ingest({"2026-10": one_race()}, keep_cache=True) == ["2026-10"]


class TestFetcher:
    @pytest.fixture
    def web(self, monkeypatch):
        """時計と通信を差し替える。answers に状態コードを並べ、sleeps に待った秒数が残る。"""
        class Web:
            clock, sleeps, answers, asked = 100.0, [], [], 0

            def sleep(self, seconds):
                self.sleeps.append(seconds)
                self.clock += seconds

            def get(self, url, params=None, timeout=None):
                self.asked += 1
                resp = requests.Response()
                resp.status_code, resp._content = self.answers.pop(0), b"ok"
                return resp

        web = Web()
        web.sleeps, web.answers = [], []
        monkeypatch.setattr(net.time, "sleep", web.sleep)
        monkeypatch.setattr(net.time, "monotonic", lambda: web.clock)
        web.fetcher = net.Fetcher()
        monkeypatch.setattr(web.fetcher.session, "get", web.get)
        return web

    def test_waits_at_least_ten_seconds_between_files(self, web):
        web.answers = [200, 200]
        web.fetcher.get("u")
        assert web.sleeps == []
        web.clock += 3
        web.fetcher.get("u")
        assert sum(web.sleeps) + 3 >= 10

    @pytest.mark.parametrize("status", [403, 404])
    def test_refusal_is_not_retried(self, web, status):
        web.answers = [status, 200]
        with pytest.raises(requests.HTTPError):
            web.fetcher.get("u")
        assert web.asked == 1

    def test_server_error_is_retried_with_the_same_wait(self, web):
        web.answers = [500, 503, 200]
        assert web.fetcher.get("u") == b"ok"
        assert len(web.sleeps) == 2 and min(web.sleeps) >= 10

    def test_gives_up_after_three_attempts(self, web):
        web.answers = [500, 500, 500, 200]
        with pytest.raises(requests.HTTPError):
            web.fetcher.get("u")
        assert web.asked == 3
