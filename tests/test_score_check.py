"""점수 진단 테스트: 심어 둔 신호는 찾아내고, 잡음은 신호가 없다고 나온다."""
import unittest

import numpy as np
import pandas as pd

from app.model.score_check import date_level_check, score_diagnostics


def make(days=6, n=20, seed=0):
    rng = np.random.default_rng(seed)
    f, p = [], []
    for d in range(days):
        base = f"2026-12-{d + 1:02d}"
        market = 1.0 if d % 2 == 0 else -1.0            # 날짜마다 같은 값(미국 점수 역할)
        for i in range(n):
            good = rng.normal()                          # 실제 수익률과 같은 방향으로 움직이는 점수
            noise = rng.normal()                         # 수익률과 무관한 점수
            ret = good + 0.1 * rng.normal()
            code = f"{i:06d}"
            f.append({"code": code, "base_date": base, "good": good, "noise": noise, "market": market})
            p.append({"code": code, "base_date": base, "actual_return_pct": ret + market})
    return pd.DataFrame(f), pd.DataFrame(p)


class ScoreCheckTest(unittest.TestCase):
    def test_planted_signal_is_found_and_noise_is_not(self):
        f, p = make()
        t = score_diagnostics(f, p, ["good", "noise"]).set_index("점수")
        self.assertGreater(t.loc["good", "순위상관(IC)"], 0.8)
        self.assertEqual(t.loc["good", "IC>0 날짜비율"], 1.0)
        self.assertLess(abs(t.loc["noise", "순위상관(IC)"]), 0.4)
        self.assertEqual(int(t.loc["good", "날짜수"]), 6)

    def test_same_value_per_day_score_has_no_rank_ic_but_date_level_works(self):
        f, p = make()
        t = score_diagnostics(f, p, ["market"]).set_index("점수")
        self.assertTrue(np.isnan(t.loc["market", "순위상관(IC)"]))       # 같은 날 모두 같은 값이면 순위를 못 매김
        d = date_level_check(f, p, ["market"]).set_index("점수")
        self.assertEqual(d.loc["market", "날짜 단위 방향 일치율"], 1.0)
        self.assertGreater(d.loc["market", "날짜 단위 상관"], 0.9)

    def test_excluded_dates_and_empty(self):
        f, p = make()
        t = score_diagnostics(f, p, ["good"], exclude_base=["2026-12-01", "2026-12-02"]).set_index("점수")
        self.assertEqual(int(t.loc["good", "날짜수"]), 4)
        p2 = p.assign(actual_return_pct=np.nan)
        self.assertTrue(score_diagnostics(f, p2, ["good"]).empty)
        self.assertTrue(date_level_check(f, p2, ["good"]).empty)

    def test_few_stocks_per_day_skips_rank_correlation(self):
        f, p = make(n=5)
        t = score_diagnostics(f, p, ["good"]).set_index("점수")
        self.assertTrue(np.isnan(t.loc["good", "순위상관(IC)"]))


if __name__ == "__main__":
    unittest.main()
