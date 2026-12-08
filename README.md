# stock-predictor

종목을 검색하면 일봉 차트와 **다음 거래일 예상 등락률·가격 범위·오를 확률**을 보여 주는 웹사이트입니다.
예측은 매번 DB에 기록하고 실제값이 나오면 채워서, 모델이 실제로 맞는지 계속 검증합니다.

> 투자 조언이나 수익 보장이 아닙니다. 예측 정확도를 정직하게 재는 연습용 프로젝트이며, 현재 모델은 **방향 참고용**입니다(아래 [한계](#한계) 참고).

## 한눈에 보기

| 항목 | 내용 |
| --- | --- |
| 예측 대상 | 다음 거래일 등락률(%) |
| 현재 활성 모델 | `v1-us`: 간밤 미국 증시(S&P500) 점수 하나만 사용하는 ridge 회귀 |
| 비교용 모델 | `v0`: 직관으로 정한 8개 점수 수식 (shadow로 함께 저장, 화면에는 안 보임) |
| 검증 방식 | 날짜 단위 walk-forward (500일 학습 / 20일 검증 / 20일씩 이동, 13개 구간) |
| 방향 적중률 | 56.0% (항상 "오른다"고 찍는 기준선 48.1%, 예측 26,372건) |
| 종목 구분 | 못 함 (일별 종목 순위 상관 약 0.01, 모든 종목 예상 등락률이 같음) |
| 테스트 | 419개 실행, 4개 건너뜀 (목록: [docs/09](docs/09-test-list.md)) |

## 기술 스택

Python · FastAPI · MariaDB · SQLAlchemy · pandas · numpy · FinanceDataReader · exchange_calendars · Lightweight Charts · 순수 JavaScript

## 동작 흐름

```
검색 → (처음 보는 종목이면) 적재 작업 접수 202 → 1초마다 상태 확인 → 일봉 차트 + 예측 카드
```

1. 일봉·지수(KOSPI/KOSDAQ, S&P500)를 수집해 DB에 저장합니다.
2. 점수 8개를 계산합니다. 모두 "움직임 ÷ 변동성"으로 −1~1 범위에 맞춥니다.
   `us`, `market`, `market5`, `ma7`, `ma14`, `ma30`, `ma120`, `volume`
3. 예상 등락률 = Σ(가중치 × 점수) + 절편. 이어서 예상 가격, 가격 범위(± 60일 변동성), 오를 확률을 계산합니다.
4. 목표일 종가가 나오면 실제값을 채우고 모델 버전별 적중 여부를 비교합니다.

예측 시점 규칙: 미국 장 마감(한국 07:00)과 기준일 일봉 확정(20:10) 중 늦은 시각 이후 ~ 목표일 장 마감(16:30)까지의 정보만 사용합니다.
토요일 07:00 ~ 월요일 16:30 구간은 월요일을 목표일로 삼습니다.

## 폴더 구성

```
app/
  collectors/   외부 데이터 수집 (FinanceDataReader를 이 층에서만 호출)
  features/     점수 계산 (DB를 모르는 순수 함수)
  model/        예측식, 학습 데이터, walk-forward, 평가, 모델 등록
  db/           테이블 정의, 읽기·쓰기(repo). 쓰기는 모두 upsert
  services/     갱신, 지원 판정, 예측 생성, 실제값 채우기, 검색, 화면용 조합
  jobs/         실행 진입점(run_seed, run_refresh, ...), 작업 관리자, 잠금
  api/          FastAPI 앱
web/            index.html, app.js, style.css
scripts/        M0 점검, M2 점검(m2_check), M4 검증·등록(m4_walkforward, m4_register)
sql/            테이블 생성 SQL
tests/          단위·통합 테스트
docs/           설계·검증 문서, 수식 설명 페이지
```

설계 원칙

- 점수 계산(`build_features`) 하나를 학습과 서비스가 같이 호출합니다 (train-serving skew 방지).
- 서비스 함수는 `db=` 인자를 받아 가짜 저장소와 실제 repo(메모리 SQLite)에서 같은 테스트를 실행합니다.
- 같은 작업을 두 번 돌려도 결과가 같습니다. 예측은 (종목, 기준일, 모델 버전)에 하나이고, 이미 채운 실제값은 덮어쓰지 않습니다.
- 한 종목이 실패해도 나머지는 계속하고, 실패 목록을 실행 기록(`pipeline_runs`)에 남깁니다.
- 수정주가(분할·병합)는 최근 10일을 겹쳐 받아 비교해 감지하고, 어긋나면 일봉을 다시 받고 점수를 지웁니다.

## 설치

Python 3.12 이상과 MariaDB가 필요합니다.

```
pip install -r requirements.txt
cp config/settings.example.toml config/settings.toml   # 필요하면 값 수정 (Windows는 copy)
```

DB 비밀번호는 파일에 쓰지 않고 환경변수로 넘깁니다.

```
export STOCK_DB_PASSWORD=...          # Windows PowerShell: $env:STOCK_DB_PASSWORD="..."
mysql -u <user> -p <db> < sql/001_create_tables.sql
```

## 실행

프로젝트 폴더에서 실행합니다.

```
python -m app.jobs.run_seed        # 처음 한 번: 시드 100종목(KOSPI 70 + KOSDAQ 30, 시가총액 상위 보통주) 편입 (수 분)
python -m uvicorn app.api.main:create_server_app --factory
```

브라우저에서 http://127.0.0.1:8000 으로 접속합니다. 서버를 켤 때 백업 → 지수 → 종목 마스터 → 일봉 갱신을 한 번 돌립니다.
갱신 없이 켜려면 `create_server_app` 대신 `create_app`을 씁니다.

그 밖의 작업

```
python -m app.jobs.run_refresh           # 갱신 + 예측 생성 + 실제값 채우기 (시작 전 사전 점검: 비밀번호 환경변수, DB 연결. 문제가 있으면 이유를 출력하고 종료 코드 2)
python -m app.jobs.run_onboard 005930    # 한 종목 편입
python -m app.jobs.run_backup            # DB 덤프 (mariadb-dump 또는 mysqldump 필요, 끝까지 만들어졌는지 확인)
python -m app.jobs.schedule_times        # 작업 스케줄러에 등록할 아침·저녁 시각 (설정에서 계산)
python -m scripts.m2_check               # 예측 점검 (모델 버전별 분포, 날짜 단위 적중 비교. 확정 전 종가가 섞인 기준일은 기본 제외, --include-all로 포함)
```

## 모델 검증과 등록

```
python -m scripts.m4_walkforward         # 모델 변형 비교, 기준선, 합격 판정 리포트 (reports/ 에 저장)
python -m scripts.m4_register            # 합격하면 v1-us 등록·활성화 (--no-activate 로 등록만)
```

합격 기준: 최고 기준선보다 적중률 +2%p 이상, 예측 5,000건 이상, 오차(MAE)가 0 예측 기준선보다 작을 것.
적중률이 60% 이상이면 데이터 누수를 의심합니다.

## 테스트

```
python -m unittest discover -s tests -t . -v
```

외부 접속은 없고, DB 테스트는 메모리 SQLite를 씁니다. SQLAlchemy가 없으면 DB 테스트는 건너뜁니다.
실제 FinanceDataReader에 접속하는 테스트는 기본으로 건너뛰며, 확인하려면
`STOCK_NETWORK_TESTS=1` 환경변수를 주고 `python -m unittest tests.test_collectors -v`를 실행합니다.
일부 파일만 돌릴 때는 `python -m unittest tests.test_walkforward -v`처럼 씁니다.

## 한계

- 방향 적중률은 약 56%이고 구간별로 47.5%~63.3%로 들쭉날쭉합니다. 마지막 세 구간은 52.8% 이하였습니다.
- 유효한 점수가 미국 증시 하나뿐이라 **모든 종목의 예상 등락률이 같습니다.** 어느 종목이 더 오를지는 구분하지 못합니다.
- 오를 확률은 정규분포 가정에 따른 근사치이며 보정하지 않았습니다.
- 시드 종목이 오늘 기준 시가총액 상위라 선택 편향이 있고, 상장폐지 종목은 포함하지 않아 생존 편향이 있습니다.
- 수수료·슬리피지를 반영하지 않았고, 매매 전략이 아닙니다.
- 같은 작업의 중복 실행은 DB 제약(`pipeline_runs.active_job` 유일 키)으로 막으므로 프로세스가 여러 개여도 유효합니다. 다만 프로세스 안의 작업 잠금(`threading.Lock`)은 한 프로세스 기준입니다. 실행 중 작업은 종목마다 생존 신호(하트비트)를 쓰고, 신호가 15분(`stale_run_minutes`) 넘게 끊기면 비정상 종료로 보고 다음 실행을 허용합니다. 오래 걸리는 단계(종목 목록 받기 등)가 15분을 넘으면 살아 있는 작업을 죽었다고 오판할 수 있습니다.
- 갱신은 Windows 작업 스케줄러가 평일 07:10, 20:15와 로그인 3분 뒤에 실행합니다(`scripts/schedule_refresh.ps1`로 등록. 07:10은 `prediction_open_time`+10분, 20:15는 `data_final_time`+5분으로 설정에서 계산). PC가 꺼져 있던 시간대의 **예측은 만들 수 없고**(예측 구간은 당일 07:00~16:30), 일봉과 실제값만 다음에 켤 때 따라잡습니다.
- 데이터는 비공식 라이브러리(FinanceDataReader)에 의존하며 일봉 기준입니다. 외부 호출 하나는 60초(`call_timeout_seconds`) 안에 끝나지 않으면 실패로 보고 재시도합니다. 멈춘 호출은 강제로 끝낼 수 없어 보조 스레드가 남지만 작업은 다음 종목으로 넘어갑니다.

## 로드맵

- [x] M0 데이터 원천·점수 분포 점검
- [x] M1 수집·저장
- [x] M2 점수 계산, 예측 생성
- [x] M3 API와 화면
- [x] M4 walk-forward 검증, v1-us 등록
- [x] M2 마무리: 실제값 채우기를 실제 데이터로 확인 (2026-11-30, 예측 210건 모두 채움, 중복 0건)
- [ ] v0/v1 실전 비교: 시장이 내린 날이 포함될 만큼 며칠 쌓인 뒤
- [ ] 종목 순위 검증 (초과수익률 목표, 순위 지표, 새 점수 후보)
- [ ] 오를 확률 보정(로지스틱)
- [ ] M5 뉴스·공시 연동

## 문서

설계·검증 문서는 [docs/](docs/README.md)에 모았습니다.

- [01. 개요와 설계](docs/01-overview-and-design.md)
- [02. 설계 결정 기록](docs/02-design-decisions.md)
- [03. 점수와 예측 수식](docs/03-score-and-formula.md) (그림 있는 화면판: [예측 수식 풀이](https://hotties.github.io/stock-predictor/formula_explainer.html))
- [04. 구조와 코드 흐름](docs/04-architecture-and-code-flow.md)
- [05. 검증과 결과](docs/05-validation.md)
- [06. 운영, 한계, 로드맵](docs/06-operations-and-limits.md)
- [07. 시행착오와 배운 점](docs/07-lessons-learned.md)
- [08. 데이터베이스](docs/08-database.md)
- [09. 테스트 목록](docs/09-test-list.md) (무엇을 어떻게 확인했는지, 확인하지 못한 것)
