"""서비스 테스트용 공통 도구.

같은 시험을 두 가지 저장소로 돌린다.
  - FakeBackend  : 메모리 가짜 저장소(항상 실행, SQLAlchemy 불필요)
  - SqliteBackend: 실제 DB 층(app.db.repo)을 메모리 SQLite로 사용(SQLAlchemy가 있을 때만)
"""
import contextlib
from types import SimpleNamespace
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import pandas as pd

from app.collectors.prices import PRICE_COLUMNS
from app.db.records import ModelRecord
from app.features.builder import FEATURE_COLUMNS
from tests.test_collectors import FakeFdr

PRICE_DB_COLS = PRICE_COLUMNS + ["change_pct"]
INDEX_DB_COLS = ["close", "change_pct"]


class RangeFakeFdr(FakeFdr):
    """DataReader가 start/end로 행을 걸러 주는 가짜(진짜 FinanceDataReader처럼)."""

    def DataReader(self, symbol, start=None, end=None):
        df = super().DataReader(symbol, start, end)
        if start:
            df = df[df.index >= pd.Timestamp(start)]
        if end:
            df = df[df.index <= pd.Timestamp(end)]
        return df


class FailOnNthFdr(RangeFakeFdr):
    """n번째 DataReader 호출부터 계속 실패한다."""

    def __init__(self, *a, fail_from=2, **kw):
        super().__init__(*a, **kw)
        self.fail_from = fail_from
        self.n = 0

    def DataReader(self, symbol, start=None, end=None):
        self.n += 1
        if self.n >= self.fail_from:
            self.calls.append(("data", symbol, start, end))
            raise RuntimeError("boom")
        return super().DataReader(symbol, start, end)


# ------------------------------------------------------------------ 데이터 만들기
def kr_days(cal, start: date, end: date) -> list[date]:
    out, d = [], start
    while d <= end:
        if cal.is_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def price_df(days, first_close=1000.0, volume=1000.0, last_volume=None) -> pd.DataFrame:
    """FinanceDataReader 모양(Open·High·Low·Close·Volume, Date 인덱스)의 일봉. 종가는 first_close + 순번."""
    closes = [first_close + i for i in range(len(days))]
    vols = [volume] * len(days)
    if last_volume is not None and vols:
        vols[-1] = last_volume
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days], name="Date")
    return pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": vols}, index=idx)


def index_df(days, first_close=2500.0) -> pd.DataFrame:
    closes = [first_close + i for i in range(len(days))]
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days], name="Date")
    return pd.DataFrame({"Close": closes}, index=idx)


# ------------------------------------------------------------------ 가짜 저장소
@dataclass
class FakePrediction:
    id: int
    code: str
    base_date: date
    version: str
    target_date: date
    base_close: float
    pred_return_pct: float
    up_prob: float | None = None
    price_low: float | None = None
    price_high: float | None = None
    actual_close: float | None = None
    actual_return_pct: float | None = None
    hit: bool | None = None


@dataclass
class FakeStock:
    code: str
    name: str
    market: str
    is_active: bool = True
    is_tracked: bool = False
    is_seed: bool = False
    last_loaded_date: date | None = None


def _clean(v):
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v.item() if hasattr(v, "item") else v


class FakeRepo:
    """app.db.repo와 같은 이름·같은 동작을 메모리로 흉내 낸 저장소(M1에서 서비스가 쓰는 함수만)."""

    def __init__(self):
        self.stocks: dict[str, FakeStock] = {}
        self._prices: dict[str, dict[date, dict]] = {}
        self._index: dict[str, dict[date, dict]] = {}
        self.runs: list[dict] = []
        self._features: dict[str, dict[date, dict]] = {}
        self._models: dict[str, dict] = {}
        self._weights: dict[str, dict] = {}
        self.preds: list[FakePrediction] = []

    # stocks
    def upsert_stocks(self, session, rows):
        for r in rows:
            s = self.stocks.get(r["code"])
            if s is None:
                self.stocks[r["code"]] = FakeStock(r["code"], r["name"], r["market"], bool(r.get("is_active", True)))
            else:
                s.name, s.market, s.is_active = r["name"], r["market"], bool(r.get("is_active", True))
        return len(rows)

    def get_stock(self, session, code):
        return self.stocks.get(code)

    def list_stocks(self, session, *, is_active=None, is_tracked=None, is_seed=None, market=None):
        out = []
        for code in sorted(self.stocks):
            s = self.stocks[code]
            if (is_active is None or s.is_active == is_active) and (is_tracked is None or s.is_tracked == is_tracked) \
                    and (is_seed is None or s.is_seed == is_seed) and (market is None or s.market == market):
                out.append(s)
        return out

    def set_stock_flags(self, session, code, **flags):
        bad = set(flags) - {"is_active", "is_tracked", "is_seed"}
        if bad:
            raise ValueError(sorted(bad))
        for k, v in flags.items():
            setattr(self.stocks[code], k, bool(v))

    def set_last_loaded_date(self, session, code, d):
        self.stocks[code].last_loaded_date = d

    # prices
    def upsert_prices(self, session, code, df):
        if df is None or len(df) == 0:
            return 0
        store = self._prices.setdefault(code, {})
        n = 0
        for ts, rec in df.iterrows():
            row = {c: (_clean(rec[c]) if c in df.columns else None) for c in PRICE_DB_COLS}
            if row["close"] is None:
                continue
            store[pd.Timestamp(ts).date()] = row
            n += 1
        return n

    def get_prices(self, session, code, start=None, end=None):
        store = self._prices.get(code, {})
        days = sorted(d for d in store if (start is None or d >= start) and (end is None or d <= end))
        df = pd.DataFrame([store[d] for d in days], columns=PRICE_DB_COLS)
        df.index = pd.DatetimeIndex([pd.Timestamp(d) for d in days], name="trade_date")
        return df.astype("float64")

    def get_last_price_date(self, session, code):
        store = self._prices.get(code)
        return max(store) if store else None

    def get_close_on(self, session, code, d):
        row = self._prices.get(code, {}).get(d)
        return None if row is None else row["close"]

    def count_prices(self, session, code):
        return len(self._prices.get(code, {}))

    def delete_prices(self, session, code):
        return len(self._prices.pop(code, {}))

    # pipeline_runs
    def start_run(self, session, job, now):
        if any(r["job"] == job and r["status"] == "running" for r in self.runs):
            return None                                                # 실제 저장소의 UNIQUE(active_job)와 같은 계약
        self.runs.append({"id": len(self.runs) + 1, "job": job, "started_at": now, "heartbeat_at": now, "finished_at": None,
                          "status": "running", "processed_rows": None, "message": None})
        return self.runs[-1]["id"]

    def finish_run(self, session, run_id, status, processed_rows=None, message=None, now=None):
        if status not in ("success", "failed"):
            raise ValueError(status)
        r = self.runs[run_id - 1]
        r.update(status=status, finished_at=now, processed_rows=processed_rows, message=message)

    def touch_run(self, session, run_id, now):
        r = self.runs[run_id - 1]
        if r["status"] != "running":
            return False
        r["heartbeat_at"] = now
        return True

    @staticmethod
    def _last_alive(r):
        return r.get("heartbeat_at") or r["started_at"]

    def is_running(self, session, job, now, stale_after):
        return any(r["job"] == job and r["status"] == "running" and self._last_alive(r) > now - stale_after for r in self.runs)

    def close_stale_runs(self, session, job, now, stale_after):
        n = 0
        for r in self.runs:
            if r["job"] == job and r["status"] == "running" and self._last_alive(r) <= now - stale_after:
                r.update(status="failed", finished_at=now, message="비정상 종료로 추정(생존 신호가 끊긴 running 기록)")
                n += 1
        return n

    def get_last_success_run(self, session, job):
        times = [r["started_at"] for r in self.runs if r["job"] == job and r["status"] == "success"]
        return max(times) if times else None

    # index
    def upsert_index(self, session, symbol, df):
        if df is None or len(df) == 0:
            return 0
        store = self._index.setdefault(symbol, {})
        n = 0
        for ts, rec in df.iterrows():
            row = {c: (_clean(rec[c]) if c in df.columns else None) for c in INDEX_DB_COLS}
            if row["close"] is None:
                continue
            store[pd.Timestamp(ts).date()] = row
            n += 1
        return n

    def get_index(self, session, symbol, start=None, end=None):
        store = self._index.get(symbol, {})
        days = sorted(d for d in store if (start is None or d >= start) and (end is None or d <= end))
        df = pd.DataFrame([store[d] for d in days], columns=INDEX_DB_COLS)
        df.index = pd.DatetimeIndex([pd.Timestamp(d) for d in days], name="trade_date")
        return df.astype("float64")

    def get_last_index_date(self, session, symbol):
        store = self._index.get(symbol)
        return max(store) if store else None

    # features_daily
    def upsert_features(self, session, code, df):
        if df is None or len(df) == 0:
            return 0
        store = self._features.setdefault(code, {})
        for ts, rec in df.iterrows():
            row = {"target_date": pd.Timestamp(rec["target_date"]).date()}
            for c in FEATURE_COLUMNS:
                row[c] = _clean(rec[c]) if c in df.columns else None
            store[pd.Timestamp(ts).date()] = row
        return len(df)

    def get_features(self, session, code, start=None, end=None):
        store = self._features.get(code, {})
        days = sorted(d for d in store if (start is None or d >= start) and (end is None or d <= end))
        df = pd.DataFrame([store[d] for d in days], columns=["target_date"] + FEATURE_COLUMNS)
        df.index = pd.DatetimeIndex([pd.Timestamp(d) for d in days], name="base_date")
        df["target_date"] = pd.to_datetime(df["target_date"])
        df[FEATURE_COLUMNS] = df[FEATURE_COLUMNS].astype("float64")
        return df

    def get_last_feature_date(self, session, code):
        store = self._features.get(code)
        return max(store) if store else None

    def delete_features(self, session, code):
        return len(self._features.pop(code, {}))

    # model_versions / model_weights
    def upsert_model_version(self, session, version, method, *, train_start=None, train_end=None, n_days=500,
                             direction_acc=None, baseline_acc=None, mae=None):
        m = self._models.setdefault(version, {"is_active": False, "order": len(self._models)})
        m.update(method=method, train_start=train_start, train_end=train_end, n_days=n_days,
                 direction_acc=direction_acc, baseline_acc=baseline_acc, mae=mae)

    def set_model_weights(self, session, version, weights):
        self._weights.setdefault(version, {}).update({str(k): float(v) for k, v in weights.items()})
        return len(weights)

    def get_model_weights(self, session, version):
        return dict(self._weights.get(version, {}))

    def get_model_version(self, session, version):
        m = self._models.get(version)
        return None if m is None else SimpleNamespace(version=version, **m)

    def list_model_versions(self, session):
        return [v for v, _ in sorted(self._models.items(), key=lambda kv: kv[1]["order"])]

    def activate_model(self, session, version):
        if version not in self._models:
            raise KeyError(version)
        for m in self._models.values():
            m["is_active"] = False
        self._models[version]["is_active"] = True

    def get_active_model(self, session):
        active = [(m["order"], v) for v, m in self._models.items() if m["is_active"]]
        if not active:
            return None
        _, version = max(active)
        m = self._models[version]
        return ModelRecord(version, m["method"], self.get_model_weights(session, version), int(m["n_days"]), True)

    # predictions
    def upsert_prediction(self, session, row):
        for key in ("code", "base_date", "version", "target_date", "base_close", "pred_return_pct"):
            if _clean(row.get(key)) is None:
                raise ValueError(key)
        existing = next((p for p in self.preds if (p.code, p.base_date, p.version) == (row["code"], row["base_date"], row["version"])), None)
        cols = ["target_date", "base_close", "pred_return_pct", "up_prob", "price_low", "price_high"]
        values = {c: _clean(row.get(c)) for c in cols}
        if existing is None:
            self.preds.append(FakePrediction(len(self.preds) + 1, row["code"], row["base_date"], row["version"], **values))
        else:
            for c, v in values.items():
                setattr(existing, c, v)            # 실제값(actual_*, hit)은 건드리지 않는다

    def get_prediction(self, session, code, base_date, version):
        return next((p for p in self.preds if (p.code, p.base_date, p.version) == (code, base_date, version)), None)

    def get_prediction_for_target(self, session, code, target_date, version):
        hits = [p for p in self.preds if p.code == code and p.target_date == target_date and p.version == version]
        return max(hits, key=lambda p: p.base_date) if hits else None

    def get_unsettled_predictions(self, session, *, target_up_to, code=None):
        out = [p for p in self.preds if p.actual_close is None and p.target_date <= target_up_to and (code is None or p.code == code)]
        return sorted(out, key=lambda p: (p.target_date, p.code))

    def get_settled_predictions(self, session, *, since_target, code=None):
        out = [p for p in self.preds if p.actual_close is not None and p.target_date >= since_target and (code is None or p.code == code)]
        return sorted(out, key=lambda p: (p.target_date, p.code))

    def set_prediction_actual(self, session, prediction_id, actual_close, actual_return_pct, hit):
        p = next(p for p in self.preds if p.id == prediction_id)
        p.actual_close, p.actual_return_pct, p.hit = actual_close, actual_return_pct, bool(hit)

    def get_recent_hits(self, session, code, version=None, limit=30):
        out = [p for p in self.preds if p.code == code and p.actual_close is not None and (version is None or p.version == version)]
        return sorted(out, key=lambda p: p.target_date, reverse=True)[:limit]


# ------------------------------------------------------------------ 저장소 묶음
class FakeBackend:
    name = "fake"
    supports_rollback = False

    def __init__(self):
        self.db = FakeRepo()

    def scope(self):
        return contextlib.nullcontext(None)

    def close(self):
        pass


class SqliteBackend:
    name = "sqlite"
    supports_rollback = True

    def __init__(self):
        from app.db import repo
        from app.db.connection import create_all, make_engine, make_session_factory, session_scope

        self._session_scope = session_scope
        self.engine = make_engine("sqlite://")
        create_all(self.engine)
        self.factory = make_session_factory(self.engine)
        self.db = repo

    def scope(self):
        return self._session_scope(self.factory)

    def close(self):
        self.engine.dispose()


try:
    import sqlalchemy  # noqa: F401
    HAVE_SQLALCHEMY = True
except ImportError:
    HAVE_SQLALCHEMY = False
