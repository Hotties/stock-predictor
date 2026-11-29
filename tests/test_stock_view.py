"""종목 상세 조회(get_stock_view) 테스트. 가짜 저장소 + 가능하면 SQLite.

기준일 11/2(월), 대상일 11/3(화). 화요일 10:00에는 구간이 열려 있고, 17:00에는 대기 구간이다.
"""
import json
import unittest
from datetime import timedelta

import pandas as pd

from app.model.weights import V0_VERSION
from app.services.prediction import create_prediction, fill_actuals
from app.services.stock_view import get_stock_view
from app.settings import Settings
from tests.backends import HAVE_SQLALCHEMY, FakeBackend, SqliteBackend, kr_days
from tests.test_calendar import make
from tests.test_prediction import AFTER_CLOSE, BASE, CODE, OPEN_NOW, TARGET, index_frame, price_frame, us_days

CAL = make()
SETTINGS = Settings()


class StockViewCases:
    def make_backend(self):
        raise NotImplementedError

    def setUp(self):
        self.be = self.make_backend()
        self.addCleanup(self.be.close)
        self.db = self.be.db

    def seed(self, *, tracked=True, active=True, with_prices=True):
        start = CAL.start_date_for_history(BASE, 870)
        with self.be.scope() as s:
            self.db.upsert_stocks(s, [
                {"code": CODE, "name": "삼성전자", "market": "KOSPI", "is_active": active},
                {"code": "000660", "name": "SK하이닉스", "market": "KOSPI", "is_active": True},
            ])
            if tracked:
                self.db.set_stock_flags(s, CODE, is_tracked=True)
            if with_prices:
                self.db.upsert_prices(s, CODE, price_frame(kr_days(CAL, start, BASE)))
                self.db.upsert_index(s, "KOSPI", index_frame(kr_days(CAL, start, BASE), 2500.0, 3))
                self.db.upsert_index(s, "US500", index_frame(us_days(start - timedelta(days=5), BASE), 5000.0, 4))

    def view(self, now=OPEN_NOW, code=CODE, **kw):
        with self.be.scope() as s:
            return get_stock_view(s, code, CAL, now, SETTINGS, db=self.db, **kw)

    def predict_now(self, now=OPEN_NOW):
        with self.be.scope() as s:
            return create_prediction(s, CODE, CAL, now, SETTINGS, db=self.db)

    def test_unknown_stock(self):
        self.seed()
        self.assertIsNone(self.view(code="999999"))

    def test_not_tracked_stock_is_available(self):
        self.seed(tracked=False, with_prices=False)
        v = self.view()
        self.assertEqual(v["stock"], {"code": CODE, "name": "삼성전자", "market": "KOSPI", "state": "available"})
        self.assertEqual((v["candles"], v["prediction"]["kind"], v["history"]["settled"]), ([], "none", 0))
        self.assertIsNone(v["status"]["last_price_date"])

    def test_unsupported_stock_has_no_prediction(self):
        self.seed(active=False)
        v = self.view()
        self.assertEqual(v["stock"]["state"], "unsupported")
        self.assertEqual(v["prediction"]["kind"], "none")
        self.assertGreater(len(v["candles"]), 0)               # 일봉이 있으면 차트는 보여 줄 수 있다

    def test_no_prediction_yet_shows_none(self):
        self.seed()
        self.predict_now(AFTER_CLOSE)                           # 대기 구간이라 예측이 만들어지지 않는다
        v = self.view()                                         # 구간은 열렸는데 이번 예측은 아직 없음
        self.assertEqual(v["stock"]["state"], "ready")
        self.assertEqual(v["prediction"]["kind"], "none")       # 아직 예측을 한 번도 안 만들었으니 보여 줄 게 없다
        self.assertTrue(v["status"]["is_open"])

    def test_current_prediction_with_components(self):
        self.seed()
        self.assertEqual(self.predict_now().status, "created")
        v = self.view()
        json.dumps(v, allow_nan=False)                          # JSON으로 바꿀 수 있어야 한다(NaN, numpy 값 없음)
        st = v["status"]
        self.assertEqual((st["base_date"], st["last_price_date"], st["is_open"]), (BASE.isoformat(), BASE.isoformat(), True))
        self.assertEqual(st["window"]["target_date"], TARGET.isoformat())
        p = v["prediction"]
        self.assertEqual((p["kind"], p["readonly"], p["version"]), ("current", False, V0_VERSION))
        self.assertEqual((p["base_date"], p["target_date"]), (BASE.isoformat(), TARGET.isoformat()))
        self.assertLess(p["price_low"], p["base_close"] * (1 + p["pred_return_pct"] / 100))
        self.assertGreater(p["price_high"], p["price_low"])
        names = [c["name"] for c in p["components"]]
        self.assertEqual(names, ["ma7", "ma14", "ma30", "ma120", "market", "market5", "us", "volume", "intercept"])
        self.assertAlmostEqual(sum(c["contribution"] for c in p["components"]), p["pred_return_pct"], places=3)
        self.assertEqual(p["components"][-1]["score"], None)
        self.assertGreater(p["sigma60"], 0)
        self.assertEqual(v["history"], {"items": [], "settled": 0, "hits": 0, "hit_rate": None})

    def test_previous_prediction_is_readonly_in_waiting_period(self):
        self.seed()
        self.predict_now()
        v = self.view(AFTER_CLOSE)
        self.assertEqual((v["prediction"]["kind"], v["prediction"]["readonly"]), ("previous", True))
        self.assertFalse(v["status"]["is_open"])
        self.assertIsNone(v["status"]["window"])
        self.assertIsNotNone(v["status"]["next_open_at"])

    def test_candles_are_ordered_and_limited(self):
        self.seed()
        v = self.view(days=30)
        times = [c["time"] for c in v["candles"]]
        self.assertEqual((len(times), times[-1]), (30, BASE.isoformat()))
        self.assertEqual(times, sorted(times))
        c = v["candles"][-1]
        self.assertEqual(set(c), {"time", "open", "high", "low", "close", "volume"})
        self.assertTrue(c["low"] <= c["open"] <= c["high"] and c["low"] <= c["close"] <= c["high"])

    def test_missing_open_high_low_fall_back_to_close(self):
        self.seed()
        with self.be.scope() as s:
            row = pd.DataFrame({"open": [float("nan")], "high": [float("nan")], "low": [float("nan")], "close": [1234.0],
                                "volume": [10.0], "change_pct": [0.0]}, index=pd.DatetimeIndex([pd.Timestamp(TARGET)]))
            self.db.upsert_prices(s, CODE, row)
        c = self.view()["candles"][-1]
        self.assertEqual((c["time"], c["open"], c["high"], c["low"], c["close"]), (TARGET.isoformat(), 1234.0, 1234.0, 1234.0, 1234.0))
        json.dumps(c, allow_nan=False)

    def test_components_are_none_when_features_are_missing(self):
        self.seed()
        self.predict_now()
        with self.be.scope() as s:
            self.db.delete_features(s, CODE)                    # 수정주가 재적재로 점수가 지워진 경우
        p = self.view()["prediction"]
        self.assertEqual(p["kind"], "current")
        self.assertIsNone(p["components"])
        self.assertIsNone(p["sigma60"])

    def test_history_after_actuals_are_filled(self):
        self.seed()
        self.predict_now()
        with self.be.scope() as s:
            base_close = self.db.get_close_on(s, CODE, BASE)
            row = pd.DataFrame({"open": [base_close * 1.01], "high": [base_close * 1.01], "low": [base_close * 1.01],
                                "close": [round(base_close * 1.01, 2)], "volume": [5000.0], "change_pct": [1.0]},
                               index=pd.DatetimeIndex([pd.Timestamp(TARGET)]))
            self.db.upsert_prices(s, CODE, row)
        with self.be.scope() as s:
            self.assertEqual(fill_actuals(s, CAL, AFTER_CLOSE, db=self.db).settled, 1)
        v = self.view(AFTER_CLOSE)
        h = v["history"]
        self.assertEqual((h["settled"], len(h["items"])), (1, 1))
        self.assertEqual(h["items"][0]["target_date"], TARGET.isoformat())
        self.assertIn(h["hits"], (0, 1))
        self.assertEqual(h["hit_rate"], float(h["hits"]))
        self.assertAlmostEqual(h["items"][0]["actual_return_pct"], 1.0, places=2)
        self.assertEqual(v["prediction"]["actual_close"], round(base_close * 1.01, 2))


class StockViewFakeTest(StockViewCases, unittest.TestCase):
    def make_backend(self):
        return FakeBackend()


@unittest.skipUnless(HAVE_SQLALCHEMY, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class StockViewSqliteTest(StockViewCases, unittest.TestCase):
    def make_backend(self):
        return SqliteBackend()


if __name__ == "__main__":
    unittest.main()
