"""DB에서 읽어 온 값을 담는 가벼운 자료형(SQLAlchemy 없이 쓸 수 있다)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ModelRecord:
    version: str
    method: str                                   # formula, ridge, logistic
    weights: dict = field(default_factory=dict)   # 항목 이름(ma7, market, ..., intercept) -> 가중치
    n_days: int = 500
    is_active: bool = False
