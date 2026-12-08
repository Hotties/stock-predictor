# 04. 구조와 코드 흐름

코드를 어떤 층으로 나눴고, 주요 함수가 어떻게 이어지며, 요청이 들어오면 어떤 순서로 처리되는지 정리한 문서입니다.
처음에는 코드를 쓰기 전의 설계(흐름도)로 작성했고, 마일스톤마다 실제 구현 내용으로 갱신했습니다.

> 함수 이름과 입출력은 구현 시점 기준이며, 이후 바뀐 부분은 코드가 기준입니다. 테이블 정의는 [08. 데이터베이스](08-database.md)에 있습니다.

## 1. 전체 구조

아래 다섯 층으로 나뉘고, **위 층이 아래 층을 부르는 방향으로만** 의존합니다. 그래야 고치기 쉽고 테스트하기 좋습니다.

| 층 | 폴더 | 역할 | 부르는 곳 |
| --- | --- | --- | --- |
| 화면 | `web` | 검색바, 자동완성, loading, 차트, 예측, 적중 기록 | api |
| API | `app/api` | 요청을 받고 작업을 접수·조회 | services, jobs |
| 작업 | `app/jobs` | 실행 시 갱신, 편입, 백업의 진입점, 작업 관리자, 잠금 | services |
| 서비스 | `app/services` | 거래일 계산, 지원 여부 판정, 갱신, 예측 생성, 검색, 화면용 조합 | collectors, features, model, db |
| 도구 | `app/collectors`, `features`, `model`, `db` | 데이터 수집, 점수 계산, 예측·학습, DB 읽기·쓰기 | 외부(FinanceDataReader, MariaDB) |

```mermaid
flowchart TD
    web["web (HTML + JS)"] --> api["api (FastAPI)"]
    api --> services
    jobs --> services
    api --> jobs
    services --> collectors
    services --> features
    services --> model
    services --> db
    collectors --> fdr[("FinanceDataReader")]
    db --> maria[("MariaDB")]
```

### 의존 규칙

- `features`와 `model`은 DB를 직접 읽지 않고 데이터프레임을 받아 돌려주는 **순수 함수**입니다. DB나 네트워크 없이 테스트할 수 있고, 학습과 운영이 같은 계산을 쓰게 됩니다.
- 외부 사이트 접속은 `collectors`만, DB 접속은 `db`만, 현재 시각은 `clock.py`만 맡습니다. 테스트에서 이 셋을 바꿔 끼울 수 있습니다.
- 달력과 시각 판정은 `services/calendar.py` 한 곳에서만 합니다. 거기서 라이브러리 달력과 `config/extra_holidays.csv`를 합치고, 07:00·16:30·20:10·유예 1시간이 어느 함수에 쓰이는지 파일 위 설명에 표로 적어 두었습니다(`in_final_grace` 포함). 시각 상수로 직접 판정하는 코드는 다른 곳에 두지 않습니다.

### 이름 규칙

- 파일 이름은 소문자 스네이크 케이스(`moving_average.py`).
- 함수는 동사로 시작: `fetch_`(외부에서 받기), `calc_`(점수 계산), `build_`(묶기), `upsert_`·`get_`(DB), `run_`(작업 진입점).
- 점수 컬럼과 변수는 `*_score`, 날짜는 `base_date`(기준일)와 `target_date`(대상일)로 통일.

## 2. 폴더와 파일

```
stock-predictor/
├─ README.md
├─ requirements.txt
├─ config/
│  ├─ settings.example.toml      설정 양식(상수, 호출 간격, DB 접속)
│  └─ extra_holidays.csv         달력에 없는 추가 휴장일
├─ sql/001_create_tables.sql     테이블 8개 생성
├─ scripts/
│  ├─ m0_check_sources.py        데이터 소스 사전 점검
│  ├─ m0_score_distribution.py   시드 종목 점수 분포 확인
│  ├─ m2_check.py                저장된 점수와 예측 요약(읽기 전용)
│  ├─ m4_walkforward.py          모델 변형 비교, 기준선, 합격 판정
│  └─ m4_register.py             v1 검증 후 등록·활성화
├─ app/
│  ├─ settings.py                설정 읽기(DB 비밀번호는 환경변수)
│  ├─ clock.py                   KST 현재 시각(테스트에서 고정 가능), to_naive_kst
│  ├─ db/                        models, connection, records, repo
│  ├─ collectors/                common, stock_master, prices, indexes
│  ├─ features/                  common, moving_average, market, us, volume, builder
│  ├─ model/                     predict, weights, dataset, walkforward, evaluate, register, daily_summary, score_check
│  ├─ services/                  calendar, support, onboarding, refresh, prediction, search, stock_view
│  ├─ jobs/                      run_refresh, run_onboard, run_seed, run_backup,
│  │                             context, locks, manager, prediction_hook, preflight, schedule_times
│  └─ api/main.py                FastAPI 앱(create_app, create_server_app)
├─ web/                          index.html, app.js, style.css
└─ tests/                        단위·통합 테스트(backends.py가 가짜/실제 저장소 공통 틀)
```

## 3. 모듈과 주요 함수

### collectors: 외부 데이터 수집

| 함수 | 하는 일 |
| --- | --- |
| `fetch_stock_master` | 상장 종목·ETF·상장폐지 목록을 받아 하나로 합치고 시장 값을 정리(KOSDAQ GLOBAL → KOSDAQ, KONEX 제외) |
| `fetch_daily_prices` | 수정주가 일봉을 받음. 호출 간격, 재시도(최대 3회), 호출당 60초 제한 포함 |
| `fetch_index_daily` | KOSPI, KOSDAQ, S&P500 등 지수·환율 일별 종가 |
| `call_with_retry`, `call_with_timeout`, `download`, `normalize_date_index` | 세 수집기가 함께 쓰는 재시도(호출당 60초 제한)·호출 간격·날짜 정리 |

### features: 점수 계산(순수 함수)

| 함수 | 하는 일 |
| --- | --- |
| `calc_ma_scores`, `calc_market_scores`, `calc_us_score`, `calc_volume_score` | 점수 8개를 각각 계산([03 문서](03-score-and-formula.md)) |
| `build_features` | 기준일 D의 점수 8개를 한 행으로 만듦. **기준일 이후 데이터는 잘라 냄** |
| `build_feature_frame` | 여러 기준일을 한꺼번에 계산(학습용) |
| `calc_sigma60`, `clip_score` | 공통 도우미 |

### model: 예측·학습·검증

| 함수 | 하는 일 |
| --- | --- |
| `predict` | 점수 + 가중치 + σ60 + 기준일 종가 → 예상 등락률, 상승 확률, 가격 범위, 항목별 기여도. 순수 계산 |
| `ensure_v0_model` | v0 가중치를 등록하고, 활성 모델이 없을 때만 활성화 |
| `build_panel`, `load_panel` | 과거 일봉으로 날짜별·종목별 점수와 정답 표를 만듦(예측 때와 같은 `build_features` 사용) |
| `make_folds`, `fit_ridge`, `select_alpha`, `run_walk_forward`, `fit_final` | walk-forward 학습·검증. 날짜 단위로 나눔 |
| `evaluate`, `paired_diff`, `should_activate` | 적중률·MAE·기준선, 날짜 묶음 표준오차, 짝지은 비교, 합격 판정 |
| `register_v1` | 검증, 최종 가중치 학습, 등록, 합격 시 활성화 |

### services: 조합 로직

| 함수 | 하는 일 |
| --- | --- |
| `TradingCalendar` (`is_trading_day`, `next_trading_day`, `latest_base_date`, `prediction_window`, `prediction_state`, `latest_us_session_before`, `latest_us_session_confirmed`, `start_date_for_history` 등) | 거래일·예측 구간 계산 |
| `judge_by_master`, `judge_by_prices`, `judge_supported` | 지원 여부 판정(종목 목록 기준 → 일봉 기준 2단계) |
| `sync_master`, `select_seed_codes`, `onboard_seeds`, `onboard_stock` | 종목 마스터 동기화, 시드 선정(시장별 시가총액 상위 보통주), 편입(약 870거래일 적재) |
| `refresh_indexes`, `refresh_stock` | 지수·종목 증분 적재, 수정주가 변경 감지 |
| `create_prediction` | 점수 계산 → 예측 → 저장 |
| `fill_actuals` | 대상일 종가가 확정된 예측에 실제값·적중 기록 |
| `select_prediction_to_show` | 화면에 보여 줄 예측 고르기 |
| `search_stocks`, `StockIndex` | 종목명·코드 자동완성(메모리 색인, 60초마다 갱신) |
| `get_stock_view` | 종목 정보, 상태, 일봉, 예측(기여도 포함), 적중 기록을 한 번에 모아 JSON용 dict로 |

### db: 읽기·쓰기

- 쓰기는 모두 `upsert_*`(같은 키가 있으면 덮어쓰고 없으면 넣음).
- 조회는 `get_*`(종목, 일봉, 지수, 점수, 활성 모델, 예측, 적중 기록 등).
- `delete_prices`(수정주가 변경 시), `start_run`·`finish_run`·`is_running`·`close_stale_runs`(실행 기록).

### jobs와 api

| 이름 | 종류 | 역할 |
| --- | --- | --- |
| `run_seed` | 작업 | 처음 한 번 KOSPI 상위 70 + KOSDAQ 상위 30 종목을 편입하고 학습용 기준 종목으로 표시 |
| `run_refresh` | 작업 | 백업 → 지수 → 종목 마스터(하루 한 번) → 편입 종목 일봉 → 실제값 채우기 → 예측 생성 |
| `run_onboard` | 작업 | 한 종목 편입 |
| `run_backup` | 작업 | DB 덤프(끝 표시로 완성 확인), 7일 보관 |
| `JobManager` | 클래스 | 화면이 요청한 작업을 백그라운드로 돌리고 진행 상태를 알려 줌 |
| `GET /api/health` | API | 서버 상태, 종목 수, 마지막 갱신 작업 상태 |
| `GET /api/search?q=&limit=` | API | 자동완성(상태 ready / available / unsupported) |
| `GET /api/stocks/{code}?days=` | API | 일봉(기본 250, 20~870), 예측과 기여도, 적중 기록, 예측 구간 상태. 없는 종목은 404 |
| `POST /api/stocks/{code}/load` | API | 처음 보는 종목 편입 작업 시작(202). 같은 종목 작업이 진행 중이면 그 작업을 돌려줌 |
| `GET /api/jobs/{id}` | API | 작업 상태(queued, running, done, failed, unsupported)와 화면용 문구 |

## 4. 흐름

### 4-1. 프로그램 시작 흐름

프로그램을 켤 때 지수는 바로, 종목은 백그라운드로 갱신합니다. 화면은 갱신이 끝나기를 기다리지 않습니다.

```mermaid
flowchart TD
    A[서버 시작: create_server_app] --> B{이미 실행 중인 갱신이 있나}
    B -- 예 --> Z[새로 시작하지 않고 종료]
    B -- 아니오 --> C[백업: 하루 첫 실행이면 DB 덤프]
    C --> D[지수 갱신: KOSPI, KOSDAQ, S&P500]
    D --> E[종목 마스터 갱신: 하루 한 번]
    E --> F[편입 종목마다 반복]
    F --> G[일봉 증분 적재 + 수정주가 변경 검사]
    G --> H[실제값 채우기 fill_actuals]
    H --> I{예측 가능 구간인가}
    I -- 예 --> J[점수 계산 + 예측 저장 create_prediction]
    I -- 아니오 --> K[예측은 만들지 않음]
    J --> L[실행 기록 finish_run]
    K --> L
```

대기 구간에는 일봉과 실제값만 갱신하고 예측은 새로 만들지 않습니다. 실패해도 다음 실행에서 `last_loaded_date` 다음부터 이어서 적재합니다.

### 4-2. 검색 요청 흐름

```mermaid
flowchart TD
    A[검색어 입력: 자동완성] --> B[Enter: 종목 조회 GET /api/stocks/code]
    B --> C{종목 상태}
    C -- unsupported --> U[안내 문구: 지원하지 않는 종목]
    C -- 없는 종목 --> N[404 안내]
    C -- available: 처음 보는 종목 --> D[POST /load 202 + 작업 번호]
    D --> E[1초마다 GET /api/jobs/id 폴링]
    E --> F{완료?}
    F -- 아니오 --> E
    F -- 예 --> B
    C -- ready --> G{저장된 예측이 있나}
    G -- 있음 --> R[결과 화면: 차트 + 예측 + 기여도 + 적중 기록]
    G -- 구간이 열렸는데 없음 --> D2[같은 작업으로 예측 생성] --> E
    G -- 대기 구간 --> P[직전 예측을 읽기 전용으로 표시]
```

같은 종목에 요청이 몰리면 진행 중인 작업을 재사용해서 한 번만 계산합니다.

### 4-3. 점수 계산과 예측 생성 (`create_prediction`)

1. 지금 시각의 예측 구간을 확인합니다. 구간 밖이면 `closed`로 끝납니다.
2. 종목이 지원 대상이고, 시장 지수와 미국 지수가 필요한 날짜까지 있는지 확인합니다. 모자라면 `not_ready`입니다.
3. `build_features`로 점수 8개를 계산합니다. 하나라도 계산할 수 없으면 `insufficient`입니다.
4. 활성 모델의 가중치로 `predict`를 호출하고, 점수와 예측을 저장합니다. 같은 기준일·모델이면 다시 만들지 않습니다(`exists`).
5. 비교용(shadow) v0 예측도 같은 점수로 함께 저장합니다.

결과 상태: `created`(새로 저장), `exists`(이미 있음), `closed`(대기 구간), `unsupported`(지원 대상 아님), `not_ready`(필요 데이터가 아직 없음), `insufficient`(이력이 짧아 점수 계산 불가).

화면용 예측 고르기(`select_prediction_to_show`): 현재 구간의 예측이 있으면 `current`, 구간은 열렸는데 아직 없으면 `pending`(직전 예측을 읽기 전용으로), 대기 구간이면 `previous`, 없으면 `none`입니다.

`predict`는 순수 계산이라 같은 입력이면 항상 같은 결과가 나오므로, 학습·검증 때도 같은 함수를 씁니다.

### 4-4. 학습·검증 흐름

```mermaid
flowchart TD
    A[load_panel: 일봉·지수로 학습 표 생성] --> B[make_folds: 500일 학습 / 20일 검증 / 20일씩 이동]
    B --> C[폴더마다 학습 구간 안에서 alpha 선택]
    C --> D[fit_ridge: 가중치 학습]
    D --> E[검증 구간 예측]
    E --> F[evaluate: 기준선과 비교, 날짜 단위 표준오차]
    F --> G{should_activate: 기준선 +2%p, 5000건, MAE 조건}
    G -- 통과 --> H[register_v1: 최근 500일로 최종 학습, 등록, 활성화]
    G -- 미달 --> I[지표만 model_versions에 저장, 이전 버전 유지]
```

활성화 조건을 넘지 못해도 새 버전의 지표는 `model_versions`에 남아서 나중에 버전들을 비교할 수 있습니다. 결과는 [05. 검증](05-validation.md)에 있습니다.

## 5. 설계 선택과 이유

| 고민 | 선택 | 이유 |
| --- | --- | --- |
| DB 없는 환경에서 로직을 어떻게 테스트할까 | 서비스 함수가 `db=` 인자(기본은 실제 repo)를 받고, 같은 테스트 케이스를 **메모리 가짜 저장소와 실제 repo(메모리 SQLite) 양쪽**에서 실행 | SQLAlchemy가 없는 환경에서도 로직이 검증되고, 두 구현이 같은 계약을 지키는지 함께 확인됨 |
| 같은 작업이 두 번 돌면 | 모든 쓰기는 upsert. 예측은 (종목, 기준일, 모델 버전)에 유일하고, 재저장해도 이미 채운 실제값은 덮어쓰지 않음 | 재실행·중단 후 재개가 안전하고 중복 예측이 생기지 않음(실제로 중복 0건) |
| 학습과 운영의 계산이 달라지면 | `build_features` 하나를 예측과 학습용 표 생성(`dataset.py`)이 함께 사용 | 학습 때와 서비스 때의 계산 차이(train-serving skew)를 구조적으로 막음 |
| 현재 시각에 의존하는 로직 | `now`를 함수 인자로 주입(`ctx.now_fn`). 거래일은 거래소 달력에 추가 휴장일 반영 | "토요일 03:00에 무슨 일이 일어나는가" 같은 시간 규칙을 테스트로 고정 |
| 처음 보는 종목의 적재가 오래 걸리면 | 요청을 작업으로 접수(202 + 작업 번호)하고 화면이 1초마다 상태 확인(폴링). 같은 종목의 중복 요청은 한 작업으로 합침 | 요청 하나로 끝날 때까지 기다리면 시간 초과 위험. SSE보다 구조가 단순 |
| 작업 관리자를 어떻게 테스트할까 | `JobManager`가 실행기(ThreadPoolExecutor)를 주입받고, 테스트에서는 동기 실행기를 끼움 | 스레드 타이밍에 흔들리는 테스트를 만들지 않음 |
| 한 종목이 실패하면 | 종목 단위로 오류를 격리하고 실패 목록만 기록해 나머지는 계속 | 100개 종목 갱신이 한 개 때문에 멈추지 않게 |
| 갱신이 겹쳐 두 번 돌면 | 실행 기록(`pipeline_runs`)을 선점(claim)하고 프로세스 안의 작업 잠금(`job_lock`)을 사용. 이미 돌면 종료 | 서버 시작 시 갱신과 수동 실행이 겹치는 상황 방지. **한 프로세스 기준이며 한계가 있음(아래)** |
| 학습 코드의 의존성 | 릿지를 numpy로 직접 구현(절편은 벌점 제외). scikit-learn 미사용 | 의존성을 줄이고, 정규방정식을 손으로 대조해 검증할 수 있음 |
| 모델을 바꿀 때 | `model_versions`·`model_weights`에 버전별로 저장하고 활성 모델은 하나. 비교용 v0는 함께 저장(shadow) | 코드 재배포 없이 모델을 바꾸고 되돌릴 수 있고, 같은 날짜의 실제 성적을 비교할 수 있음 |
| 화면 구성 | React 없이 순수 JS 한 파일, 해시 라우팅, Lightweight Charts | 단순한 화면에 빌드 단계를 두지 않기 위함. 한국식 캔들 색(상승 빨강, 하락 파랑), 다크 모드는 CSS 변수 |

### 오류와 동시성 처리

| 상황 | 다루는 곳 | 처리 |
| --- | --- | --- |
| 데이터 조회 실패 | `fetch_*` | 호출 사이 `sleep()`, 최대 3회 재시도. 실패하면 실행 기록에 실패로 남기고 다음 단계 진행 |
| 같은 종목 동시 요청 | `JobManager`, `stock_lock` | 같은 종목의 작업은 하나만 돌고 뒤에 온 요청은 같은 작업을 재사용 |
| 갱신 중복 실행 | `run_refresh`, `claim_run`, `job_lock` | 이미 돌면 새로 시작하지 않음 |
| 수정주가 변경 감지 | `refresh_stock` | 겹치는 최근 10일의 종가가 다르면 `delete_prices` 후 전체 재적재, 점수도 함께 지움 |
| 데이터 부족 | `judge_supported`, `build_features` | 지원 제외 또는 `insufficient`. 억지로 계산하지 않음 |
| 실행 중 종료 | `run_refresh` | 다음 실행에서 `last_loaded_date` 다음부터 이어서 적재(upsert라 안전). 6시간 넘게 `running`으로 남은 기록은 `failed`로 닫음 |
| 훅 실패 | `PredictionHook` | 훅이 예외를 내면 그 종목의 일봉 갱신까지 롤백되고 다음 실행 때 다시 받음 |

> **한계와 개선(2026-12-01)**: 작업 잠금은 프로세스 안의 `threading.Lock`이라 한 프로세스 기준입니다. 실행 기록 선점(`claim_run`)은 확인과 기록을 나누지 않고 `pipeline_runs.active_job`의 유일 제약으로 판정해, 프로세스가 둘이어도 하나만 통과합니다. 실행 중 작업은 `beat_run`으로 종목마다 `heartbeat_at`을 갱신하고, 신호가 `stale_run_minutes`(기본 15분) 넘게 끊기면 비정상 종료로 닫습니다. 작업 상태(`JobManager`)는 서버 메모리에만 있어 서버를 다시 켜면 사라집니다(실행 기록은 `pipeline_runs`에 남음).

## 6. 구현 기록

### M1. 적재와 실행 시 갱신 (2026-11-17)

- 설정(`settings.py`, 8개 구역), 시계(`clock.py`), DB 층, 수집기 3종, 달력·지원 판정·갱신·편입 서비스, 작업과 잠금을 구현했습니다.
- 계획과 달라진 점:

| 항목 | 계획 | 실제 | 이유 |
| --- | --- | --- | --- |
| 수집기 공통 파일 | 없음 | `collectors/common.py` 추가 | 세 수집기가 같은 재시도·호출 간격 코드를 씀 |
| 작업 도구 묶음 | 없음 | `jobs/context.py` 추가 | DB·달력·시각을 한 곳에 모아 테스트에서 가짜를 끼움 |
| 예측 구간 함수 | `prediction_available_at` | `prediction_window`, `prediction_state` | 구간의 시작·끝뿐 아니라 지금 열려 있는지, 마지막·다음 구간까지 알려 줌 |
| 구간 시작 규칙 | 미국 마감 후 07:00 | 07:00와 기준일 일봉 확정(20:10) 중 늦은 쪽 | 미국 휴장일에 두 구간이 겹치지 않게 함 |
| 미국 확정 세션 | 없음 | `latest_us_session_confirmed` 추가 | 진행 중인 미국 세션의 장중 값이 일봉에 섞이지 않게 함 |
| 지원 판정 | `judge_supported` 하나 | 종목 목록 기준 / 일봉 기준 2단계 | 일봉을 받기 전에 먼저 걸러 내기 위해 |
| 설정 | 상수, 호출 간격, DB | `[paths] dump_command` 추가 | MariaDB 실행 파일이 PATH에 없는 PC에서 백업하기 위해 |

- 실제 실행: 시드 선정 100·편입 100·실패 0. 갱신은 첫 실행이 약 1분, 같은 날 두 번째는 1초 안에 행 0개로 종료. 백업 파일 생성. 테스트 181개 통과.
- DB 접속: root의 Windows 인증(`auth_gssapi`)은 PyMySQL이 쓸 수 없어서 비밀번호 방식(`mysql_native_password`)의 전용 사용자 `stock`으로 접속합니다.

### M2. 점수에서 예측까지

- `features/*`가 점수 8개를 계산하고 `builder.py`가 한 행으로 모읍니다. `predict`, `ensure_v0_model`, `create_prediction`, `fill_actuals`, `PredictionHook`을 구현했습니다.
- 적중은 예상 수익률과 실제 수익률의 부호가 같으면 적중입니다(둘 다 0이면 적중).
- 수정주가로 일봉을 전부 다시 받을 때는 그 일봉으로 계산한 점수도 함께 지웁니다. 과거 점수는 학습 때 일봉에서 다시 계산합니다.
- 실제 실행: 종목 100개 완료, 실패 0. 예측 100건과 점수 100행이 저장됐고 중복 0, 빈 점수 0. 미국 점수는 전 종목 같은 값, 시장 점수는 코스피·코스닥 두 값이었습니다. 테스트 269개 통과.
- 실제값 채우기 확인(2026-11-30 16:45): 예측 210건(v0 105 + v1 105, 기준일 11/27 → 대상일 11/30)이 모두 채워졌고 중복 0건, 빈 점수 0행. 점수 한계값 비율은 최대 4.8%(ma7)로 정상.

### M3. 검색, 조회, 작업 API와 웹 화면

- `search_stocks`·`StockIndex`, `get_stock_view`, `JobManager`, `create_app`/`create_server_app`, 웹 화면(빌드 없이 동작, 차트는 CDN의 Lightweight Charts 4.2.0)을 구현했습니다.
- 화면 흐름: 검색 → 자동완성 → Enter → loading → (처음 보는 종목이면 편입 작업을 1초 간격으로 확인) → 결과(일봉·거래량 차트, 예측 구간 배너, 예측 카드, 항목별 기여도 막대, 적중 기록). 지원하지 않는 종목·없는 종목·실패는 안내 문구와 버튼으로 알림.
- 작업 규칙: 같은 종목의 load 요청이 겹치면 진행 중인 작업을 재사용합니다. 신규 상장은 편입은 해 두고 `unsupported`로 알리며, 121거래일이 되면 자동으로 지원됩니다. 오래된 완료 작업은 200개를 넘으면 지웁니다.
- 알려진 제한: 검색 결과가 같은 글자 수끼리 가나다순이라 시가총액 순으로 바꿀 여지가 있고, 차트에 이동평균선이 아직 없습니다.
- 테스트 306개 통과. 본인 PC에서 검색·종목 조회·편입 작업과 화면을 확인했습니다.

### M4. 학습과 검증

- `dataset.py`, `walkforward.py`, `evaluate.py`, `register.py`, `weights.py`(`V1_VERSION`, `SHADOW_VERSIONS`)와 스크립트 2개를 만들었습니다.
- 검증은 DB를 바꾸지 않는 스크립트(`m4_walkforward`)로, 등록은 별도 스크립트(`m4_register`)로 합니다.
- 결과와 결정은 [05. 검증](05-validation.md)에 있습니다. 전체 테스트 423개 실행(건너뜀 4개), 목록은 [09. 테스트 목록](09-test-list.md).

### 실행 방법

```
python -m app.jobs.run_seed             # 처음 한 번: 시드 100종목 편입
python -m app.jobs.run_refresh          # 갱신 후 예측 생성, 실제값 채우기
python -m app.jobs.run_onboard 005930   # 한 종목 편입
python -m app.jobs.run_backup           # DB 덤프(7일 보관)
python -m scripts.m2_check              # 저장된 점수와 예측 요약(읽기 전용)
python -m scripts.m4_walkforward        # 모델 변형 비교와 폴더별 결과
python -m scripts.m4_register           # v1 등록과 활성화
python -m uvicorn app.api.main:create_server_app --factory   # 서버(시작 시 갱신 포함)
python -m unittest discover -s tests -t . -v                 # 전체 테스트
```

## 7. 테스트 전략

- **같은 시험을 두 저장소에서**: 서비스 로직 테스트는 가짜 저장소와 실제 DB 층 두 버전에서 동일하게 실행합니다. 두 구현이 어긋날 수 있는 지점(유일 키, 실제값 보존)을 미리 잡아 줍니다.
- **누수 테스트를 일등 시민으로**: 점수 계산과 walk-forward 모두 "미래 데이터를 바꿔도 과거 결과가 같은가"를 테스트합니다.
- **수치를 손계산과 비교**: 릿지 가중치, 짝지은 차이의 평균을 작은 표로 직접 계산해 대조합니다.
- **부분 실행**: 변경한 부분만 `python -m unittest tests.파일이름`으로 돌리고, 마일스톤 끝에는 전체를 돌려 회귀를 확인합니다.
- 실제 FinanceDataReader에 접속하는 테스트는 기본으로 건너뛰고, `STOCK_NETWORK_TESTS=1`을 줘야 실행합니다.
