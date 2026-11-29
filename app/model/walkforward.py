"""Walk-forward 검증과 릿지 회귀(numpy만 사용).

방식(설계 5절): 기준일 500거래일로 학습하고 그다음 20거래일로 검증한 뒤 20일씩 밀면서 반복한다. 데이터를 섞지 않는다.
- 학습·검증은 "날짜" 기준으로 자른다. 같은 날의 모든 종목이 같은 쪽에 들어간다.
- 릿지 규칙의 세기(alpha)는 학습 구간 안에서만 고른다: 학습 구간의 마지막 inner_val_days일을 따로 떼어 검증하고,
  가장 오차가 작은 alpha를 정한 뒤 학습 구간 전체로 다시 맞춘다. 검증 구간의 정답은 alpha 선택에도 쓰지 않는다.
- 가중치는 전 종목 공통이다. 절편은 규제하지 않는다.
- 점수는 이미 [-1, 1]이라 따로 표준화하지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..features.builder import FEATURE_COLUMNS
from .predict import INTERCEPT, component_of
from .weights import V0_WEIGHTS


@dataclass(frozen=True)
class WalkForwardParams:
    train_days: int = 500
    val_days: int = 20
    step_days: int = 20
    inner_val_days: int = 60
    alpha_multipliers: tuple = (0.001, 0.01, 0.1, 1.0, 10.0)   # alpha = 배수 x 학습 행 수


# 비교용 변형: 어떤 점수들을 쓰는지. ridge가 운영 후보(8개 전부)이고, 나머지는 "어느 점수가 실제로 도움이 되는가"를 보는 분해 비교용이다.
VARIANTS = {
    "ridge": list(FEATURE_COLUMNS),
    "us_only": ["us_score"],
    "us_market": ["us_score", "market_score", "market5_score"],
    "stock_only": ["ma7_score", "ma14_score", "ma30_score", "ma120_score", "volume_score"],   # 종목 고유 점수만(시장·미국 제외)
}


@dataclass(frozen=True)
class Fold:
    index: int
    train_dates: tuple
    val_dates: tuple


def make_folds(dates, p: WalkForwardParams) -> list[Fold]:
    ds = sorted(set(pd.to_datetime(list(dates))))
    folds = []
    for i, start in enumerate(range(p.train_days, len(ds), p.step_days)):
        folds.append(Fold(i, tuple(ds[start - p.train_days:start]), tuple(ds[start:start + p.val_days])))
    return folds


def fit_ridge(X: np.ndarray, y: np.ndarray, alpha: float) -> tuple[np.ndarray, float]:
    """절편을 규제하지 않는 릿지. 반환: (계수, 절편)."""
    xm, ym = X.mean(axis=0), float(y.mean())
    Xc = X - xm
    w = np.linalg.solve(Xc.T @ Xc + alpha * np.eye(X.shape[1]), Xc.T @ (y - ym))
    return w, ym - float(xm @ w)


def predict_linear(X: np.ndarray, w: np.ndarray, b: float) -> np.ndarray:
    return X @ w + b


def _xy(panel: pd.DataFrame, cols=None):
    return panel[list(cols or FEATURE_COLUMNS)].to_numpy(dtype=float), panel["ret_pct"].to_numpy(dtype=float)


def select_alpha(train: pd.DataFrame, p: WalkForwardParams, cols=None) -> float:
    """학습 구간 안에서만 alpha를 고른다."""
    dates = sorted(train["base_date"].unique())
    if len(dates) <= p.inner_val_days + 20:
        return p.alpha_multipliers[len(p.alpha_multipliers) // 2] * len(train)
    cut = dates[-p.inner_val_days]
    fit, val = train[train["base_date"] < cut], train[train["base_date"] >= cut]
    Xf, yf = _xy(fit, cols)
    Xv, yv = _xy(val, cols)
    best, best_mse = None, np.inf
    for mult in p.alpha_multipliers:
        alpha = mult * len(fit)
        w, b = fit_ridge(Xf, yf, alpha)
        mse = float(np.mean((predict_linear(Xv, w, b) - yv) ** 2))
        if mse < best_mse:
            best, best_mse = mult, mse
    return best * len(train)


def weights_dict(w: np.ndarray, b: float, cols=None) -> dict:
    """계수를 가중치 항목 이름으로 바꾼다. 쓰지 않은 점수의 가중치는 0.0으로 채워서 항상 8개 항목 + 절편이 된다."""
    cols = list(cols or FEATURE_COLUMNS)
    out = {component_of(c): 0.0 for c in FEATURE_COLUMNS}
    out.update({component_of(c): float(v) for c, v in zip(cols, w)})
    out[INTERCEPT] = float(b)
    return out


@dataclass
class WalkForwardResult:
    predictions: pd.DataFrame                    # 검증 행 + pred_<변형 이름>, pred_v0, pred_us_naive, fold
    folds: list = field(default_factory=list)    # 폴드별 {fold, 기간, alpha, n_train, n_val, weights(ridge), variants{이름: 가중치}}


def v0_predictions(panel: pd.DataFrame) -> np.ndarray:
    w = np.array([V0_WEIGHTS[component_of(c)] for c in FEATURE_COLUMNS])
    return panel[FEATURE_COLUMNS].to_numpy(dtype=float) @ w + V0_WEIGHTS[INTERCEPT]


def run_walk_forward(panel: pd.DataFrame, p: WalkForwardParams = WalkForwardParams(), variants: dict | None = None) -> WalkForwardResult:
    variants = VARIANTS if variants is None else variants
    panel = panel.sort_values(["base_date", "code"]).reset_index(drop=True)
    parts, infos = [], []
    for fold in make_folds(panel["base_date"].unique(), p):
        train = panel[panel["base_date"].isin(fold.train_dates)]
        val = panel[panel["base_date"].isin(fold.val_dates)]
        if len(train) == 0 or len(val) == 0:
            continue
        part = val.copy()
        info = {"fold": fold.index, "train_start": fold.train_dates[0], "train_end": fold.train_dates[-1],
                "val_start": fold.val_dates[0], "val_end": fold.val_dates[-1], "n_train": len(train), "n_val": len(val), "variants": {}}
        for name, cols in variants.items():
            alpha = select_alpha(train, p, cols)
            w, b = fit_ridge(*_xy(train, cols), alpha)
            part[f"pred_{name}"] = predict_linear(val[list(cols)].to_numpy(dtype=float), w, b)
            info["variants"][name] = {"alpha_multiplier": alpha / len(train), "weights": weights_dict(w, b, cols)}
            if name == "ridge":
                info["alpha"], info["alpha_multiplier"], info["weights"] = alpha, alpha / len(train), weights_dict(w, b, cols)
        part["pred_v0"] = v0_predictions(val)
        part["pred_us_naive"] = val["us_score"].to_numpy(dtype=float)       # 학습 없이 미국 점수의 부호만 따라감
        part["fold"] = fold.index
        parts.append(part)
        infos.append(info)
    if parts:
        preds = pd.concat(parts, ignore_index=True)
    else:
        preds = panel.iloc[0:0].copy()
        for c in [f"pred_{n}" for n in variants] + ["pred_v0", "pred_us_naive", "fold"]:
            preds[c] = pd.Series(dtype="float64")
    return WalkForwardResult(preds, infos)


def fit_final(panel: pd.DataFrame, p: WalkForwardParams = WalkForwardParams(), cols=None) -> dict:
    """가장 최근 train_days일로 맞춘 최종 가중치(운영에 쓸 후보). 검증에 쓰지 않은 가장 최신 구간까지 포함한다."""
    dates = sorted(panel["base_date"].unique())[-p.train_days:]
    train = panel[panel["base_date"].isin(dates)]
    alpha = select_alpha(train, p, cols)
    w, b = fit_ridge(*_xy(train, cols), alpha)
    return {"weights": weights_dict(w, b, cols), "alpha": alpha, "n_train": len(train),
            "train_start": pd.Timestamp(dates[0]).date(), "train_end": pd.Timestamp(dates[-1]).date()}
