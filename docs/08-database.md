# 08. 데이터베이스 (부록)

MariaDB 테이블 8개의 역할과 컬럼 정의를 정리한 부록입니다.
테이블 생성문은 [`sql/001_create_tables.sql`](../sql/001_create_tables.sql)에 있고(컬럼마다 COMMENT가 달려 있어 `SHOW FULL COLUMNS FROM 테이블명;`으로도 볼 수 있습니다), 이 문서는 읽기 쉬운 설명입니다.

## 1. 테이블 한눈에 보기

| 테이블 | 한 줄 설명 | 키 |
| --- | --- | --- |
| `stocks` | 종목 마스터(코드, 회사명, 시장, 지원·편입·시드 상태). 자동완성의 검색 대상 | `code` |
| `prices_daily` | 종목별 일봉(수정주가)과 거래량 | `code` + `trade_date` |
| `index_daily` | KOSPI, KOSDAQ, 미국 지수, 환율의 일별 종가와 등락률 | `symbol` + `trade_date` |
| `features_daily` | 기준일별 항목 점수(-1~+1). 재학습 때 다시 계산하지 않도록 저장 | `code` + `base_date` |
| `model_versions` | 모델 버전, 방식, 학습 구간, 검증 지표 | `version` |
| `model_weights` | 버전별 항목 가중치 | `version` + `component` |
| `predictions` | 예측값, 실제값, 적중 여부. 적중 기록 화면의 원천 | `code` + `base_date` + `version`(유일) |
| `pipeline_runs` | 배치·학습 작업의 실행 기록 | `id` |

```mermaid
erDiagram
    stocks ||--o{ prices_daily : "code"
    stocks ||--o{ features_daily : "code"
    stocks ||--o{ predictions : "code"
    model_versions ||--o{ model_weights : "version"
    model_versions ||--o{ predictions : "version"
```

## 2. 설계 메모

- 이동평균은 따로 저장하지 않고 `prices_daily`에서 계산합니다. 저장하는 것은 점수뿐입니다.
- 거래일 달력은 `index_daily`의 날짜가 아니라 거래소 달력 라이브러리(한국·미국)를 씁니다. 별도 달력 테이블은 없습니다.
- 수정주가는 액면분할이나 배당이 생기면 과거 값이 바뀝니다. 해당 종목의 `prices_daily`를 통째로 다시 적재합니다.
- 백테스트(walk-forward)도 같은 `features_daily`와 `predictions` 구조를 쓰고 `version`으로 구분합니다.
- 자동완성은 `stocks.name`과 코드의 앞부분 일치로 조회하고, 지원 대상(`is_active = 1`)만 보여 줍니다.
- 적중 기록 화면은 `predictions`에서 `actual_close`가 채워진 최근 30건을 `target_date` 내림차순으로 읽습니다.
- 일일 갱신은 `is_tracked = 1`이고 `is_active = 1`인 종목만 대상으로 합니다.
- 뉴스 단계(M5)에서 `news`, `news_scores` 테이블과 `features_daily.news_score` 컬럼을 추가할 예정입니다.
- 모든 쓰기는 UPSERT(`INSERT ... ON DUPLICATE KEY UPDATE`)라서 같은 작업을 다시 돌려도 결과가 같습니다.

## 3. 컬럼 정의

### stocks: 종목 마스터

검색 자동완성의 대상이자 모든 테이블의 기준입니다. 상장 종목 목록을 FinanceDataReader에서 받아 하루 한 번 갱신합니다.

| 컬럼 | 의미 | 규칙·예시 |
| --- | --- | --- |
| `code` | 종목코드 | 6자리 문자열. 앞자리 0이 있어 숫자형으로 저장하지 않음(예: 005930) |
| `name` | 회사명 | 자동완성 검색용 인덱스(예: 삼성전자) |
| `market` | 소속 시장 | KOSPI 또는 KOSDAQ. 어떤 지수를 점수에 쓸지 결정. 원천 값 KOSDAQ GLOBAL은 KOSDAQ으로 합침 |
| `is_active` | 지원 대상 여부 | 1 = 지원, 0 = 제외(신규상장·거래정지·상장폐지·우선주·ETF 등). 0이면 자동완성에서 빠짐 |
| `is_tracked` | 편입 여부 | 검색되어 적재가 끝났거나 학습용 기준 종목이면 1. 1인 종목만 실행 시 갱신 대상 |
| `is_seed` | 학습용 기준 종목 여부 | 1 = 처음에 미리 편입한 시드 100종목(KOSPI 70 + KOSDAQ 30). 학습은 이 종목들로 하고 가중치는 전 종목에 공통으로 씀 |
| `last_loaded_date` | 마지막 적재일 | 일봉을 마지막으로 받은 거래일. 증분 적재의 시작점 |
| `updated_at` | 마지막 갱신 시각 | 자동 기록 |

### prices_daily: 종목 일봉

예측의 원재료입니다. 수정주가 기준이며 종목당 하루 한 행입니다.

| 컬럼 | 의미 | 규칙·예시 |
| --- | --- | --- |
| `code` | 종목코드 | `stocks.code` 참조 |
| `trade_date` | 거래일 | 휴장일은 행이 없음 |
| `open`, `high`, `low` | 시가, 고가, 저가 | 원 단위, 수정주가 |
| `close` | 종가 | 이동평균과 등락률 계산의 기준 |
| `volume` | 거래량 | 주 단위 |
| `change_pct` | 전일 대비 등락률(%) | (close ÷ 전 거래일 close − 1) × 100. 적재할 때 계산해 저장 |

### index_daily: 지수·환율 일별 데이터

시장 지수와 해외 지표를 한 테이블에 담습니다.

| 컬럼 | 의미 | 규칙·예시 |
| --- | --- | --- |
| `symbol` | 지표 이름 | KOSPI, KOSDAQ, US500(S&P500), IXIC(나스닥), USDKRW(원/달러) |
| `trade_date` | 해당 시장의 거래일 | 미국 지표는 미국 현지 날짜 기준 |
| `close` | 종가 | 환율은 마감 환율 |
| `change_pct` | 전일 대비 등락률(%) | market_score, us_score 계산에 사용 |

### features_daily: 기준일별 항목 점수

모델의 입력값입니다. 점수를 저장해 두면 가중치를 다시 학습할 때 원본에서 재계산하지 않아도 됩니다. 모든 점수는 -1에서 +1 사이이고, 식은 [03 문서](03-score-and-formula.md)에 있습니다.

| 컬럼 | 의미 | 비고 |
| --- | --- | --- |
| `code` | 종목코드 | `stocks.code` 참조 |
| `base_date` | 기준일 | 마지막 확정 종가일. 이 날 장 마감까지의 정보만 사용 |
| `target_date` | 예측 대상일 | base_date 다음 거래일 |
| `ma7_score`, `ma14_score`, `ma30_score`, `ma120_score` | N일 이평선 점수 | 이격도를 σ60 × √N × 1.5로 나눠 -1~+1로 자름 |
| `market_score` | 시장 지수 당일 점수 | 종목 시장 지수의 기준일 등락률 ÷ σ60 ÷ 2.7 |
| `market5_score` | 시장 지수 5일 점수 | 5일 누적 수익률 ÷ (σ60 × √5) ÷ 2.7 |
| `us_score` | 미국 증시 점수 | T보다 앞선 가장 최근 미국 거래일의 S&P500 등락률 ÷ σ60 ÷ 2.5 |
| `volume_score` | 거래량 점수 | 방향 부호 × ln(거래량 ÷ 20일 평균) ÷ ln 4 |

### model_versions: 모델 버전

가중치를 바꿀 때마다 새 버전을 만들어, 어떤 예측이 어떤 모델에서 나왔는지 추적합니다.

| 컬럼 | 의미 | 규칙·예시 |
| --- | --- | --- |
| `version` | 버전 이름 | 예: `v0-formula`, `v1-us` |
| `method` | 가중치를 정한 방식 | formula(수식), ridge, logistic |
| `train_start`, `train_end` | 학습 구간의 시작과 끝 | 기본 500거래일 |
| `n_days` | 학습에 쓴 거래일 수 | 기본값 500 |
| `direction_acc` | 방향 적중률 | walk-forward 검증 결과. 0.54면 54% |
| `baseline_acc` | 기준선 적중률 | direction_acc가 이보다 높아야 의미가 있음 |
| `mae` | 평균 절대 오차(%p) | 예측과 실제 등락률 차이의 평균 |
| `is_active` | 서비스 사용 여부 | 1인 버전이 화면 예측에 쓰임. 하나만 1로 유지(`active_slot` 유일 제약으로 DB가 보장) |
| `active_slot` | 활성 표시용 열 | 활성이면 1, 아니면 NULL. UNIQUE라서 활성 모델이 둘이 될 수 없음. `is_active`와 항상 일치(CHECK) |
| `created_at` | 생성 시각 | 자동 기록 |

### model_weights: 버전별 가중치

한 버전에 항목 수만큼 행이 생깁니다. 예측값은 점수와 가중치를 곱해 더한 값입니다.

| 컬럼 | 의미 | 규칙·예시 |
| --- | --- | --- |
| `version` | 모델 버전 | `model_versions.version` 참조 |
| `component` | 항목 이름 | ma7, ma14, ma30, ma120, market, market5, us, volume, intercept(절편) |
| `weight` | 가중치 | 점수 1.0당 반영되는 등락률(%p). 음수도 가능 |

### predictions: 예측과 실제 결과

화면의 예측 결과와 과거 적중 기록이 모두 여기서 나옵니다. 예측 시점에 앞쪽 컬럼을 채우고, 대상일 종가가 확정되면 뒤쪽 컬럼을 채웁니다. 같은 (종목, 기준일, 모델 버전)에는 예측이 하나뿐입니다.

| 컬럼 | 의미 | 규칙·예시 |
| --- | --- | --- |
| `id` | 예측 번호 | 자동 증가 |
| `code` | 종목코드 | `stocks.code` 참조 |
| `base_date` | 기준일 | 마지막 확정 종가일 |
| `target_date` | 예측 대상일 | 다음 거래일 |
| `version` | 사용한 모델 버전 | `model_versions.version` 참조 |
| `base_close` | 기준일 종가 | 예측 가격 범위 계산의 출발점 |
| `pred_return_pct` | 예상 등락률(%) | 절편 + Σ(가중치 × 점수) |
| `up_prob` | 상승 확률 | 0~1. 현재는 정규분포 근사 |
| `price_low`, `price_high` | 예상 가격 범위 | base_close × (1 + 예상 등락률 ÷ 100 ± σ60) |
| `actual_close` | 대상일 실제 종가 | 확정 전에는 NULL |
| `actual_return_pct` | 실제 등락률(%) | (actual_close ÷ base_close − 1) × 100 |
| `hit` | 방향 적중 여부 | 예상과 실제 등락률의 부호가 같으면 1, 다르면 0. 확정 전에는 NULL |
| `created_at` | 예측 생성 시각 | 자동 기록 |

### pipeline_runs: 실행 기록

"어제 갱신이 돌았나"를 한 번에 확인하기 위한 테이블입니다.

| 컬럼 | 의미 | 규칙·예시 |
| --- | --- | --- |
| `id` | 실행 번호 | 자동 증가 |
| `job` | 작업 이름 | `refresh`, `master`, `seed`, `onboard:종목코드` |
| `started_at`, `finished_at` | 시작·종료 시각 | 실행 중이면 finished_at은 NULL |
| `status` | 상태 | running, success, failed |
| `processed_rows` | 처리 건수 | 적재·계산한 행 수 |
| `message` | 오류 메시지 | 실패 원인, 실패 종목 목록 |
