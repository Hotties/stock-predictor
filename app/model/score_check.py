"""점수 8개가 쓸만한지 점검한다(DB를 모르는 순수 pandas 함수).

정산된 예측의 실제 수익률(다음 거래일)과 기준일의 점수를 짝지어 점수마다 두 가지를 본다.
 - 종목 간 순위 능력(IC): 같은 날 종목들 사이에서 점수 순위와 실제 수익률 순위의 상관(스피어만)을 날짜마다 구해 평균.
   "어느 종목이 더 오를까"에 답하는 능력이다. 0이면 순위 정보가 없다.
 - 방향 일치율: 점수의 부호와 실제 등락 방향이 같은 비율.
같은 날 모든 종목이 같은 값인 점수(미국·시장)는 순위를 못 매기므로 IC는 비워 두고, 날짜 단위 상관과 방향만 본다.
날짜가 몇 개 안 될 때의 숫자는 우연일 수 있으니 날짜 수를 반드시 같이 보여 준다.
"""
from __future__ import annotations

from typing import Iterable

import numpy as np
import pandas as pd

MIN_STOCKS_PER_DAY = 10       # 하루 종목이 이보다 적으면 순위 상관을 구하지 않는다
LIMIT = 0.999                 # 점수가 한계값(±1)에 붙었다고 보는 기준


def _rank_corr(a: pd.Series, b: pd.Series) -> float:
    if a.nunique() < 2 or b.nunique() < 2:
        return float("nan")
    return float(a.rank().corr(b.rank()))


def score_diagnostics(feats: pd.DataFrame, preds: pd.DataFrame, columns: Iterable[str], exclude_base: Iterable[str] = ()) -> pd.DataFrame:
    """점수별 진단 표. 행=점수, 열=날짜 수, 순위 상관(IC) 평균, IC가 양수인 날 비율, 방향 일치율, 한계값 비율, 같은 날 점수 표준편차."""
    columns = list(columns)
    excluded = {str(d) for d in exclude_base}
    actual = (preds[preds["actual_return_pct"].notna()]
              .drop_duplicates(["code", "base_date"])[["code", "base_date", "actual_return_pct"]])
    df = feats.merge(actual, on=["code", "base_date"], how="inner")
    df = df[~df["base_date"].astype(str).isin(excluded)].copy()
    df["actual_return_pct"] = df["actual_return_pct"].astype(float)
    cols = ["점수", "날짜수", "순위상관(IC)", "IC>0 날짜비율", "방향 일치율", "한계값 비율", "같은날 표준편차"]
    if df.empty:
        return pd.DataFrame(columns=cols)

    out = []
    for c in columns:
        d = df[["base_date", "code", c, "actual_return_pct"]].dropna(subset=[c]).copy()
        d[c] = d[c].astype(float)
        ics, stds = [], []
        for _, g in d.groupby("base_date"):
            stds.append(float(g[c].std(ddof=0)))
            if len(g) >= MIN_STOCKS_PER_DAY:
                ics.append(_rank_corr(g[c], g["actual_return_pct"]))
        ics = [x for x in ics if not np.isnan(x)]
        nz = d[(d[c] != 0) & (d["actual_return_pct"] != 0)]
        out.append({
            "점수": c,
            "날짜수": int(d["base_date"].nunique()),
            "순위상관(IC)": float(np.mean(ics)) if ics else float("nan"),
            "IC>0 날짜비율": float(np.mean([x > 0 for x in ics])) if ics else float("nan"),
            "방향 일치율": float((np.sign(nz[c]) == np.sign(nz["actual_return_pct"])).mean()) if len(nz) else float("nan"),
            "한계값 비율": float((d[c].abs() >= LIMIT).mean()),
            "같은날 표준편차": float(np.mean(stds)) if stds else float("nan"),
        })
    return pd.DataFrame(out, columns=cols)


def date_level_check(feats: pd.DataFrame, preds: pd.DataFrame, columns: Iterable[str], exclude_base: Iterable[str] = ()) -> pd.DataFrame:
    """날짜 단위 점검: 날짜별 점수 평균과 그날 종목 평균 수익률의 방향 일치. 미국·시장 점수처럼 같은 날 값이 같은 점수용."""
    excluded = {str(d) for d in exclude_base}
    actual = (preds[preds["actual_return_pct"].notna()]
              .drop_duplicates(["code", "base_date"])[["code", "base_date", "actual_return_pct"]])
    df = feats.merge(actual, on=["code", "base_date"], how="inner")
    df = df[~df["base_date"].astype(str).isin(excluded)]
    df = df.assign(actual_return_pct=df["actual_return_pct"].astype(float))
    cols = ["점수", "날짜수", "날짜 단위 방향 일치율", "날짜 단위 상관"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    rows = []
    for c in columns:
        g = df.assign(**{c: df[c].astype(float)}).groupby("base_date").agg(s=(c, "mean"), r=("actual_return_pct", "mean")).dropna()
        n = len(g)
        nz = g[(g["s"] != 0) & (g["r"] != 0)]
        rows.append({
            "점수": c, "날짜수": n,
            "날짜 단위 방향 일치율": float((np.sign(nz["s"]) == np.sign(nz["r"])).mean()) if len(nz) else float("nan"),
            "날짜 단위 상관": float(g["s"].corr(g["r"])) if n >= 3 and g["s"].nunique() > 1 else float("nan"),
        })
    return pd.DataFrame(rows, columns=cols)
