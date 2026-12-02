"""8개 테이블의 SQLAlchemy 정의. sql/001_create_tables.sql과 같은 구조다.

MariaDB에서는 sql/001_create_tables.sql로 테이블을 만들고, 이 모델은 읽기·쓰기용이다.
테스트(SQLite)에서는 connection.create_all()로 이 모델에서 테이블을 만든다.
숫자 컬럼은 asdecimal=False라서 Decimal이 아니라 float으로 읽힌다(pandas에서 쓰기 편하게).
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, Enum, ForeignKey, Index, Integer,
    Numeric, SmallInteger, String, Text, UniqueConstraint, func, text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# SQLite는 INTEGER PRIMARY KEY만 자동 증가하므로 SQLite에서는 Integer로 바꿔 쓴다.
BigIntPk = BigInteger().with_variant(Integer, "sqlite")


def num(precision: int, scale: int) -> Numeric:
    return Numeric(precision, scale, asdecimal=False)


class Base(DeclarativeBase):
    pass


class Stock(Base):
    __tablename__ = "stocks"
    __table_args__ = (Index("idx_stocks_name", "name"),)

    code: Mapped[str] = mapped_column(String(6), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    market: Mapped[str] = mapped_column(Enum("KOSPI", "KOSDAQ", name="market_enum"), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    is_tracked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    is_seed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    last_loaded_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class PriceDaily(Base):
    __tablename__ = "prices_daily"
    __table_args__ = (
        CheckConstraint("close > 0", name="ck_prices_close_pos"),
        CheckConstraint("volume >= 0", name="ck_prices_volume_nonneg"),    # NULL은 통과(거래량을 모르는 날)
    )

    code: Mapped[str] = mapped_column(String(6), ForeignKey("stocks.code"), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[float | None] = mapped_column(num(14, 2))
    high: Mapped[float | None] = mapped_column(num(14, 2))
    low: Mapped[float | None] = mapped_column(num(14, 2))
    close: Mapped[float] = mapped_column(num(14, 2), nullable=False)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    change_pct: Mapped[float | None] = mapped_column(num(8, 4))


class IndexDaily(Base):
    __tablename__ = "index_daily"
    __table_args__ = (CheckConstraint("close > 0", name="ck_index_close_pos"),)

    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    close: Mapped[float] = mapped_column(num(14, 4), nullable=False)
    change_pct: Mapped[float | None] = mapped_column(num(8, 4))


_SCORE_COLS = ("ma7_score", "ma14_score", "ma30_score", "ma120_score", "market_score", "market5_score", "us_score", "volume_score")


class FeatureDaily(Base):
    __tablename__ = "features_daily"
    __table_args__ = (
        # 점수는 코드에서 -1~1로 자르지만(finalize), DB도 한 번 더 막는다. NULL(계산 불가)은 통과.
        CheckConstraint(" AND ".join(f"{c} BETWEEN -1 AND 1" for c in _SCORE_COLS), name="ck_features_score_range"),
        CheckConstraint("target_date > base_date", name="ck_features_dates"),
    )

    code: Mapped[str] = mapped_column(String(6), ForeignKey("stocks.code"), primary_key=True)
    base_date: Mapped[date] = mapped_column(Date, primary_key=True)
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    ma7_score: Mapped[float | None] = mapped_column(num(6, 4))
    ma14_score: Mapped[float | None] = mapped_column(num(6, 4))
    ma30_score: Mapped[float | None] = mapped_column(num(6, 4))
    ma120_score: Mapped[float | None] = mapped_column(num(6, 4))
    market_score: Mapped[float | None] = mapped_column(num(6, 4))
    market5_score: Mapped[float | None] = mapped_column(num(6, 4))
    us_score: Mapped[float | None] = mapped_column(num(6, 4))
    volume_score: Mapped[float | None] = mapped_column(num(6, 4))


class ModelVersion(Base):
    __tablename__ = "model_versions"
    __table_args__ = (
        CheckConstraint("n_days > 0", name="ck_model_n_days"),
        CheckConstraint("direction_acc BETWEEN 0 AND 1 AND baseline_acc BETWEEN 0 AND 1", name="ck_model_acc_range"),
        CheckConstraint("train_start <= train_end", name="ck_model_train_range"),
        # "활성 모델은 하나"를 DB가 막는다. 활성일 때만 active_slot에 1을 넣고 아니면 NULL이라서, UNIQUE는 1이 둘이 되는 것만 막는다.
        UniqueConstraint("active_slot", name="uq_model_active_slot"),
        CheckConstraint(
            "(is_active = 1 AND active_slot IS NOT NULL AND active_slot = 1) OR (is_active = 0 AND active_slot IS NULL)",
            name="ck_model_active_consistent",   # CHECK는 식이 NULL이면 통과하므로 IS NOT NULL을 명시한다
        ),
    )

    version: Mapped[str] = mapped_column(String(20), primary_key=True)
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    train_start: Mapped[date | None] = mapped_column(Date)
    train_end: Mapped[date | None] = mapped_column(Date)
    n_days: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("500"))
    direction_acc: Mapped[float | None] = mapped_column(num(5, 4))
    baseline_acc: Mapped[float | None] = mapped_column(num(5, 4))
    mae: Mapped[float | None] = mapped_column(num(8, 4))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    active_slot: Mapped[int | None] = mapped_column(SmallInteger)       # 활성이면 1, 아니면 NULL. UNIQUE로 활성 하나를 보장
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class ModelWeight(Base):
    __tablename__ = "model_weights"

    version: Mapped[str] = mapped_column(String(20), ForeignKey("model_versions.version"), primary_key=True)
    component: Mapped[str] = mapped_column(String(20), primary_key=True)
    weight: Mapped[float] = mapped_column(num(10, 6), nullable=False)


class Prediction(Base):
    __tablename__ = "predictions"
    __table_args__ = (
        UniqueConstraint("code", "base_date", "version", name="uq_pred"),
        Index("idx_pred_target", "code", "target_date"),
        CheckConstraint("base_close > 0", name="ck_pred_base_close"),
        CheckConstraint("up_prob BETWEEN 0 AND 1", name="ck_pred_up_prob"),
        CheckConstraint("price_low <= price_high", name="ck_pred_price_range"),
        CheckConstraint("target_date > base_date", name="ck_pred_dates"),
    )

    id: Mapped[int] = mapped_column(BigIntPk, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(6), ForeignKey("stocks.code"), nullable=False)
    base_date: Mapped[date] = mapped_column(Date, nullable=False)
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    version: Mapped[str] = mapped_column(String(20), ForeignKey("model_versions.version"), nullable=False)
    base_close: Mapped[float] = mapped_column(num(14, 2), nullable=False)
    pred_return_pct: Mapped[float] = mapped_column(num(8, 4), nullable=False)
    up_prob: Mapped[float | None] = mapped_column(num(5, 4))
    price_low: Mapped[float | None] = mapped_column(num(14, 2))
    price_high: Mapped[float | None] = mapped_column(num(14, 2))
    actual_close: Mapped[float | None] = mapped_column(num(14, 2))
    actual_return_pct: Mapped[float | None] = mapped_column(num(8, 4))
    hit: Mapped[bool | None] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        Index("idx_runs_job", "job", "started_at"),
        UniqueConstraint("active_job", name="uq_runs_active_job"),   # 실행 중인 같은 작업이 둘이 되지 못하게 DB가 막는다
        # running이면 active_job=job, 아니면 NULL. 끝났는데 active_job을 비우지 않아 작업이 영영 막히는 실수를 DB가 막는다.
        # CHECK는 식이 NULL이면 통과하므로 "IS NOT NULL"을 명시했다.
        CheckConstraint(
            "(status = 'running' AND active_job IS NOT NULL AND active_job = job) OR (status <> 'running' AND active_job IS NULL)",
            name="ck_runs_active_consistent",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPk, primary_key=True, autoincrement=True)
    job: Mapped[str] = mapped_column(String(30), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(Enum("running", "success", "failed", name="run_status"), nullable=False)
    processed_rows: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str | None] = mapped_column(Text)
    # 실행 중일 때만 job 이름을 넣고, 끝나거나 닫히면 NULL. UNIQUE라서 NULL은 여러 개, 이름은 하나만 가능하다.
    active_job: Mapped[str | None] = mapped_column(String(30))
    # 실행 중인 작업이 주기적으로 갱신하는 "마지막으로 살아 있던 시각". NULL이면 시작 시각(started_at)을 쓴다.
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime)
