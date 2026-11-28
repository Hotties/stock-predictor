"""v0 가중치(수식 모델)와 그 등록.

v0는 학습 전의 가설 기준 모델이다(M0 점검에서 정한 임의의 시작값). 회귀(v1)와 비교할 기준선이라서 한 번 등록하면 고치지 않는다.
점수 상수를 확정 값으로 바꾼 뒤에도 v0 가중치는 그대로 둔다(점수 1.0의 크기가 달라졌을 뿐 값은 가설이다).
"""
from __future__ import annotations

V0_VERSION = "v0-formula"

V0_WEIGHTS = {
    "us": 0.30,        # 미국 증시가 오르면 다음 한국 거래일에도 오르는 경향
    "market": 0.10,    # 시장 분위기의 연속성
    "market5": 0.05,   # 시장의 최근 5일 흐름이 이어지는 경향
    "ma7": -0.05,      # 단기 과열 뒤 되돌림
    "ma14": 0.0,       # 판단 보류
    "ma30": 0.05,      # 중기 추세 추종
    "ma120": 0.05,     # 장기 추세 추종
    "volume": 0.05,    # 거래량 동반 움직임의 연속성
    "intercept": 0.0,
}


V1_VERSION = "v1-us"
V1_COLUMNS = ["us_score"]                       # v1이 쓰는 점수(미국 증시 영향 하나뿐, 나머지 가중치는 0)
SHADOW_VERSIONS = (V0_VERSION,)                 # 활성 모델이 아니어도 함께 저장해 실제 결과를 비교할 모델

MODEL_NOTES = {
    V1_VERSION: "방향 참고용: 간밤 미국 증시의 영향만 반영한 모델입니다. 종목 간 순위는 구분하지 못합니다.",
    V0_VERSION: "초기 가설 모델(학습 전)입니다. 참고 지표입니다.",
}


def model_note(version: str | None) -> str | None:
    return MODEL_NOTES.get(version) if version else None


def _db(db):
    if db is not None:
        return db
    from ..db import repo

    return repo


def ensure_v0_model(session, *, db=None) -> str:
    """v0 모델이 없으면 등록하고, 활성 모델이 하나도 없으면 v0를 활성화한다. 여러 번 불러도 안전하다.

    이미 등록된 v0 가중치는 덮어쓰지 않고, 다른 버전이 활성이면 그대로 둔다. 반환: v0 버전 이름.
    """
    db = _db(db)
    if not db.get_model_weights(session, V0_VERSION):
        db.upsert_model_version(session, V0_VERSION, "formula", n_days=500)
        db.set_model_weights(session, V0_VERSION, V0_WEIGHTS)
    if db.get_active_model(session) is None:
        db.activate_model(session, V0_VERSION)
    return V0_VERSION
