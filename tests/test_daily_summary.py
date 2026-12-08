"""날짜 단위 요약 테스트: 제외한 기준일은 합계에서 빠지고, 항상 상승 기준선이 손계산과 맞는다."""
import unittest

import pandas as pd

from app.model.daily_summary import summarize_days


def rows(base, target, version, hits, ups, n=4):
    """종목 n개: 앞의 hits개가 적중, 앞의 ups개가 실제 상승."""
    out = []
    for i in range(n):
        out.append({"code": f"{i:06d}", "base_date": base, "target_date": target, "version": version,
                    "actual_close": 100.0, "actual_return_pct": 1.0 if i < ups else -1.0, "hit": i < hits})
    return out


class DailySummaryTest(unittest.TestCase):
    def setUp(self):
        data = (rows("2026-11-27", "2026-11-30", "v0", 3, 3) + rows("2026-11-27", "2026-11-30", "v1", 3, 3)
                + rows("2026-12-01", "2026-12-02", "v0", 0, 1) + rows("2026-12-01", "2026-12-02", "v1", 4, 1)
                + rows("2026-12-02", "2026-12-03", "v0", 2, 2) + rows("2026-12-02", "2026-12-03", "v1", 2, 2))
        self.preds = pd.DataFrame(data)

    def test_excluded_base_dates_are_left_out_of_overall(self):
        res = summarize_days(self.preds, exclude_base=["2026-12-01"])
        ov = res["overall"]
        self.assertEqual(int(ov.loc["v0", "날짜수"]), 2)
        self.assertEqual(int(ov.loc["v0", "건수"]), 8)
        self.assertAlmostEqual(ov.loc["v0", "적중률"], (3 + 2) / 8)              # 12/01의 0건은 빠진다
        self.assertAlmostEqual(ov.loc["v1", "적중률"], (3 + 2) / 8)              # 12/01의 4건도 빠진다
        self.assertAlmostEqual(ov.loc["v0", "항상상승_기준선"], (3 + 2) / 8)     # 실제 상승 3개, 2개

    def test_by_day_marks_excluded_and_shows_each_version(self):
        res = summarize_days(self.preds, exclude_base=["2026-12-01"])
        d = res["by_day"].set_index("base_date")
        self.assertTrue(d.loc["2026-12-01", "제외"])
        self.assertFalse(d.loc["2026-11-27", "제외"])
        self.assertAlmostEqual(d.loc["2026-12-01", "v0 적중률"], 0.0)
        self.assertAlmostEqual(d.loc["2026-12-01", "v1 적중률"], 1.0)
        self.assertAlmostEqual(d.loc["2026-12-01", "실제 상승 비율"], 0.25)       # 종목 한 번씩만 센다(모델 수와 무관)

    def test_without_exclusion_everything_counts(self):
        ov = summarize_days(self.preds)["overall"]
        self.assertEqual(int(ov.loc["v0", "건수"]), 12)

    def test_empty_when_nothing_settled(self):
        p = self.preds.copy()
        p["actual_close"] = None
        res = summarize_days(p)
        self.assertTrue(res["by_day"].empty and res["overall"].empty)


if __name__ == "__main__":
    unittest.main()
