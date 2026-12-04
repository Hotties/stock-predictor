"""웹 API 테스트(FastAPI TestClient). fastapi와 httpx가 설치되어 있을 때만 돈다."""
import unittest

try:
    from fastapi.testclient import TestClient
    HAVE_FASTAPI = True
except Exception:  # noqa: BLE001
    HAVE_FASTAPI = False

from app.jobs.context import JobContext
from app.settings import Settings
from tests.backends import FakeBackend
from tests.test_calendar import make
from datetime import datetime


@unittest.skipUnless(HAVE_FASTAPI, "fastapi/httpx가 설치되어 있지 않아 건너뜀 (pip install -r requirements.txt)")
class ApiTest(unittest.TestCase):
    def setUp(self):
        be = FakeBackend()
        self.addCleanup(be.close)
        with be.scope() as s:
            be.db.upsert_stocks(s, [
                {"code": "005930", "name": "삼성전자", "market": "KOSPI", "is_active": True},
                {"code": "005935", "name": "삼성전자우", "market": "KOSPI", "is_active": False},
                {"code": "196170", "name": "알테오젠", "market": "KOSDAQ", "is_active": True},
            ])
            be.db.set_stock_flags(s, "005930", is_tracked=True)
        ctx = JobContext(settings=Settings(), calendar=make(), scope=be.scope, db=be.db, now_fn=lambda: datetime(2026, 11, 4, 20, 30))
        from app.api.main import create_app
        self.client = TestClient(create_app(ctx))

    def test_health(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"status": "ok", "now": "2026-11-04T20:30:00", "stocks": 3, "refresh": None})

    def test_search_by_name_and_code(self):
        r = self.client.get("/api/search", params={"q": "삼성"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["query"], "삼성")
        self.assertEqual([(i["code"], i["state"]) for i in body["items"]], [("005930", "ready"), ("005935", "unsupported")])
        self.assertEqual(set(body["items"][0]), {"code", "name", "market", "state"})
        r = self.client.get("/api/search", params={"q": "196170"})
        self.assertEqual([(i["name"], i["state"]) for i in r.json()["items"]], [("알테오젠", "available")])

    def test_empty_query_and_limit_validation(self):
        self.assertEqual(self.client.get("/api/search").json()["items"], [])
        self.assertEqual(self.client.get("/api/search", params={"q": "삼성", "limit": 1}).json()["items"][0]["code"], "005930")
        self.assertEqual(self.client.get("/api/search", params={"q": "삼성", "limit": 0}).status_code, 422)
        self.assertEqual(self.client.get("/api/search", params={"q": "x" * 51}).status_code, 422)

    def test_web_page_is_served_and_api_is_not_shadowed(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("주가 예측", r.text)
        self.assertIn("text/css", self.client.get("/style.css").headers["content-type"])
        self.assertIn("javascript", self.client.get("/app.js").headers["content-type"])
        self.assertEqual(self.client.get("/api/health").status_code, 200)         # 정적 파일이 /api를 가리지 않는다
        self.assertEqual(self.client.get("/api/없는경로").status_code, 404)

    def test_stock_detail(self):
        r = self.client.get("/api/stocks/005930")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(set(body), {"stock", "status", "candles", "prediction", "history"})
        self.assertEqual(body["stock"], {"code": "005930", "name": "삼성전자", "market": "KOSPI", "state": "ready"})
        self.assertEqual(body["status"]["now"], "2026-11-04T20:30:00")
        self.assertEqual(body["prediction"]["kind"], "none")        # 일봉과 예측이 아직 없는 테스트 데이터
        self.assertEqual(self.client.get("/api/stocks/196170").json()["stock"]["state"], "available")

    def test_stock_detail_errors(self):
        self.assertEqual(self.client.get("/api/stocks/999999").status_code, 404)
        self.assertEqual(self.client.get("/api/stocks/005930", params={"days": 5}).status_code, 422)
        self.assertEqual(self.client.get("/api/stocks/005930", params={"days": 871}).status_code, 422)


@unittest.skipUnless(HAVE_FASTAPI, "fastapi/httpx가 설치되어 있지 않아 건너뜀 (pip install -r requirements.txt)")
class ApiJobsTest(unittest.TestCase):
    """종목 편입 요청과 작업 상태 확인. 작업은 즉시 실행하는 실행기로 돌리고, 네트워크는 가짜 FinanceDataReader를 쓴다."""

    def setUp(self):
        from app.jobs.manager import JobManager
        from tests.test_job_manager import InlineExecutor, refresh_without_backup
        from tests.test_jobs import make_fdr, noop
        be = FakeBackend()
        self.addCleanup(be.close)
        with be.scope() as s:
            be.db.upsert_stocks(s, [
                {"code": "196170", "name": "알테오젠", "market": "KOSDAQ", "is_active": True},
                {"code": "069500", "name": "KODEX 200", "market": "KOSPI", "is_active": False},
            ])
        ctx = JobContext(settings=Settings(), calendar=make(), scope=be.scope, db=be.db, fdr=make_fdr(), sleep=noop,
                         now_fn=lambda: datetime(2026, 11, 6, 10, 0))
        manager = JobManager(ctx, executor=InlineExecutor(), refresh_fn=refresh_without_backup)
        from app.api.main import create_app
        self.client = TestClient(create_app(ctx, manager=manager))

    def test_load_then_poll_job(self):
        self.assertEqual(self.client.get("/api/stocks/196170").json()["stock"]["state"], "available")
        r = self.client.post("/api/stocks/196170/load")
        self.assertEqual(r.status_code, 202)
        job = r.json()
        self.assertEqual((job["kind"], job["code"]), ("load", "196170"))
        got = self.client.get(f"/api/jobs/{job['id']}").json()
        self.assertEqual((got["status"], got["finished"]), ("done", True))
        self.assertEqual(self.client.get("/api/stocks/196170").json()["stock"]["state"], "ready")
        self.assertGreater(len(self.client.get("/api/stocks/196170").json()["candles"]), 100)
        self.assertEqual(self.client.get("/api/search", params={"q": "알테오젠"}).json()["items"][0]["state"], "ready")

    def test_unsupported_unknown_and_missing_job(self):
        r = self.client.post("/api/stocks/069500/load")
        self.assertEqual((r.status_code, r.json()["status"]), (202, "unsupported"))
        self.assertEqual(self.client.post("/api/stocks/999999/load").status_code, 404)
        self.assertEqual(self.client.get("/api/jobs/없는작업").status_code, 404)

    def test_health_shows_refresh_state(self):
        self.assertIsNone(self.client.get("/api/health").json()["refresh"])
        self.client.app.state.jobs.start_refresh()
        self.assertEqual(self.client.get("/api/health").json()["refresh"]["status"], "done")


if __name__ == "__main__":
    unittest.main()
