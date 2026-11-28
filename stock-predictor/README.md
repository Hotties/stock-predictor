# stock-predictor

주식 다음 거래일 등락률 예측 웹사이트. 설계는 「주식 가격 예측 웹사이트 – 설계 문서」, 코드 구성은 「코드 흐름도」를 따른다.

## 현재 단계: M2 진행 중 (M1 완료)

| 단계 | 내용 | 상태 |
| --- | --- | --- |
| 1 | 설정, KST 시각, DB 연결·모델·읽기쓰기 | 완료 (사용자 PC에서 테스트 21개 통과) |
| 2 | 달력(`services/calendar.py`) | 작성 완료 (실제 라이브러리 테스트는 사용자 PC에서 확인 필요) |
| 3 | 수집기(`collectors/*`) | 완료 (실제 접속 테스트까지 통과) |
| 4 | 지원 판정(`services/support.py`) | 완료 (사용자 PC 테스트 통과) |
| 5 | 편입·갱신(`services/onboarding.py`, `refresh.py`) | 완료 (사용자 PC 테스트 통과) |
| 6 | 작업 진입점(`jobs/*`) | 작성 완료 (사용자 PC 테스트와 실제 MariaDB 실행 확인 필요) |

## 준비

```
pip install -r requirements.txt
cp config/settings.example.toml config/settings.toml      # 필요하면 값 수정
export STOCK_DB_PASSWORD=...                                # DB 비밀번호는 환경변수로만
mysql -u <user> -p <db> < sql/001_create_tables.sql         # 테이블 생성
```

## 테스트

프로젝트 폴더에서 실행한다. 외부 접속이 없는 테스트이고 MariaDB도 필요 없다(DB 테스트는 메모리 SQLite).

```
python -m unittest discover -s tests -t . -v
```

SQLAlchemy가 설치되어 있지 않으면 DB 테스트(`test_db_repo.py`)는 건너뛴다.

실제 FinanceDataReader에 접속하는 테스트(`RealNetworkTest`)는 기본으로 건너뛴다. 본인 PC에서 확인하려면 환경변수 `STOCK_NETWORK_TESTS=1`을 주고 `python -m unittest tests.test_collectors -v`를 실행한다.

## 작업 실행 (M1 완료 확인용, 실제 MariaDB와 인터넷이 필요)

테이블을 만들고(`sql/001_create_tables.sql`), `config/settings.toml`을 준비하고, `STOCK_DB_PASSWORD`를 설정한 뒤 프로젝트 폴더에서 실행한다.

```
python -m app.jobs.run_seed          # 처음 한 번: 시드 100종목(KOSPI 70 + KOSDAQ 30) 편입(수 분 걸림)
python -m app.jobs.run_refresh       # 프로그램을 실행할 때: 백업 -> 지수 -> 종목 마스터(하루 한 번) -> 편입 종목 일봉
python -m app.jobs.run_onboard 005930   # 한 종목 편입(검색 요청 흐름의 loading 단계)
python -m app.jobs.run_backup        # 하루 한 번 DB 덤프(mariadb-dump 또는 mysqldump 필요)
```

- 실행 기록은 `pipeline_runs` 테이블에 남는다(실행 중 중복 방지, 실패 원인 확인).
- 한 종목이나 한 지수가 실패해도 나머지는 계속하고, 실패 목록을 실행 기록 메시지에 남긴다.

## M2 진행 (점수 계산, 수식 예측, 예측과 실제값 비교)

| 단계 | 내용 | 상태 |
| --- | --- | --- |
| 1 | 점수 계산(`features/*`) | 완료 (사용자 PC 테스트 통과) |
| 2 | DB 읽기·쓰기 추가(`features_daily`, `predictions`, `model_*`) | 작성 완료 (실제 DB 층 테스트는 사용자 PC에서 확인 필요) |
| 3 | 예측 함수(`model/predict.py`), v0 가중치(`model/weights.py`) | 작성 완료 (테스트 통과) |
| 4 | 예측 생성·실제값 채우기(`services/prediction.py`) | 예정 |
| 5 | 갱신 작업에 연결(`run_refresh` 훅) | 예정 |
| 6 | 실제 데이터로 확인 | 예정 |
