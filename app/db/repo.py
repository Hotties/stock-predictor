"""DB 읽기·쓰기 함수 모음(M1 범위). 다른 층은 SQL을 직접 쓰지 않고 이 파일의 함수만 부른다.

- 쓰기는 모두 UPSERT라서 같은 작업을 다시 해도 결과가 같다.
- 일봉·지수는 pandas 데이터프레임(날짜 인덱스)으로 주고받는다.
- 시각은 시간대 없는(naive) KST로 저장한다(app.clock.now_kst_naive).
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import func, select, update, delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import FeatureDaily, IndexDaily, ModelVersion, ModelWeight, PipelineRun, PriceDaily, Prediction, Stock
from .records import ModelRecord

CHUNK = 100  # 한 번에 넣는 행 수(컬럼 8개 x 100행 = 변수 800개, 오래된 SQLite의 999개 제한 안)
PRICE_COLS = ["open", "high", "low", "close", "volume", "change_pct"]
INDEX_COLS = ["close", "change_pct"]


# ----------------------------------------------------------------- 공통 도우미
def _clean(value):
    """NaN/NaT를 None으로, numpy 숫자를 파이썬 숫자로 바꾼다."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        return value.item()
    return value


def _upsert(session: Session, model, rows: list[dict], key_cols: list[str], update_cols: list[str]) -> int:
    """같은 키가 있으면 덮어쓰고 없으면 넣는다. MariaDB와 SQLite(테스트)를 지원한다."""
    if not rows:
        return 0
    dialect = session.get_bind().dialect.name
    table = model.__table__
    for i in range(0, len(rows), CHUNK):
        chunk = rows[i : i + CHUNK]
        if dialect in ("mysql", "mariadb"):
            from sqlalchemy.dialects.mysql import insert as mysql_insert

            stmt = mysql_insert(table).values(chunk)
            stmt = stmt.on_duplicate_key_update({c: stmt.inserted[c] for c in update_cols})
        elif dialect == "sqlite":
            from sqlalchemy.dialects.sqlite import insert as sqlite_insert

            stmt = sqlite_insert(table).values(chunk)
            stmt = stmt.on_conflict_do_update(
                index_elements=key_cols, set_={c: stmt.excluded[c] for c in update_cols}
            )
        else:
            raise NotImplementedError(f"지원하지 않는 DB: {dialect}")
        session.execute(stmt)
    return len(rows)


def _to_date(value) -> date:
    return pd.Timestamp(value).date()


# ----------------------------------------------------------------- stocks
def upsert_stocks(session: Session, rows: list[dict]) -> int:
    """종목 마스터를 넣거나 갱신한다. rows: code, name, market, is_active.

    이름·시장·지원 여부만 덮어쓰고, 편입·시드·마지막 적재일은 건드리지 않는다.
    """
    cleaned = [
        {
            "code": str(r["code"]),
            "name": r["name"],
            "market": r["market"],
            "is_active": bool(r.get("is_active", True)),
        }
        for r in rows
    ]
    return _upsert(session, Stock, cleaned, ["code"], ["name", "market", "is_active"])


def get_stock(session: Session, code: str) -> Stock | None:
    return session.get(Stock, code)


def list_stocks(
    session: Session,
    *,
    is_active: bool | None = None,
    is_tracked: bool | None = None,
    is_seed: bool | None = None,
    market: str | None = None,
) -> list[Stock]:
    stmt = select(Stock).order_by(Stock.code)
    if is_active is not None:
        stmt = stmt.where(Stock.is_active == is_active)
    if is_tracked is not None:
        stmt = stmt.where(Stock.is_tracked == is_tracked)
    if is_seed is not None:
        stmt = stmt.where(Stock.is_seed == is_seed)
    if market is not None:
        stmt = stmt.where(Stock.market == market)
    return list(session.scalars(stmt))


def set_stock_flags(session: Session, code: str, **flags) -> None:
    """is_active, is_tracked, is_seed 중 넘긴 것만 바꾼다."""
    allowed = {"is_active", "is_tracked", "is_seed"}
    bad = set(flags) - allowed
    if bad:
        raise ValueError(f"바꿀 수 없는 컬럼: {sorted(bad)}")
    if flags:
        session.execute(update(Stock).where(Stock.code == code).values(**flags))


def set_last_loaded_date(session: Session, code: str, d: date | None) -> None:
    session.execute(update(Stock).where(Stock.code == code).values(last_loaded_date=d))


# ----------------------------------------------------------------- prices_daily
def upsert_prices(session: Session, code: str, df: pd.DataFrame) -> int:
    """일봉을 저장한다. df: 날짜 인덱스, 컬럼 open, high, low, close, volume, change_pct."""
    if df is None or len(df) == 0:
        return 0
    rows = []
    for ts, rec in df.iterrows():
        row = {"code": code, "trade_date": _to_date(ts)}
        for c in PRICE_COLS:
            row[c] = _clean(rec[c]) if c in df.columns else None
        if row["close"] is None:
            continue  # 종가가 없는 행은 저장하지 않는다
        rows.append(row)
    return _upsert(session, PriceDaily, rows, ["code", "trade_date"], PRICE_COLS)


def get_prices(session: Session, code: str, start: date | None = None, end: date | None = None) -> pd.DataFrame:
    stmt = select(
        PriceDaily.trade_date, PriceDaily.open, PriceDaily.high, PriceDaily.low,
        PriceDaily.close, PriceDaily.volume, PriceDaily.change_pct,
    ).where(PriceDaily.code == code).order_by(PriceDaily.trade_date)
    if start is not None:
        stmt = stmt.where(PriceDaily.trade_date >= start)
    if end is not None:
        stmt = stmt.where(PriceDaily.trade_date <= end)
    return _frame(session.execute(stmt).all(), ["trade_date"] + PRICE_COLS)


def get_last_price_date(session: Session, code: str) -> date | None:
    return session.scalar(select(func.max(PriceDaily.trade_date)).where(PriceDaily.code == code))


def get_close_on(session: Session, code: str, d: date) -> float | None:
    return session.scalar(
        select(PriceDaily.close).where(PriceDaily.code == code, PriceDaily.trade_date == d)
    )


def count_prices(session: Session, code: str) -> int:
    return int(session.scalar(select(func.count()).select_from(PriceDaily).where(PriceDaily.code == code)) or 0)


def delete_prices(session: Session, code: str) -> int:
    """수정주가가 바뀐 종목의 일봉을 모두 지운다(전체 재적재 전)."""
    return session.execute(delete(PriceDaily).where(PriceDaily.code == code)).rowcount


# ----------------------------------------------------------------- index_daily
def upsert_index(session: Session, symbol: str, df: pd.DataFrame) -> int:
    """지수·환율 종가를 저장한다. df: 날짜 인덱스, 컬럼 close, change_pct."""
    if df is None or len(df) == 0:
        return 0
    rows = []
    for ts, rec in df.iterrows():
        row = {"symbol": symbol, "trade_date": _to_date(ts)}
        for c in INDEX_COLS:
            row[c] = _clean(rec[c]) if c in df.columns else None
        if row["close"] is None:
            continue
        rows.append(row)
    return _upsert(session, IndexDaily, rows, ["symbol", "trade_date"], INDEX_COLS)


def get_index(session: Session, symbol: str, start: date | None = None, end: date | None = None) -> pd.DataFrame:
    stmt = select(IndexDaily.trade_date, IndexDaily.close, IndexDaily.change_pct).where(
        IndexDaily.symbol == symbol
    ).order_by(IndexDaily.trade_date)
    if start is not None:
        stmt = stmt.where(IndexDaily.trade_date >= start)
    if end is not None:
        stmt = stmt.where(IndexDaily.trade_date <= end)
    return _frame(session.execute(stmt).all(), ["trade_date"] + INDEX_COLS)


def get_last_index_date(session: Session, symbol: str) -> date | None:
    return session.scalar(select(func.max(IndexDaily.trade_date)).where(IndexDaily.symbol == symbol))


def _frame(rows, columns: list[str]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=columns)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df = df.set_index("trade_date")
    return df.astype("float64") if len(df) else df


# ----------------------------------------------------------------- pipeline_runs
def start_run(session: Session, job: str, now: datetime) -> int | None:
    """실행 기록을 시작한다. 같은 job이 이미 running이면 None.

    확인과 기록을 따로 하지 않는다. active_job 열의 UNIQUE 제약이 "실행 중인 같은 작업은 하나"를 DB 안에서 보장하고,
    두 프로세스가 동시에 호출해도 하나만 성공한다. 실패하면 세션이 롤백되므로 이 호출은 자기 트랜잭션에서 한다.
    """
    run = PipelineRun(job=job, started_at=now, status="running", active_job=job, heartbeat_at=now)
    session.add(run)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        return None
    return int(run.id)


def finish_run(
    session: Session, run_id: int, status: str, processed_rows: int | None = None,
    message: str | None = None, now: datetime | None = None,
) -> None:
    if status not in ("success", "failed"):
        raise ValueError("status는 success 또는 failed여야 합니다")
    session.execute(
        update(PipelineRun).where(PipelineRun.id == run_id).values(
            status=status, finished_at=now, processed_rows=processed_rows, message=message, active_job=None
        )
    )


def touch_run(session: Session, run_id: int, now: datetime) -> bool:
    """실행 중인 기록의 생존 신호(heartbeat_at)를 갱신한다. 이미 닫힌 기록이면 False(다른 쪽이 비정상 종료로 닫았을 수 있다)."""
    result = session.execute(
        update(PipelineRun).where(PipelineRun.id == run_id, PipelineRun.status == "running").values(heartbeat_at=now)
    )
    return result.rowcount > 0


def _last_alive():
    """마지막 생존 시각. 하트비트가 없는 옛 기록은 시작 시각을 쓴다."""
    return func.coalesce(PipelineRun.heartbeat_at, PipelineRun.started_at)


def is_running(session: Session, job: str, now: datetime, stale_after: timedelta) -> bool:
    """같은 작업이 실행 중인지. 마지막 생존 신호가 stale_after보다 오래된 running은 비정상 종료로 보고 무시한다."""
    cutoff = now - stale_after
    n = session.scalar(
        select(func.count()).select_from(PipelineRun).where(
            PipelineRun.job == job, PipelineRun.status == "running", _last_alive() > cutoff
        )
    )
    return bool(n)


def close_stale_runs(session: Session, job: str, now: datetime, stale_after: timedelta) -> int:
    """생존 신호가 끊긴 running 기록을 failed로 닫는다."""
    cutoff = now - stale_after
    result = session.execute(
        update(PipelineRun).where(
            PipelineRun.job == job, PipelineRun.status == "running", _last_alive() <= cutoff
        ).values(status="failed", finished_at=now, message="비정상 종료로 추정(생존 신호가 끊긴 running 기록)", active_job=None)
    )
    return result.rowcount


def get_last_success_run(session: Session, job: str) -> datetime | None:
    """job의 마지막 성공 실행 시작 시각. 하루 한 번만 하는 작업(종목 마스터 갱신, 백업)을 판단하는 데 쓴다."""
    return session.scalar(
        select(func.max(PipelineRun.started_at)).where(PipelineRun.job == job, PipelineRun.status == "success")
    )


# ----------------------------------------------------------------- features_daily (점수)
FEATURE_SCORE_COLS = [
    "ma7_score", "ma14_score", "ma30_score", "ma120_score",
    "market_score", "market5_score", "us_score", "volume_score",
]


def upsert_features(session: Session, code: str, df: pd.DataFrame) -> int:
    """점수를 저장한다. df: base_date 인덱스, 컬럼 target_date와 점수 8개(계산할 수 없는 점수는 NaN -> NULL)."""
    if df is None or len(df) == 0:
        return 0
    rows = []
    for ts, rec in df.iterrows():
        row = {"code": code, "base_date": _to_date(ts), "target_date": _to_date(rec["target_date"])}
        for c in FEATURE_SCORE_COLS:
            row[c] = _clean(rec[c]) if c in df.columns else None
        rows.append(row)
    return _upsert(session, FeatureDaily, rows, ["code", "base_date"], ["target_date"] + FEATURE_SCORE_COLS)


def get_features(session: Session, code: str, start: date | None = None, end: date | None = None) -> pd.DataFrame:
    cols = [getattr(FeatureDaily, c) for c in FEATURE_SCORE_COLS]
    stmt = select(FeatureDaily.base_date, FeatureDaily.target_date, *cols).where(FeatureDaily.code == code).order_by(FeatureDaily.base_date)
    if start is not None:
        stmt = stmt.where(FeatureDaily.base_date >= start)
    if end is not None:
        stmt = stmt.where(FeatureDaily.base_date <= end)
    df = pd.DataFrame(session.execute(stmt).all(), columns=["base_date", "target_date"] + FEATURE_SCORE_COLS)
    df["base_date"] = pd.to_datetime(df["base_date"])
    df["target_date"] = pd.to_datetime(df["target_date"])
    df = df.set_index("base_date")
    df[FEATURE_SCORE_COLS] = df[FEATURE_SCORE_COLS].astype("float64")
    return df


def get_last_feature_date(session: Session, code: str) -> date | None:
    return session.scalar(select(func.max(FeatureDaily.base_date)).where(FeatureDaily.code == code))


def delete_features(session: Session, code: str) -> int:
    """수정주가가 바뀐 종목의 점수를 모두 지운다(일봉이 바뀌면 점수도 다시 계산해야 한다)."""
    return session.execute(delete(FeatureDaily).where(FeatureDaily.code == code)).rowcount


# ----------------------------------------------------------------- model_versions / model_weights
def upsert_model_version(
    session: Session, version: str, method: str, *, train_start: date | None = None, train_end: date | None = None,
    n_days: int = 500, direction_acc: float | None = None, baseline_acc: float | None = None, mae: float | None = None,
) -> None:
    """모델 버전을 넣거나 갱신한다. is_active는 건드리지 않는다(activate_model로만 바꾼다)."""
    row = {"version": version, "method": method, "train_start": train_start, "train_end": train_end,
           "n_days": n_days, "direction_acc": direction_acc, "baseline_acc": baseline_acc, "mae": mae}
    _upsert(session, ModelVersion, [row], ["version"],
            ["method", "train_start", "train_end", "n_days", "direction_acc", "baseline_acc", "mae"])


def set_model_weights(session: Session, version: str, weights: dict) -> int:
    rows = [{"version": version, "component": str(k), "weight": float(v)} for k, v in weights.items()]
    return _upsert(session, ModelWeight, rows, ["version", "component"], ["weight"])


def get_model_weights(session: Session, version: str) -> dict:
    rows = session.execute(select(ModelWeight.component, ModelWeight.weight).where(ModelWeight.version == version)).all()
    return {c: float(w) for c, w in rows}


def get_model_version(session: Session, version: str) -> ModelVersion | None:
    return session.get(ModelVersion, version)


def list_model_versions(session: Session) -> list[ModelVersion]:
    return list(session.scalars(select(ModelVersion).order_by(ModelVersion.created_at, ModelVersion.version)))


def activate_model(session: Session, version: str) -> None:
    """version만 활성으로 만들고 나머지는 해제한다(한 번에 하나만 활성).

    is_active와 active_slot을 함께 바꾼다. 해제를 먼저 하고 지정을 나중에 해야 UNIQUE(active_slot)에 걸리지 않는다.
    두 곳에서 동시에 활성화하면 나중 쪽이 UNIQUE 위반(IntegrityError)으로 실패한다.
    """
    if session.get(ModelVersion, version) is None:
        raise KeyError(f"없는 모델 버전입니다: {version}")
    session.execute(update(ModelVersion).values(is_active=False, active_slot=None))
    session.execute(update(ModelVersion).where(ModelVersion.version == version).values(is_active=True, active_slot=1))


def get_active_model(session: Session) -> ModelRecord | None:
    mv = session.scalars(
        select(ModelVersion).where(ModelVersion.is_active == True)  # noqa: E712
        .order_by(ModelVersion.created_at.desc(), ModelVersion.version.desc()).limit(1)
    ).first()
    if mv is None:
        return None
    return ModelRecord(mv.version, mv.method, get_model_weights(session, mv.version), int(mv.n_days), True)


# ----------------------------------------------------------------- predictions
PREDICTION_UPDATE_COLS = ["target_date", "base_close", "pred_return_pct", "up_prob", "price_low", "price_high"]


def upsert_prediction(session: Session, row: dict) -> None:
    """예측을 저장한다. 키: code, base_date, version. 같은 키가 있으면 예측값만 덮어쓰고 실제값(actual_*, hit)은 건드리지 않는다."""
    data = {k: _clean(v) for k, v in row.items()}
    for key in ("code", "base_date", "version", *PREDICTION_UPDATE_COLS[:3]):
        if data.get(key) is None:
            raise ValueError(f"예측 저장에 {key}가 필요합니다")
    for c in PREDICTION_UPDATE_COLS:
        data.setdefault(c, None)
    _upsert(session, Prediction, [data], ["code", "base_date", "version"], PREDICTION_UPDATE_COLS)


def get_prediction(session: Session, code: str, base_date: date, version: str) -> Prediction | None:
    return session.scalars(
        select(Prediction).where(Prediction.code == code, Prediction.base_date == base_date, Prediction.version == version)
    ).first()


def get_prediction_for_target(session: Session, code: str, target_date: date, version: str) -> Prediction | None:
    """대상일의 예측(여러 건이면 기준일이 가장 늦은 것)."""
    return session.scalars(
        select(Prediction).where(Prediction.code == code, Prediction.target_date == target_date, Prediction.version == version)
        .order_by(Prediction.base_date.desc()).limit(1)
    ).first()


def get_unsettled_predictions(session: Session, *, target_up_to: date, code: str | None = None) -> list[Prediction]:
    """대상일이 target_up_to 이하인데 실제값이 아직 없는 예측(실제값 채우기 대상)."""
    stmt = select(Prediction).where(Prediction.actual_close.is_(None), Prediction.target_date <= target_up_to)
    if code is not None:
        stmt = stmt.where(Prediction.code == code)
    return list(session.scalars(stmt.order_by(Prediction.target_date, Prediction.code)))


def get_settled_predictions(session: Session, *, since_target: date, code: str | None = None) -> list[Prediction]:
    """대상일이 since_target 이후이고 실제값이 이미 채워진 예측(실제값 다시 확인 대상)."""
    stmt = select(Prediction).where(Prediction.actual_close.is_not(None), Prediction.target_date >= since_target)
    if code is not None:
        stmt = stmt.where(Prediction.code == code)
    return list(session.scalars(stmt.order_by(Prediction.target_date, Prediction.code)))


def set_prediction_actual(session: Session, prediction_id: int, actual_close: float, actual_return_pct: float, hit: bool) -> None:
    session.execute(
        update(Prediction).where(Prediction.id == prediction_id)
        .values(actual_close=actual_close, actual_return_pct=actual_return_pct, hit=bool(hit))
    )


def get_recent_hits(session: Session, code: str, version: str | None = None, limit: int = 30) -> list[Prediction]:
    """실제값이 채워진 최근 예측(적중 기록 화면용), 대상일이 가장 늦은 순."""
    stmt = select(Prediction).where(Prediction.code == code, Prediction.actual_close.is_not(None))
    if version is not None:
        stmt = stmt.where(Prediction.version == version)
    return list(session.scalars(stmt.order_by(Prediction.target_date.desc()).limit(limit)))
