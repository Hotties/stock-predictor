# 03. pandas와 numpy

점수 계산과 학습 코드를 읽는 데 필요한 도구를 정리합니다. 예시는 모두 `app/features`, `app/model`에서 가져왔습니다.

## 기본 자료형

| 이름 | 무엇 | 이 프로젝트의 예 |
| --- | --- | --- |
| `Series` | 값 한 열 + 인덱스(이름표) | 종가 `prices["close"]` |
| `DataFrame` | 여러 열의 표 | 일봉 표, 점수 표 |
| `DatetimeIndex` | 날짜 인덱스 | 거래일이 행 이름 |
| `ndarray` | 인덱스 없는 숫자 배열 | 학습에 넣는 X, y |

pandas는 **인덱스를 기준으로 맞춰서 계산**합니다. 두 Series를 더하면 같은 날짜끼리 더해지고, 한쪽에만 있는 날짜는 NaN이 됩니다.

## 이동 계산(rolling, shift, pct_change)

```python
r = close.pct_change()              # (오늘 − 어제) / 어제. 첫 행은 NaN
sigma = r.rolling(60).std()         # 최근 60행의 표준편차. 앞 59행은 NaN
ma = close.rolling(7).mean()        # 7일 이동평균
gap = (close - ma) / ma             # 이격도
```

- `rolling(n)`은 "그 행을 포함해 과거 n행"만 봅니다. **미래를 보지 않아서** 데이터 누수를 막는 핵심 도구입니다.
- 앞쪽 n−1행은 데이터가 모자라 NaN입니다. 120일 이평선 점수가 다른 점수보다 행이 적은 이유입니다.
- `shift(1)`은 한 칸 뒤로 미룹니다("어제 값"). `shift(-1)`은 미래 값을 끌어오므로 **정답(다음날 등락률)을 만들 때만** 쓰고 입력에는 쓰면 안 됩니다.

## clip과 무한대 처리

```python
raw.replace([np.inf, -np.inf], np.nan).clip(-1.0, 1.0)     # features/common.py의 finalize
```

- 변동성이 0이면 0으로 나눠 `inf`가 생깁니다. 먼저 NaN으로 바꾼 뒤 자릅니다. `clip`만 쓰면 `inf`가 ±1로 잘려 "아주 강한 신호"로 둔갑합니다.

## 인덱스 맞추기: reindex와 join

```python
frame = calc_ma_scores(close, params)
frame = frame.join(calc_market_scores(market_close, params).reindex(close.index))
frame = frame.reindex(base)       # base 날짜들만 남기고, 없는 날짜는 NaN 행으로 채움
```

- `reindex(새 인덱스)`: 인덱스를 새 목록에 맞춥니다. 없는 것은 NaN.
- `join`: 인덱스가 같은 행끼리 열을 옆으로 붙입니다.

## merge_asof: "가장 가까운 과거"를 붙이기

**문제**: 한국 거래일에 미국 지수를 붙이려는데 날짜가 서로 다릅니다(휴장일, 주말, 시차).
**해결**: `merge_asof`는 날짜가 정확히 같지 않아도 "그 날짜 이전 중 가장 가까운 행"을 붙입니다.

```python
# app/features/us.py
merged = pd.merge_asof(left, right, left_on="T", right_on="U", allow_exact_matches=False)
```

- `left`는 한국 대상일 T, `right`는 미국 거래일 U입니다. 기본 방향이 "backward"(과거 쪽)입니다.
- `allow_exact_matches=False`는 **U < T**(같은 날 제외)를 뜻합니다. 대상일 당일의 미국 값은 아직 모르는 값이므로 쓰면 안 됩니다.
- 결과: 월요일 T에는 금요일 미국 종가가, 미국 휴장 뒤에는 그 전 세션이 붙습니다.

**헷갈리기 쉬운 점**: 두 표를 **날짜 오름차순으로 정렬**해야 합니다(`sort_values`). 정렬이 안 되어 있으면 오류가 납니다.

## 걸러 내기(불리언 인덱싱)

```python
prices = prices.loc[prices.index <= d]          # 기준일 이후 행 제거
us_close = us_close.loc[us_close.index < t]     # 대상일보다 앞선 세션만
train[train["base_date"] < cut]                 # 조건에 맞는 행만
```

## groupby와 집계

```python
per_date = pd.Series(d, index=df.index).groupby(df["base_date"]).mean()   # 날짜별 평균
df.groupby("base_date")                                                    # 날짜별로 묶어 반복
panel["base_date"].unique(), g[col].nunique()                              # 고유값 목록 / 개수
```

- 같은 날 종목들을 하나로 묶어 날짜 단위 평균을 내면 **날짜가 표본 단위**가 됩니다([04 노트](04-statistics-and-ml.md)의 날짜 단위 표준오차).
- `g[col].rank().corr(g["ret_pct"].rank())`는 순위끼리의 상관(스피어만)입니다.

## numpy: 행렬 계산

```python
# app/model/walkforward.py
Xc = X - xm                                                 # 열마다 평균을 뺌(브로드캐스팅)
w = np.linalg.solve(Xc.T @ Xc + alpha * np.eye(k), Xc.T @ (y - ym))
```

| 표기 | 뜻 |
| --- | --- |
| `A @ B` | 행렬 곱 |
| `A.T` | 전치(행·열 뒤집기) |
| `np.eye(k)` | k×k 단위행렬 |
| `np.linalg.solve(A, b)` | 연립방정식 `A·w = b`의 해 w. `inverse(A) @ b`보다 안정적이고 빠름 |
| `X.mean(axis=0)` | 열 방향 평균(행들을 가로질러). `axis=1`이면 행 방향 |
| `X - xm` | **브로드캐스팅**: 모양이 다르면 `xm`을 행마다 되풀이해 뺌 |

## 흔한 함정

- **`std`의 기본값이 다릅니다.** pandas `Series.std()`는 표본 표준편차(`ddof=1`), numpy `np.std()`는 모집단 표준편차(`ddof=0`)가 기본입니다. 코드에서는 `std(ddof=1)`처럼 명시했습니다.
- **날짜 형식이 섞입니다.** `datetime.date`, `pd.Timestamp`, `np.datetime64`는 서로 다른 형입니다. 경계에서는 `pd.Timestamp(x).date()`, `pd.to_datetime(x)`로 맞춥니다.
- **NaN은 연산에 전염됩니다.** NaN이 하나라도 있으면 합·곱 결과도 NaN입니다. `mean()`은 NaN을 건너뛰지만 `np.mean`은 아닙니다.
- **원본이 바뀌는지 확인하세요.** `df.loc[...] = ...`는 원본을 바꿉니다. 필요하면 `.copy()`를 씁니다.
- **반복문보다 벡터 연산**: 행마다 `for`로 도는 것보다 `rolling`, `groupby`처럼 열 전체를 한 번에 계산하는 편이 훨씬 빠르고 짧습니다.

## 앞으로 배울 것

- 새 점수(베타 × 미국, 단기 반전, 변동성)를 만들 때 쓸 `rolling().cov()`, `rolling().corr()`
- 큰 데이터에서 메모리와 속도(자료형 줄이기, 청크 처리)

## 기록

| 날짜 | 추가한 내용 |
| --- | --- |
| 2026-11-30 | 처음 작성: 기본 자료형, rolling/shift, clip/inf, reindex/join, merge_asof, 걸러 내기, groupby, numpy 행렬, 함정 |
