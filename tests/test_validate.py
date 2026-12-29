"""検証ロジックのテスト。

正常データが通ることだけでなく、**異常を注入したときに実際に落ちること**を確認する。
検知しない検証器は無いのと同じなので、こちらが本体。
"""

import sqlite3

import pytest

from banei import validate
from banei.db.schema import RACES_SCHEMA


def build_races_db(path):
    con = sqlite3.connect(path)
    con.executescript(RACES_SCHEMA)
    con.execute("INSERT INTO races VALUES ('2026-08-03',1,'テストＣ１',200,'曇',3.2,'条件')")
    for horse_no, finish in ((1, 1), (2, 2)):
        con.execute(
            "INSERT INTO results (race_date,race_no,horse_no,horse_id,bracket,finish,status,"
            "horse_name,affiliation,sex,age,weight_carried,jockey,trainer,horse_weight,"
            "horse_weight_diff,time_str,time_sec,margin,popularity)"
            " VALUES ('2026-08-03',1,?,NULL,?,?,?,?,'ばんえい','牡',5,700,'騎手','調教',"
            "950,10,'1:05.4',65.4,'',1)",
            (horse_no, horse_no, finish, str(finish), f"テストホース{horse_no}"),
        )
    con.execute("INSERT INTO payouts VALUES ('2026-08-03',1,'単勝','1',340,1)")
    con.execute("INSERT INTO scraped_days VALUES ('2026-08-03',1,'2026-08-04T00:00:00')")
    con.commit()
    con.close()


@pytest.fixture
def races(tmp_path):
    path = tmp_path / "banei.db"
    build_races_db(path)
    return path


def corrupt(path, sql):
    con = sqlite3.connect(path)
    con.execute(sql)
    con.commit()
    con.close()


def test_valid_data_passes(races):
    assert validate.run(races, verbose=False) == 0


class TestDetectsRaceAnomalies:
    """レース結果側の異常。いずれも検知して 1 を返さなければならない。"""

    @pytest.mark.parametrize(("label", "sql"), [
        ("孤立した results",
         "INSERT INTO results (race_date,race_no,horse_no,horse_name,sex,age,weight_carried)"
         " VALUES ('2026-08-04',9,1,'孤児','牡',5,700)"),
        ("results が無いレース",
         "INSERT INTO races VALUES ('2026-08-05',1,'空',200,'曇',3.2,'条件')"),
        ("horse_name が空", "UPDATE results SET horse_name='' WHERE horse_no=1"),
        ("単勝払戻の欠落", "DELETE FROM payouts WHERE bet_type='単勝'"),
        ("払戻金が 0 円", "UPDATE payouts SET amount=0"),
        ("race_no が範囲外", "UPDATE races SET race_no=99"),
        ("着順が範囲外", "UPDATE results SET finish=99 WHERE horse_no=1"),
        ("距離が範囲外", "UPDATE races SET distance_m=5000"),
        ("馬場水分が欠損", "UPDATE races SET moisture=NULL"),
        ("馬齢が範囲外", "UPDATE results SET age=99 WHERE horse_no=1"),
        ("積載重量が範囲外", "UPDATE results SET weight_carried=99 WHERE horse_no=1"),
        ("性別が想定外", "UPDATE results SET sex='X' WHERE horse_no=1"),
        ("n_races が範囲外", "UPDATE scraped_days SET n_races=99"),
    ])
    def test_detected(self, races, label, sql):
        corrupt(races, sql)
        assert validate.run(races, verbose=False) == 1, f"{label} を検知できていない"


class TestAcceptsLegitimatePatterns:
    """実データに存在する正常パターンを異常扱いしないこと。"""

    def test_dead_heat_is_not_an_error(self, races):
        # 同着は 19 年間で 37 レース存在する
        corrupt(races, "UPDATE results SET finish=1 WHERE horse_no=2")
        assert validate.run(races, verbose=False) == 0

    def test_scratched_horse_is_not_an_error(self, races):
        corrupt(races, "UPDATE results SET finish=NULL, status='取消' WHERE horse_no=2")
        assert validate.run(races, verbose=False) == 0

    def test_special_payout_without_winning_tickets(self, races):
        """的中票が無いときの特払い（70 円・組番は空）。2011〜2017 に 8 件ある。"""
        corrupt(races, "INSERT INTO payouts VALUES ('2026-08-03',1,'三連複','',70,NULL)")
        assert validate.run(races, verbose=False) == 0

    def test_cancelled_meeting_is_only_a_warning(self, races):
        # 中止で n_races=0 の開催日は 6 日実在する
        corrupt(races, "INSERT INTO scraped_days VALUES ('2026-08-04',0,'2026-08-05T00:00:00')")
        assert validate.run(races, verbose=False) == 0

    def test_two_empty_days_in_a_row_stop_until_results_arrive(self, races):
        """中止が 2 開催日続いたことは無い。続いたら結果を取れていない疑いとして止める。"""
        corrupt(races, "INSERT INTO scraped_days VALUES ('2026-08-04',0,''), ('2026-08-05',0,'')")
        assert validate.run(races, verbose=False) == 1
        corrupt(races, "INSERT INTO scraped_days VALUES ('2026-08-08',12,'')")
        assert validate.run(races, verbose=False) == 0
