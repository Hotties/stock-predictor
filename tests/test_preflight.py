"""갱신 전 사전 점검 테스트: 비밀번호 환경변수 없음, DB 연결 실패를 분명한 메시지로 알린다."""
import unittest
from dataclasses import replace
from types import SimpleNamespace

from app.jobs.preflight import check_database, check_settings
from app.settings import DatabaseSettings, Settings


class PreflightTest(unittest.TestCase):
    def test_missing_password_is_reported_with_how_to_fix(self):
        problems = check_settings(Settings())
        self.assertEqual(len(problems), 1)
        self.assertIn("STOCK_DB_PASSWORD", problems[0])
        self.assertIn("setx", problems[0])

    def test_password_present_has_no_problem(self):
        s = replace(Settings(), database=DatabaseSettings(password="x"))
        self.assertEqual(check_settings(s), [])

    def test_database_failure_is_reported_without_password(self):
        class BrokenScope:
            def __enter__(self):
                raise ConnectionError("refused")

            def __exit__(self, *a):
                return False

        s = replace(Settings(), database=DatabaseSettings(password="secret-pw"))
        ctx = SimpleNamespace(scope=lambda: BrokenScope(), settings=s)
        problems = check_database(ctx)
        self.assertEqual(len(problems), 1)
        self.assertIn("연결하지 못했습니다", problems[0])
        self.assertIn("ConnectionError", problems[0])
        self.assertNotIn("secret-pw", problems[0])               # 비밀번호는 메시지에 넣지 않는다


if __name__ == "__main__":
    unittest.main()
