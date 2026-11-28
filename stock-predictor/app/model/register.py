"""학습한 모델을 DB에 등록하고(model_versions, model_weights) 합격하면 활성화한다.

v1은 미국 점수 하나와 절편만 쓰는 모델이다(분해 비교에서 점수를 더 넣어도 이득이 없었다).
나머지 점수의 가중치는 0으로 저장해 화면의 요소별 기여도 표가 그대로 동작한다.
"""
from __future__ import annotations

from dataclasses import dataclass

from .evaluate import evaluate, should_activate
from .walkforward import WalkForwardParams, fit_final, run_walk_forward
from .weights import V1_COLUMNS, V1_VERSION, ensure_v0_model, _db

VARIANT = "us_only"


@dataclass
class RegisterResult:
    version: str
    weights: dict
    ok: bool
    reasons: list
    activated: bool
    summary: dict
    fit: dict


def register_v1(session, panel, *, db=None, p: WalkForwardParams = WalkForwardParams(), activate: bool = True,
                version: str = V1_VERSION) -> RegisterResult:
    """검증 -> 최종 가중치 학습 -> 등록 -> (합격하고 activate이면) 활성화.

    검증 요약을 모델 행(적중률, 기준선, MAE)에 남긴다. 불합격이면 등록은 하되 활성화하지 않는다.
    """
    db = _db(db)
    res = run_walk_forward(panel, p, variants={VARIANT: V1_COLUMNS})
    col = f"pred_{VARIANT}"
    summary = evaluate(res.predictions, [col])
    ok, reasons = should_activate(summary, col)
    fit = fit_final(panel, p, V1_COLUMNS)
    m = summary["models"][col]
    ensure_v0_model(session, db=db)
    db.upsert_model_version(session, version, "ridge", train_start=fit["train_start"], train_end=fit["train_end"],
                            n_days=p.train_days, direction_acc=m["hit_rate"],
                            baseline_acc=summary["baselines"][summary["best_baseline"]], mae=m["mae"])
    db.set_model_weights(session, version, fit["weights"])
    activated = bool(ok and activate)
    if activated:
        db.activate_model(session, version)
    return RegisterResult(version, fit["weights"], ok, reasons, activated, summary, fit)
