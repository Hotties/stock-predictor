"""DB 층 테스트(SQLite 메모리). SQLAlchemy가 없으면 건너뛴다.

실행: pip install SQLAlchemy pandas 후  python -m unittest discover -s tests -t . -v
"""
import unittest
from datetime import date, datetime, timedelta

try:
    import pandas as pd
    import sqlalchemy  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False

if HAVE:
    from app.db import repo
    from app.db.connection import create_all, make_engine, make_session_factory, session_scope


def price_frame(start, n, base=100.0):
    idx = pd.bdate_range(start, periods=n)
    close = [base + i for i in range(n)]
    return pd.DataFrame(
        {"open": close, "high": close, "low": close, "close": close, "volume": [1000 + i for i in range(n)],
         "change_pct": [None] + [1.0] * (n - 1)}, index=idx)


@unittest.skipUnless(HAVE, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class RepoTest(unittest.TestCase):
    def setUp(self):
        self.engine = make_engine("sqlite://")
        create_all(self.engine)
        self.factory = make_session_factory(self.engine)
        self.addCleanup(self.engine.dispose)  # 테스트가 끝나면 SQLite 연결을 닫는다(ResourceWarning 방지)

    def test_upsert_stocks_keeps_flags(self):
        with session_scope(self.factory) as s:
            repo.upsert_stocks(s, [{"code": "005930", "name": "삼성전자", "market": "KOSPI"}])
            repo.set_stock_flags(s, "005930", is_tracked=True, is_seed=True)
            repo.set_last_loaded_date(s, "005930", date(2026, 10, 27))
        with session_scope(self.factory) as s:  # 이름이 바뀐 목록으로 다시 upsert
            repo.upsert_stocks(s, [{"code": "005930", "name": "삼성전자(변경)", "market": "KOSPI", "is_active": False}])
        with session_scope(self.factory) as s:
            st = repo.get_stock(s, "005930")
            self.assertEqual(st.name, "삼성전자(변경)")
            self.assertFalse(st.is_active)
            self.assertTrue(st.is_tracked)            # 편입 상태는 유지
            self.assertTrue(st.is_seed)
            self.assertEqual(st.last_loaded_date, date(2026, 10, 27))

    def test_list_stocks_filters(self):
        with session_scope(self.factory) as s:
            repo.upsert_stocks(s, [
                {"code": "000010", "name": "A", "market": "KOSPI"},
                {"code": "000020", "name": "B", "market": "KOSDAQ"},
                {"code": "000030", "name": "C", "market": "KOSPI", "is_active": False},
            ])
            repo.set_stock_flags(s, "000010", is_tracked=True)
        with session_scope(self.factory) as s:
            self.assertEqual([x.code for x in repo.list_stocks(s, is_active=True)], ["000010", "000020"])
            self.assertEqual([x.code for x in repo.list_stocks(s, is_tracked=True, is_active=True)], ["000010"])
            self.assertEqual([x.code for x in repo.list_stocks(s, market="KOSDAQ")], ["000020"])
            with self.assertRaises(ValueError):
                repo.set_stock_flags(s, "000010", name="x")

    def test_prices_roundtrip_and_upsert_overwrite(self):
        with session_scope(self.factory) as s:
            repo.upsert_stocks(s, [{"code": "000010", "name": "A", "market": "KOSPI"}])
            n = repo.upsert_prices(s, "000010", price_frame("2026-10-01", 5))
            self.assertEqual(n, 5)
        with session_scope(self.factory) as s:
            df = repo.get_prices(s, "000010")
            self.assertEqual(len(df), 5)
            self.assertEqual(df["close"].iloc[0], 100.0)
            self.assertEqual(repo.get_last_price_date(s, "000010"), date(2026, 10, 7))
            self.assertEqual(repo.count_prices(s, "000010"), 5)
            self.assertEqual(repo.get_close_on(s, "000010", date(2026, 10, 2)), 101.0)
        changed = price_frame("2026-10-05", 3, base=500.0)  # 겹치는 날짜는 덮어쓴다
        with session_scope(self.factory) as s:
            repo.upsert_prices(s, "000010", changed)
        with session_scope(self.factory) as s:
            self.assertEqual(repo.count_prices(s, "000010"), 5)   # 10/5~10/7은 덮어쓰고 행 수는 그대로
            self.assertEqual(repo.get_close_on(s, "000010", date(2026, 10, 5)), 500.0)
            self.assertEqual(repo.get_close_on(s, "000010", date(2026, 10, 2)), 101.0)  # 겹치지 않는 날은 그대로
            part = repo.get_prices(s, "000010", start=date(2026, 10, 6), end=date(2026, 10, 7))
            self.assertEqual(len(part), 2)

    def test_nan_becomes_null_and_missing_close_is_skipped(self):
        df = price_frame("2026-10-01", 3)
        df.loc[df.index[1], "close"] = float("nan")
        df.loc[df.index[2], "volume"] = float("nan")
        with session_scope(self.factory) as s:
            repo.upsert_stocks(s, [{"code": "000010", "name": "A", "market": "KOSPI"}])
            self.assertEqual(repo.upsert_prices(s, "000010", df), 2)  # 종가가 없는 행은 제외
        with session_scope(self.factory) as s:
            out = repo.get_prices(s, "000010")
            self.assertEqual(len(out), 2)
            self.assertTrue(pd.isna(out["volume"].iloc[1]))

    def test_delete_prices(self):
        with session_scope(self.factory) as s:
            repo.upsert_stocks(s, [{"code": "000010", "name": "A", "market": "KOSPI"}])
            repo.upsert_prices(s, "000010", price_frame("2026-10-01", 4))
            self.assertEqual(repo.delete_prices(s, "000010"), 4)
        with session_scope(self.factory) as s:
            self.assertEqual(repo.count_prices(s, "000010"), 0)
            self.assertIsNone(repo.get_last_price_date(s, "000010"))
            self.assertTrue(repo.get_prices(s, "000010").empty)

    def test_large_batch_is_chunked(self):
        df = price_frame("2020-01-01", 2500)
        with session_scope(self.factory) as s:
            repo.upsert_stocks(s, [{"code": "000010", "name": "A", "market": "KOSPI"}])
            self.assertEqual(repo.upsert_prices(s, "000010", df), 2500)
        with session_scope(self.factory) as s:
            self.assertEqual(repo.count_prices(s, "000010"), 2500)

    def test_index_roundtrip(self):
        idx = pd.bdate_range("2026-10-01", periods=4)
        df = pd.DataFrame({"close": [2500.0, 2510.5, 2490.0, 2520.25], "change_pct": [None, 0.42, -0.82, 1.21]}, index=idx)
        with session_scope(self.factory) as s:
            repo.upsert_index(s, "KOSPI", df)
            repo.upsert_index(s, "US500", df)
        with session_scope(self.factory) as s:
            out = repo.get_index(s, "KOSPI", start=date(2026, 10, 2))
            self.assertEqual(len(out), 3)
            self.assertEqual(repo.get_last_index_date(s, "US500"), date(2026, 10, 6))
            self.assertIsNone(repo.get_last_index_date(s, "IXIC"))

    def test_runs_lifecycle_and_stale_detection(self):
        now = datetime(2026, 11, 4, 7, 5)
        stale = timedelta(hours=6)
        with session_scope(self.factory) as s:
            self.assertFalse(repo.is_running(s, "refresh", now, stale))
            run_id = repo.start_run(s, "refresh", now)
            self.assertTrue(repo.is_running(s, "refresh", now + timedelta(minutes=5), stale))
            self.assertFalse(repo.is_running(s, "retrain", now, stale))   # 다른 작업은 영향 없음
            repo.finish_run(s, run_id, "success", processed_rows=123, now=now + timedelta(minutes=2))
            self.assertFalse(repo.is_running(s, "refresh", now + timedelta(minutes=5), stale))
        with session_scope(self.factory) as s:
            repo.start_run(s, "refresh", now)                              # 끝나지 않은 기록
            self.assertTrue(repo.is_running(s, "refresh", now + timedelta(hours=1), stale))
            self.assertFalse(repo.is_running(s, "refresh", now + timedelta(hours=7), stale))  # 오래돼서 무시
            self.assertEqual(repo.close_stale_runs(s, "refresh", now + timedelta(hours=7), stale), 1)
            with self.assertRaises(ValueError):
                repo.finish_run(s, 1, "running")

    def test_start_run_is_exclusive_per_job(self):
        """같은 job이 실행 중이면 두 번째 시작은 None, 끝나면 다시 시작할 수 있다(DB UNIQUE가 판정)."""
        now = datetime(2026, 11, 4, 7, 5)
        with session_scope(self.factory) as s:
            first = repo.start_run(s, "refresh", now)
        self.assertIsNotNone(first)
        with session_scope(self.factory) as s:
            self.assertIsNone(repo.start_run(s, "refresh", now))          # 이미 실행 중
        with session_scope(self.factory) as s:
            self.assertIsNotNone(repo.start_run(s, "retrain", now))       # 다른 작업은 영향 없음
        with session_scope(self.factory) as s:
            repo.finish_run(s, first, "success", now=now)
        with session_scope(self.factory) as s:
            self.assertIsNotNone(repo.start_run(s, "refresh", now))       # 끝났으니 다시 가능

    def test_heartbeat_extends_life_and_silence_ends_it(self):
        t0 = datetime(2026, 11, 4, 7, 5)
        stale = timedelta(minutes=15)
        with session_scope(self.factory) as s:
            run_id = repo.start_run(s, "refresh", t0)
        with session_scope(self.factory) as s:
            self.assertTrue(repo.touch_run(s, run_id, t0 + timedelta(minutes=10)))
        with session_scope(self.factory) as s:
            self.assertTrue(repo.is_running(s, "refresh", t0 + timedelta(minutes=20), stale))      # 마지막 신호가 10분 전
            self.assertEqual(repo.close_stale_runs(s, "refresh", t0 + timedelta(minutes=20), stale), 0)
            self.assertFalse(repo.is_running(s, "refresh", t0 + timedelta(minutes=40), stale))     # 마지막 신호가 30분 전
            self.assertEqual(repo.close_stale_runs(s, "refresh", t0 + timedelta(minutes=40), stale), 1)
        with session_scope(self.factory) as s:
            self.assertFalse(repo.touch_run(s, run_id, t0 + timedelta(minutes=41)))                # 닫힌 기록
        with session_scope(self.factory) as s:
            self.assertFalse(repo.touch_run(s, 99999, t0))                                          # 없는 기록

    def test_old_run_without_heartbeat_falls_back_to_started_at(self):
        """하트비트가 없는 옛 기록(heartbeat_at이 NULL)은 시작 시각으로 판단한다."""
        from app.db.models import PipelineRun
        t0 = datetime(2026, 11, 4, 7, 5)
        with session_scope(self.factory) as s:
            s.add(PipelineRun(job="refresh", started_at=t0, status="running", active_job="refresh", heartbeat_at=None))
        with session_scope(self.factory) as s:
            self.assertTrue(repo.is_running(s, "refresh", t0 + timedelta(minutes=10), timedelta(minutes=15)))
            self.assertFalse(repo.is_running(s, "refresh", t0 + timedelta(minutes=20), timedelta(minutes=15)))

    def test_stale_run_is_closed_and_frees_the_slot(self):
        now = datetime(2026, 11, 4, 7, 5)
        stale = timedelta(hours=6)
        with session_scope(self.factory) as s:
            repo.start_run(s, "refresh", now)
        later = now + timedelta(hours=7)
        with session_scope(self.factory) as s:
            self.assertEqual(repo.close_stale_runs(s, "refresh", later, stale), 1)
        with session_scope(self.factory) as s:
            self.assertIsNotNone(repo.start_run(s, "refresh", later))


@unittest.skipUnless(HAVE, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class CheckConstraintTest(unittest.TestCase):
    """DB의 CHECK 제약이 규칙을 어기는 값을 막는지(코드의 검사와 별개로 DB가 한 번 더 막는다)."""

    def setUp(self):
        self.engine = make_engine("sqlite://")
        create_all(self.engine)
        self.factory = make_session_factory(self.engine)
        self.addCleanup(self.engine.dispose)

    def rejects(self, obj):
        from sqlalchemy.exc import IntegrityError
        with self.assertRaises(IntegrityError):
            with session_scope(self.factory) as s:
                s.add(obj)

    def accepts(self, obj):
        with session_scope(self.factory) as s:
            s.add(obj)

    def test_price_and_index_rules(self):
        from app.db.models import IndexDaily, PriceDaily
        d = date(2026, 11, 2)
        self.rejects(PriceDaily(code="000010", trade_date=d, close=0))
        self.rejects(PriceDaily(code="000010", trade_date=d, close=100, volume=-1))
        self.accepts(PriceDaily(code="000010", trade_date=d, close=100, volume=None))      # 거래량 모름(NULL)은 통과
        self.rejects(IndexDaily(symbol="KOSPI", trade_date=d, close=-5))

    def test_feature_score_range(self):
        from app.db.models import FeatureDaily
        b, t = date(2026, 11, 2), date(2026, 11, 3)
        self.rejects(FeatureDaily(code="000010", base_date=b, target_date=t, ma7_score=1.5))
        self.rejects(FeatureDaily(code="000010", base_date=b, target_date=b, ma7_score=0.1))   # 대상일이 기준일 이전
        self.accepts(FeatureDaily(code="000010", base_date=b, target_date=t, ma7_score=-1.0, us_score=None))

    def test_prediction_rules(self):
        from app.db.models import Prediction
        b, t = date(2026, 11, 2), date(2026, 11, 3)
        base = dict(code="000010", base_date=b, target_date=t, version="v1", base_close=100, pred_return_pct=0.1)
        self.rejects(Prediction(**{**base, "up_prob": 1.2}))
        self.rejects(Prediction(**{**base, "price_low": 101, "price_high": 99}))
        self.rejects(Prediction(**{**base, "base_close": 0}))
        self.rejects(Prediction(**{**base, "target_date": b}))
        self.accepts(Prediction(**{**base, "up_prob": 0.5, "price_low": 99, "price_high": 101}))

    def test_model_version_rules(self):
        from app.db.models import ModelVersion
        base = dict(version="vx", method="ridge")
        self.rejects(ModelVersion(**base, n_days=0))
        self.rejects(ModelVersion(**base, n_days=500, direction_acc=1.5))
        self.rejects(ModelVersion(**base, n_days=500, train_start=date(2026, 2, 1), train_end=date(2026, 1, 1)))
        self.accepts(ModelVersion(**base, n_days=500, direction_acc=0.56, baseline_acc=0.48))

    def test_only_one_active_model(self):
        """활성 모델이 둘이 되는 것을 DB가 막고, activate_model은 활성을 옮길 수 있다."""
        from sqlalchemy import func, select
        from app.db.models import ModelVersion
        for v in ("va", "vb"):
            self.accepts(ModelVersion(version=v, method="ridge", n_days=500))
        self.rejects(ModelVersion(version="vc", method="ridge", n_days=500, is_active=True))        # 활성인데 active_slot이 비어 있음
        self.rejects(ModelVersion(version="vd", method="ridge", n_days=500, is_active=False, active_slot=1))
        self.accepts(ModelVersion(version="ve", method="ridge", n_days=500, is_active=True, active_slot=1))
        self.rejects(ModelVersion(version="vf", method="ridge", n_days=500, is_active=True, active_slot=1))   # 둘째 활성
        with session_scope(self.factory) as s:
            repo.activate_model(s, "va")                                  # 활성을 옮긴다
        with session_scope(self.factory) as s:
            repo.activate_model(s, "va")                                  # 이미 활성이어도 안전
            self.assertEqual(s.scalar(select(func.count()).select_from(ModelVersion).where(ModelVersion.is_active == True)), 1)  # noqa: E712
            self.assertEqual(repo.get_active_model(s).version, "va")

    def test_run_active_job_must_match_status(self):
        """running이면 active_job=job, 끝났으면 NULL이어야 한다(NULL 비우기를 잊으면 작업이 영영 막히는 실수를 막는다)."""
        from app.db.models import PipelineRun
        now = datetime(2026, 11, 4, 7, 5)
        self.rejects(PipelineRun(job="refresh", started_at=now, status="running", active_job=None))
        self.rejects(PipelineRun(job="refresh", started_at=now, status="running", active_job="seed"))
        self.rejects(PipelineRun(job="refresh", started_at=now, status="success", active_job="refresh"))
        self.accepts(PipelineRun(job="refresh", started_at=now, status="running", active_job="refresh"))
        self.accepts(PipelineRun(job="refresh", started_at=now, status="success", active_job=None))


if __name__ == "__main__":
    unittest.main()
