"""v1 모델 등록 테스트: 미국 점수만 쓰는 가중치, 합격 시 활성화, 불합격이면 등록만."""
import unittest

import numpy as np

from app.model.register import register_v1
from app.model.weights import V0_VERSION, V1_VERSION, model_note
from tests.backends import HAVE_SQLALCHEMY, FakeBackend, SqliteBackend
from tests.test_walkforward import synthetic_panel


def us_signal():
    sig = np.zeros(8)
    sig[6] = 0.8                      # us_score
    return sig


class RegisterCases:
    def make_backend(self):
        raise NotImplementedError

    def setUp(self):
        self.be = self.make_backend()
        self.addCleanup(self.be.close)
        self.db = self.be.db

    def test_passing_model_is_registered_and_activated(self):
        panel = synthetic_panel(n_codes=30, signal=us_signal(), noise=1.0, seed=21)
        with self.be.scope() as s:
            r = register_v1(s, panel, db=self.db)
        self.assertTrue(r.ok and r.activated)
        with self.be.scope() as s:
            active = self.db.get_active_model(s)
            self.assertEqual(active.version, V1_VERSION)
            w = active.weights
            self.assertGreater(w["us"], 0.4)
            self.assertTrue(all(w[k] == 0.0 for k in ("ma7", "ma14", "ma30", "ma120", "market", "market5", "volume")))
            self.assertIsNotNone(self.db.get_model_weights(s, V0_VERSION))                # v0도 남아 있다
            mv = self.db.get_model_version(s, V1_VERSION)
            self.assertGreater(mv.direction_acc, 0.55)
            self.assertIsNotNone(mv.train_end)

    def test_failing_model_is_registered_but_not_activated(self):
        panel = synthetic_panel(n_codes=30, signal=None, noise=1.0, seed=22)                           # 신호 없음
        with self.be.scope() as s:
            r = register_v1(s, panel, db=self.db)
        self.assertFalse(r.ok or r.activated)
        with self.be.scope() as s:
            self.assertEqual(self.db.get_active_model(s).version, V0_VERSION)
            self.assertIsNotNone(self.db.get_model_version(s, V1_VERSION))

    def test_no_activate_flag(self):
        panel = synthetic_panel(n_codes=30, signal=us_signal(), noise=1.0, seed=23)
        with self.be.scope() as s:
            r = register_v1(s, panel, db=self.db, activate=False)
        self.assertTrue(r.ok and not r.activated)
        with self.be.scope() as s:
            self.assertEqual(self.db.get_active_model(s).version, V0_VERSION)

    def test_notes(self):
        self.assertIn("방향 참고용", model_note(V1_VERSION))
        self.assertIsNone(model_note("unknown"))


class RegisterFakeTest(RegisterCases, unittest.TestCase):
    def make_backend(self):
        return FakeBackend()


@unittest.skipUnless(HAVE_SQLALCHEMY, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class RegisterSqliteTest(RegisterCases, unittest.TestCase):
    def make_backend(self):
        return SqliteBackend()


if __name__ == "__main__":
    unittest.main()
