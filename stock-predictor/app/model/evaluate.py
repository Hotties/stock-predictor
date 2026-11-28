"""예측 평가: 방향 적중률, MAE, 기준선과의 비교, 활성화(합격) 판정.

방향 적중 = 예상과 실제의 부호가 같음(운영의 적중 규칙과 같다. 둘 다 0이면 적중, 실제만 0이면 빗나감).
기준선:
  always_up          항상 상승으로 예측(적중률 = 실제 상승 비율)
  same_as_yesterday  기준일 등락률의 부호를 그대로 따라감
  zero (MAE만)       항상 0%로 예측
같은 날의 종목들은 함께 움직이므로 표본 수만으로는 오차를 과소평가한다.
그래서 날짜별 평균 차이로 표준오차를 계산해 함께 보여 준다(date_se).
합격 기준(설계 5절): 적중률이 두 기준선 중 높은 쪽보다 2%p 이상 높고, 검증 예측이 5,000건 이상이고, MAE가 "예측 0%"보다 낮다.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

MIN_EDGE = 0.02
MIN_SAMPLES = 5000
BASELINES = ("always_up", "same_as_yesterday")


def hit_flags(pred, actual) -> np.ndarray:
    return np.sign(np.asarray(pred, dtype=float)) == np.sign(np.asarray(actual, dtype=float))


def baseline_predictions(df: pd.DataFrame) -> dict:
    return {"always_up": np.ones(len(df)), "same_as_yesterday": df["prev_ret_pct"].to_numpy(dtype=float)}


def _daily_corr(df: pd.DataFrame, col: str) -> float | None:
    """날짜마다 종목들 사이의 순위상관(예측 순서가 실제 순서와 얼마나 맞는지)의 평균."""
    vals = []
    for _, g in df.groupby("base_date"):
        if len(g) >= 5 and g[col].nunique() > 1 and g["ret_pct"].nunique() > 1:
            vals.append(g[col].rank().corr(g["ret_pct"].rank()))
    vals = [v for v in vals if not math.isnan(v)]
    return float(np.mean(vals)) if vals else None


def paired_diff(df: pd.DataFrame, a: str, b: str) -> dict:
    """두 모델의 차이(a - b)를 날짜별 평균으로 보고, 표준오차와 t값을 함께 낸다.
    hit_diff > 0이면 a의 적중률이 높고, mae_diff < 0이면 a의 오차가 작다. |t| < 2이면 우연과 구분하기 어렵다."""
    actual = df["ret_pct"].to_numpy(dtype=float)
    ha = hit_flags(df[a], actual).astype(float)
    hb = hit_flags(df[b], actual).astype(float)
    ea = np.abs(df[a].to_numpy(dtype=float) - actual)
    eb = np.abs(df[b].to_numpy(dtype=float) - actual)
    out = {}
    for key, d in (("hit_diff", ha - hb), ("mae_diff", ea - eb)):
        per_date = pd.Series(d, index=df.index).groupby(df["base_date"]).mean()
        mean = float(per_date.mean())
        se = float(per_date.std(ddof=1) / math.sqrt(len(per_date))) if len(per_date) > 1 else None
        out[key] = mean
        out[key + "_se"] = se
        out[key + "_t"] = (mean / se) if se else None
    return out


def evaluate(df: pd.DataFrame, models: list[str]) -> dict:
    """df: base_date, ret_pct, prev_ret_pct와 모델별 예측 컬럼. models: 평가할 예측 컬럼 이름들."""
    actual = df["ret_pct"].to_numpy(dtype=float)
    n, n_dates = len(df), df["base_date"].nunique()
    base_hits = {k: hit_flags(v, actual) for k, v in baseline_predictions(df).items()}
    base_rates = {k: float(v.mean()) if n else None for k, v in base_hits.items()}
    best_name = max(base_rates, key=lambda k: base_rates[k]) if n else None
    zero_mae = float(np.abs(actual).mean()) if n else None
    out = {"n": n, "n_dates": int(n_dates), "baselines": {**base_rates}, "best_baseline": best_name, "zero_mae": zero_mae, "models": {}}
    for m in models:
        pred = df[m].to_numpy(dtype=float)
        hits = hit_flags(pred, actual)
        diff = pd.Series(hits.astype(float) - base_hits[best_name].astype(float), index=df.index).groupby(df["base_date"]).mean()
        se = float(diff.std(ddof=1) / math.sqrt(len(diff))) if len(diff) > 1 else None
        corr = float(np.corrcoef(pred, actual)[0, 1]) if n > 2 and np.std(pred) > 0 and np.std(actual) > 0 else None
        out["models"][m] = {
            "hit_rate": float(hits.mean()), "mae": float(np.abs(pred - actual).mean()),
            "edge_vs_best_baseline": float(hits.mean() - base_rates[best_name]), "date_se": se,
            "corr": corr, "daily_rank_corr": _daily_corr(df.assign(_p=pred), "_p"),
        }
    return out


def should_activate(summary: dict, model: str, *, min_edge: float = MIN_EDGE, min_samples: int = MIN_SAMPLES) -> tuple[bool, list[str]]:
    """합격 여부와 사유. 사유는 통과든 실패든 항목마다 한 줄씩 담는다."""
    m = summary["models"][model]
    reasons, ok = [], True
    edge, best = m["edge_vs_best_baseline"], summary["best_baseline"]
    passed = edge >= min_edge
    ok &= passed
    reasons.append(f"{'통과' if passed else '미달'}: 적중률 {m['hit_rate']:.1%}, 기준선({best}) {summary['baselines'][best]:.1%} 대비 {edge * 100:+.2f}%p (필요 {min_edge * 100:.0f}%p)")
    passed = summary["n"] >= min_samples
    ok &= passed
    reasons.append(f"{'통과' if passed else '미달'}: 검증 예측 {summary['n']:,}건, 검증 날짜 {summary['n_dates']}일 (필요 {min_samples:,}건)")
    passed = m["mae"] < summary["zero_mae"]
    ok &= passed
    reasons.append(f"{'통과' if passed else '미달'}: MAE {m['mae']:.4f} vs 예측 0% 기준선 {summary['zero_mae']:.4f}")
    return bool(ok), reasons


def format_report(summary: dict, names: dict | None = None) -> str:
    names = names or {}
    lines = [f"검증 예측 {summary['n']:,}건 / 검증 날짜 {summary['n_dates']}일",
             "기준선 적중률: " + ", ".join(f"{k} {v:.2%}" for k, v in summary["baselines"].items()) + f"  (MAE 예측 0%: {summary['zero_mae']:.4f})", "",
             f"{'모델':<14}{'적중률':>8}{'기준선 대비':>12}{'날짜 오차':>10}{'MAE':>9}{'상관':>8}{'일별 순위상관':>13}"]
    f = lambda v, p=4: "-" if v is None else f"{v:.{p}f}"
    for m, r in summary["models"].items():
        edge = f"{r['edge_vs_best_baseline'] * 100:+.2f}%p"
        se = "-" if r["date_se"] is None else f"±{r['date_se'] * 100:.2f}%p"
        lines.append(f"{names.get(m, m):<14}{r['hit_rate']:>8.2%}{edge:>12}{se:>10}{r['mae']:>9.4f}{f(r['corr']):>8}{f(r['daily_rank_corr']):>13}")
    return "\n".join(lines)
