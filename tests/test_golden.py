"""保存 HTML → 期待レコードのゴールデンテスト。

フィクスチャは実 HTML ではなく構造を再現した合成 HTML（tests/fixtures/README.md 参照）。
検証対象はこちらのパーサのロジックであり、相手サイトの構造変更は `banei validate` で検知する。
"""

from pathlib import Path

import pytest

from banei.ingest.results import parse_result_page

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def parsed():
    return parse_result_page(fixture("result_page.html"))


class TestResultPageRace:
    def test_name_from_h3(self, parsed):
        assert parsed["race"]["name"] == "テスト記念Ｃ１－３"

    def test_distance_from_conditions(self, parsed):
        assert parsed["race"]["distance_m"] == 200

    def test_weather(self, parsed):
        assert parsed["race"]["weather"] == "曇"

    def test_moisture(self, parsed):
        assert parsed["race"]["moisture"] == pytest.approx(3.2)

    def test_conditions_kept_raw(self, parsed):
        assert "電話投票コード" in parsed["race"]["conditions"]


class TestResultPageHorses:
    def test_all_rows_parsed(self, parsed):
        assert [r["horse_no"] for r in parsed["results"]] == [1, 2, 3]

    def test_winner(self, parsed):
        r = parsed["results"][0]
        assert r == {
            "horse_no": 1,
            "horse_id": "20190001234",
            "bracket": 1,
            "finish": 1,
            "status": "1",
            "horse_name": "テストホースア",
            "affiliation": "ばんえい",
            "sex": "牡",
            "age": 5,
            "weight_carried": 700,
            "jockey": "一号騎手",
            "trainer": "一号調教",
            "horse_weight": 950,
            "horse_weight_diff": 12,
            "time_str": "1:05.4",
            "time_sec": pytest.approx(65.4),
            "margin": "",
            "popularity": 2,
        }

    def test_apprentice_mark_stripped_from_jockey(self, parsed):
        # 元セルは "☆一号騎手 （ばんえい）"
        assert parsed["results"][0]["jockey"] == "一号騎手"

    def test_horse_id_absent_without_link(self, parsed):
        assert parsed["results"][1]["horse_id"] is None

    def test_negative_weight_diff(self, parsed):
        assert parsed["results"][1]["horse_weight_diff"] == -6

    def test_margin_kept(self, parsed):
        assert parsed["results"][1]["margin"] == "大差"

    def test_same_bracket_second_horse(self, parsed):
        # 馬番2と3はどちらも枠2
        assert parsed["results"][1]["bracket"] == 2
        assert parsed["results"][2]["bracket"] == 2

    def test_scratched_horse(self, parsed):
        r = parsed["results"][2]
        assert r["finish"] is None
        assert r["status"] == "中止"
        assert r["horse_weight"] is None
        assert r["horse_weight_diff"] is None
        assert r["time_sec"] is None
        assert r["popularity"] is None


class TestResultPagePayouts:
    def test_four_and_three_cell_rows(self, parsed):
        assert parsed["payouts"] == [
            {"bet_type": "単勝", "combination": "1", "amount": 340, "popularity": 2},
            {"bet_type": "複勝", "combination": "1", "amount": 110, "popularity": 2},
            {"bet_type": "複勝", "combination": "2", "amount": 130, "popularity": 1},
            {"bet_type": "馬連複", "combination": "1-2", "amount": 450, "popularity": 3},
        ]

    def test_row_without_yen_is_skipped(self, parsed):
        assert all(p["bet_type"] != "参考" for p in parsed["payouts"])


class TestResultPageUnfinished:
    def test_returns_none(self):
        assert parse_result_page(fixture("result_page_unfinished.html")) is None

    def test_empty_html_returns_none(self):
        assert parse_result_page("<html><body>準備中</body></html>") is None
