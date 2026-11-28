"""M4 테스트: 학습용 표 만들기, 릿지, walk-forward, 평가와 합격 판정, DB에서 표 읽기."""
import math
import unittest
from datetime import date, timedelta

import numpy as np
import pandas as pd

from app.features.builder import FEATURE_COLUMNS, build_features
from app.model.dataset import PANEL_COLUMNS, build_panel, build_stock_panel, load_panel, memoized
from app.model.evaluate import evaluate, format_report, hit_flags, paired_diff, should_activate
from app.model.walkforward import (VARIANTS, WalkForwardParams, fit_final, fit_ridge, make_folds, run_walk_forward, select_alpha,
                                   v0_predictions, weights_dict)
from app.model.weights import V0_WEIGHTS
from app.settings import Settings
from tests.backends import HAVE_SQLALCHEMY, FakeBackend, SqliteBackend, kr_days
from tests.test_calendar import make
from tests.test_prediction import index_frame, price_frame, us_days

CAL = make()
SETTINGS = Settings()


def synthetic_panel(n_dates=700, n_codes=20, signal=None, noise=1.0, seed=0):
    """점수는 무작위, 정답 = signal 가중합 + 잡음. 날짜는 평일."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2022-01-03", periods=n_dates)
    rows = []
    for d in dates:
        X = rng.uniform(-1, 1, size=(n_codes, len(FEATURE_COLUMNS)))
        y = X @ signal + rng.normal(0, noise, n_codes) if signal is not None else rng.normal(0, noise, n_codes)
        for i in range(n_codes):
            rows.append({"code": f"{i:06d}", "base_date": d, "target_date": d + pd.Timedelta(days=1),
                         **dict(zip(FEATURE_COLUMNS, X[i])), "ret_pct": y[i], "prev_ret_pct": rng.normal(0, noise)})
    return pd.DataFrame(rows)[PANEL_COLUMNS]


class FoldTest(unittest.TestCase):
    def test_folds_are_ordered_non_overlapping_and_roll_by_step(self):
        dates = pd.bdate_range("2022-01-03", periods=750)
        folds = make_folds(dates, WalkForwardParams())
        self.assertEqual(len(folds), 13)                                  # 250일 / 20일 = 12 + 마지막 10일
        self.assertEqual([len(f.val_dates) for f in folds], [20] * 12 + [10])
        for f in folds:
            self.assertEqual(len(f.train_dates), 500)
            self.assertLess(f.train_dates[-1], f.val_dates[0])            # 학습은 항상 검증보다 과거
        for a, b in zip(folds, folds[1:]):
            self.assertEqual(b.val_dates[0], dates[dates.get_loc(a.val_dates[0]) + 20])
            self.assertLess(a.val_dates[-1], b.val_dates[0])              # 검증 구간은 겹치지 않는다
        self.assertEqual(folds[-1].val_dates[-1], dates[-1])

    def test_not_enough_dates_gives_no_folds(self):
        self.assertEqual(make_folds(pd.bdate_range("2022-01-03", periods=500), WalkForwardParams()), [])


class RidgeTest(unittest.TestCase):
    def test_recovers_planted_weights_without_noise(self):
        rng = np.random.default_rng(1)
        X = rng.uniform(-1, 1, (500, 8))
        true = np.array([0.5, -0.2, 0.0, 0.3, 0.1, 0.0, 0.8, -0.4])
        w, b = fit_ridge(X, X @ true + 0.7, alpha=1e-9)
        np.testing.assert_allclose(w, true, atol=1e-6)
        self.assertAlmostEqual(b, 0.7, places=6)

    def test_large_alpha_shrinks_weights_but_keeps_intercept(self):
        rng = np.random.default_rng(2)
        X = rng.uniform(-1, 1, (500, 8))
        y = X @ np.ones(8) + 3.0
        w, b = fit_ridge(X, y, alpha=1e12)
        self.assertLess(np.abs(w).max(), 1e-6)
        self.assertAlmostEqual(b, float(y.mean()), places=6)

    def test_weights_dict_uses_component_names(self):
        d = weights_dict(np.arange(8, dtype=float), 0.5)
        self.assertEqual(list(d), ["ma7", "ma14", "ma30", "ma120", "market", "market5", "us", "volume", "intercept"])
        self.assertEqual((d["us"], d["intercept"]), (6.0, 0.5))

    def test_select_alpha_uses_light_shrinkage_when_signal_is_strong(self):
        p = WalkForwardParams()
        train = synthetic_panel(n_dates=560, n_codes=10, signal=np.array([0, 0, 0, 0, 0.5, 0, 1.0, 0]), noise=0.2, seed=3)
        self.assertLessEqual(select_alpha(train, p) / len(train), 0.01)
        short = synthetic_panel(n_dates=50, n_codes=4, signal=None, seed=3)               # 날짜가 모자라면 중간 값으로
        self.assertEqual(select_alpha(short, p) / len(short), p.alpha_multipliers[2])


class WalkForwardTest(unittest.TestCase):
    def test_learns_planted_signal_and_beats_baselines(self):
        signal = np.array([0.0, 0.0, 0.0, 0.0, 0.3, 0.0, 0.8, 0.0])
        panel = synthetic_panel(signal=signal, noise=1.0, seed=4)
        res = run_walk_forward(panel)
        pr = res.predictions
        self.assertEqual(pr["base_date"].nunique(), 200)                  # 700일 중 앞 500일은 학습에만 쓴다
        self.assertEqual(pr["base_date"].min(), sorted(panel["base_date"].unique())[500])
        summary = evaluate(pr, ["pred_ridge", "pred_v0"])
        r = summary["models"]["pred_ridge"]
        self.assertGreater(r["hit_rate"], 0.60)                          # 이 신호 대 잡음비의 이론값은 약 64.5%
        self.assertGreater(r["corr"], 0.35)
        self.assertLess(r["mae"], summary["zero_mae"])
        ok, reasons = should_activate(summary, "pred_ridge", min_samples=1000)
        self.assertTrue(ok, reasons)
        w = res.folds[-1]["weights"]
        self.assertAlmostEqual(w["us"], 0.8, delta=0.1)
        self.assertAlmostEqual(w["market"], 0.3, delta=0.1)
        self.assertLess(abs(w["ma7"]), 0.1)

    def test_pure_noise_does_not_pass(self):
        panel = synthetic_panel(signal=None, noise=1.0, seed=5)
        summary = evaluate(run_walk_forward(panel).predictions, ["pred_ridge"])
        ok, _ = should_activate(summary, "pred_ridge", min_samples=1000)
        self.assertFalse(ok)
        self.assertLess(abs(summary["models"]["pred_ridge"]["hit_rate"] - 0.5), 0.05)

    def test_no_lookahead_future_labels_do_not_change_earlier_predictions(self):
        signal = np.array([0.0, 0.0, 0.0, 0.0, 0.3, 0.0, 0.8, 0.0])
        a = synthetic_panel(signal=signal, seed=6)
        dates = sorted(a["base_date"].unique())
        b = a.copy()
        late = b["base_date"] >= dates[600]
        b.loc[late, "ret_pct"] = np.random.default_rng(7).normal(0, 50, late.sum())        # 가장 최근 100일의 정답을 망가뜨린다
        pa = run_walk_forward(a).predictions.set_index(["base_date", "code"])["pred_ridge"]
        pb = run_walk_forward(b).predictions.set_index(["base_date", "code"])["pred_ridge"]
        # 정답이 바뀐 날짜가 학습에 들어가지 않는 폴드(검증 시작이 dates[600] 이하)의 예측은 같아야 한다
        early = pa.index[[d <= dates[600] for d, _ in pa.index]]
        self.assertGreater(len(early), 0)
        np.testing.assert_allclose(pa.loc[early].to_numpy(), pb.loc[early].to_numpy())
        self.assertFalse(np.allclose(pa.to_numpy(), pb.to_numpy()))       # 그 뒤 폴드는 바뀐 정답을 학습하므로 달라진다

    def test_v0_predictions_match_manual_sum(self):
        panel = synthetic_panel(n_dates=5, n_codes=3, signal=None, seed=8)
        row = panel.iloc[0]
        manual = sum(V0_WEIGHTS[c[:-6]] * row[c] for c in FEATURE_COLUMNS) + V0_WEIGHTS["intercept"]
        self.assertAlmostEqual(v0_predictions(panel)[0], manual, places=12)

    def test_fit_final_uses_latest_train_days(self):
        panel = synthetic_panel(n_dates=560, n_codes=10, signal=np.array([0, 0, 0, 0, 0, 0, 1.0, 0]), noise=0.3, seed=9)
        fin = fit_final(panel)
        dates = sorted(panel["base_date"].unique())
        self.assertEqual((fin["train_start"], fin["train_end"]), (dates[-500].date(), dates[-1].date()))
        self.assertAlmostEqual(fin["weights"]["us"], 1.0, delta=0.15)
        self.assertEqual(fin["n_train"], 500 * 10)


class VariantTest(unittest.TestCase):
    def test_variants_show_which_scores_matter(self):
        signal = np.array([0.0, 0.0, 0.0, 0.0, 0.3, 0.0, 0.8, 0.0])               # us와 market에만 신호가 있다
        res = run_walk_forward(synthetic_panel(signal=signal, noise=1.0, seed=12))
        s = evaluate(res.predictions, ["pred_ridge", "pred_us_only", "pred_us_market", "pred_stock_only", "pred_us_naive", "pred_v0"])
        m = s["models"]
        self.assertGreater(m["pred_us_market"]["hit_rate"], m["pred_us_only"]["hit_rate"])   # market 점수가 도움이 된다
        self.assertAlmostEqual(m["pred_ridge"]["hit_rate"], m["pred_us_market"]["hit_rate"], delta=0.01)
        self.assertLess(abs(m["pred_stock_only"]["hit_rate"] - 0.5), 0.05)                 # 신호 없는 점수만으로는 동전 던지기
        self.assertGreater(m["pred_us_naive"]["hit_rate"], 0.55)
        w = res.folds[-1]["variants"]["us_only"]["weights"]
        self.assertEqual(len(w), 9)                                                        # 안 쓴 점수도 0.0으로 채워진다
        self.assertEqual((w["ma7"], w["market"]), (0.0, 0.0))
        self.assertGreater(w["us"], 0.4)
        self.assertEqual(res.folds[-1]["weights"], res.folds[-1]["variants"]["ridge"]["weights"])

    def test_custom_variants_and_names(self):
        res = run_walk_forward(synthetic_panel(n_dates=560, n_codes=5, seed=13), variants={"ridge": VARIANTS["ridge"]})
        self.assertIn("pred_ridge", res.predictions.columns)
        self.assertNotIn("pred_us_only", res.predictions.columns)

    def test_weights_dict_subset(self):
        from app.model.walkforward import weights_dict
        d = weights_dict(np.array([0.7]), 0.1, ["us_score"])
        self.assertEqual((d["us"], d["ma7"], d["intercept"]), (0.7, 0.0, 0.1))


class PairedTest(unittest.TestCase):
    def test_hand_computed_paired_difference(self):
        d1, d2 = pd.Timestamp("2026-01-05"), pd.Timestamp("2026-01-06")
        df = pd.DataFrame({"base_date": [d1, d1, d2, d2], "ret_pct": [1.0, -1.0, 1.0, -1.0],
                           "a": [1.0, -1.0, 1.0, 1.0], "b": [-1.0, -1.0, -1.0, 1.0]})
        r = paired_diff(df, "a", "b")
        # a 적중: 날짜1 2/2, 날짜2 1/2 -> 0.75 / b 적중: 날짜1 1/2, 날짜2 0/2... (b: -1 vs +1 X, -1 vs -1 O / -1 vs +1 X, +1 vs -1 X)
        self.assertAlmostEqual(r["hit_diff"], ((1.0 - 0.5) + (0.5 - 0.0)) / 2)
        self.assertAlmostEqual(r["hit_diff_se"], 0.0)                                     # 두 날짜의 차이가 같으면 표준오차 0
        self.assertIsNone(r["hit_diff_t"])
        self.assertLess(r["mae_diff"], 0)

    def test_identical_models_have_zero_difference(self):
        df = synthetic_panel(n_dates=30, n_codes=5, seed=14).assign(a=lambda x: x["us_score"], b=lambda x: x["us_score"])
        r = paired_diff(df, "a", "b")
        self.assertEqual((r["hit_diff"], r["mae_diff"]), (0.0, 0.0))


class EvaluateTest(unittest.TestCase):
    def frame(self):
        d1, d2 = pd.Timestamp("2026-01-05"), pd.Timestamp("2026-01-06")
        return pd.DataFrame({
            "base_date": [d1, d1, d2, d2],
            "ret_pct": [1.0, -2.0, 0.0, 3.0],
            "prev_ret_pct": [1.0, 1.0, -1.0, 2.0],
            "m": [0.5, 0.5, 0.0, -0.1],
        })

    def test_hit_rule(self):
        self.assertEqual(hit_flags([1, -1, 0, 0, 2], [3, -3, 0, 1, 0]).tolist(), [True, True, True, False, False])

    def test_hand_computed_metrics(self):
        s = evaluate(self.frame(), ["m"])
        self.assertEqual((s["n"], s["n_dates"]), (4, 2))
        self.assertEqual(s["baselines"], {"always_up": 0.5, "same_as_yesterday": 0.5})   # 항상 상승: 1,3이 적중 / 어제와 동일: 1.0, 3.0 적중
        m = s["models"]["m"]
        self.assertAlmostEqual(m["hit_rate"], 0.5)          # 적중: (+,+) O, (+,-) X, (0,0) O, (-,+) X
        self.assertAlmostEqual(m["mae"], (0.5 + 2.5 + 0.0 + 3.1) / 4)
        self.assertAlmostEqual(s["zero_mae"], (1 + 2 + 0 + 3) / 4)
        self.assertAlmostEqual(m["edge_vs_best_baseline"], 0.0)

    def test_activation_rules_each_fail_separately(self):
        base = {"n": 6000, "n_dates": 300, "baselines": {"always_up": 0.50, "same_as_yesterday": 0.49}, "best_baseline": "always_up",
                "zero_mae": 2.0, "models": {"x": {"hit_rate": 0.53, "mae": 1.9, "edge_vs_best_baseline": 0.03, "date_se": 0.01, "corr": 0.1, "daily_rank_corr": 0.02}}}
        self.assertTrue(should_activate(base, "x")[0])
        self.assertFalse(should_activate({**base, "n": 4999}, "x")[0])
        weak = {**base, "models": {"x": {**base["models"]["x"], "hit_rate": 0.515, "edge_vs_best_baseline": 0.015}}}
        self.assertFalse(should_activate(weak, "x")[0])
        worse = {**base, "models": {"x": {**base["models"]["x"], "mae": 2.1}}}
        ok, reasons = should_activate(worse, "x")
        self.assertFalse(ok)
        self.assertEqual(len(reasons), 3)
        self.assertIn("미달", reasons[2])

    def test_report_text(self):
        text = format_report(evaluate(self.frame(), ["m"]), {"m": "테스트모델"})
        self.assertIn("테스트모델", text)
        self.assertIn("always_up", text)


class DatasetCases:
    def make_backend(self):
        raise NotImplementedError

    START = date(2024, 1, 2)
    END = date(2026, 11, 2)

    def frames(self):
        days = kr_days(CAL, CAL.start_date_for_history(self.END, 400), self.END)
        market = index_frame(days, 2500.0, 3)["close"]
        us = index_frame(us_days(days[0] - timedelta(days=5), self.END), 5000.0, 4)["close"]
        return days, market, us

    def test_panel_labels_and_scores_match_production_path(self):
        days, market, us = self.frames()
        prices = price_frame(days)
        panel = build_stock_panel("005930", prices, market, us, CAL.next_trading_day, SETTINGS.scoring)
        self.assertEqual(list(panel.columns), PANEL_COLUMNS)
        self.assertFalse(panel[FEATURE_COLUMNS + ["ret_pct"]].isna().any().any())
        self.assertLess(panel["base_date"].max(), pd.Timestamp(days[-1]))             # 마지막 일봉은 정답이 없어 빠진다
        self.assertEqual(panel["base_date"].min(), pd.Timestamp(days[119]))           # 이평선 120일 준비 뒤부터
        close = prices["close"]
        r = panel.iloc[10]
        t = r["target_date"]
        self.assertEqual(t.date(), CAL.next_trading_day(r["base_date"].date()))
        self.assertAlmostEqual(r["ret_pct"], (close[t] / close[r["base_date"]] - 1) * 100, places=9)
        self.assertAlmostEqual(r["prev_ret_pct"], (close[r["base_date"]] / close.shift()[r["base_date"]] - 1) * 100, places=9)
        # 운영에서 점수를 만드는 build_features와 같은 값
        d = r["base_date"].date()
        row = build_features(prices, market, us, d, t.date(), SETTINGS.scoring)
        for c in FEATURE_COLUMNS:
            self.assertAlmostEqual(r[c], row.scores[c], places=12, msg=c)

    def test_future_data_does_not_change_past_rows(self):
        days, market, us = self.frames()
        prices = price_frame(days)
        full = build_stock_panel("005930", prices, market, us, CAL.next_trading_day, SETTINGS.scoring).set_index("base_date")
        cut = days[-30]
        short = build_stock_panel("005930", prices[prices.index <= pd.Timestamp(cut)], market, us, CAL.next_trading_day, SETTINGS.scoring).set_index("base_date")
        common = short.index[:-2]                                                       # 마지막 행들은 정답 날짜가 잘려 다를 수 있다
        pd.testing.assert_frame_equal(full.loc[common, FEATURE_COLUMNS], short.loc[common, FEATURE_COLUMNS])

    def test_empty_and_memoized_next_day(self):
        days, market, us = self.frames()
        self.assertEqual(len(build_stock_panel("000001", price_frame(days).iloc[0:0], market, us, CAL.next_trading_day, SETTINGS.scoring)), 0)
        calls = []
        nd = memoized(lambda d: calls.append(d) or CAL.next_trading_day(d))
        nd(days[0]), nd(days[0])
        self.assertEqual(len(calls), 1)
        self.assertIsNone(memoized(lambda d: (_ for _ in ()).throw(ValueError("범위 밖")))(days[0]))

    def test_build_panel_sorted_and_load_from_repo(self):
        days, market, us = self.frames()
        be = self.make_backend()
        self.addCleanup(be.close)
        with be.scope() as s:
            be.db.upsert_stocks(s, [{"code": "005930", "name": "삼성전자", "market": "KOSPI", "is_active": True},
                                    {"code": "196170", "name": "알테오젠", "market": "KOSDAQ", "is_active": True},
                                    {"code": "000660", "name": "SK하이닉스", "market": "KOSPI", "is_active": True}])
            for code, seed in (("005930", 1), ("196170", 2)):
                be.db.set_stock_flags(s, code, is_tracked=True)
                be.db.upsert_prices(s, code, price_frame(days, seed=seed))
            be.db.upsert_index(s, "KOSPI", index_frame(days, 2500.0, 3))
            be.db.upsert_index(s, "KOSDAQ", index_frame(days, 800.0, 5))
            be.db.upsert_index(s, "US500", index_frame(us_days(days[0] - timedelta(days=5), self.END), 5000.0, 4))
        with be.scope() as s:
            panel = load_panel(s, CAL, SETTINGS, db=be.db)
        self.assertEqual(set(panel["code"]), {"005930", "196170"})                      # 편입 안 된 종목은 빠진다
        self.assertTrue(panel[["base_date", "code"]].equals(panel.sort_values(["base_date", "code"])[["base_date", "code"]]))
        self.assertFalse(panel.duplicated(["code", "base_date"]).any())
        with be.scope() as s:
            only = load_panel(s, CAL, SETTINGS, db=be.db, codes={"196170"})
        self.assertEqual(set(only["code"]), {"196170"})


class DatasetFakeTest(DatasetCases, unittest.TestCase):
    def make_backend(self):
        return FakeBackend()


@unittest.skipUnless(HAVE_SQLALCHEMY, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class DatasetSqliteTest(DatasetCases, unittest.TestCase):
    def make_backend(self):
        return SqliteBackend()


if __name__ == "__main__":
    unittest.main()
