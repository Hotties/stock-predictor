-- 002: pipeline_runs에 active_job 열과 UNIQUE 제약을 추가한다(이미 001로 표를 만든 DB용).
-- 새로 만드는 DB는 001에 이미 들어 있으므로 실행하지 않는다. 한 번만 실행한다.
-- 실행 방법(터미널 아님, MariaDB 접속 후):  SOURCE sql/002_runs_active_job.sql;

-- 1) 남아 있는 running 기록은 새 규칙과 충돌할 수 있으니 먼저 닫는다.
UPDATE pipeline_runs
   SET status = 'failed', finished_at = NOW(), message = '002 마이그레이션 전에 남은 running 기록'
 WHERE status = 'running';

-- 2) 열과 UNIQUE 제약을 추가한다. 기존 행은 모두 NULL이라 충돌하지 않는다.
ALTER TABLE pipeline_runs
  ADD COLUMN active_job VARCHAR(30) NULL
    COMMENT '실행 중일 때만 job 이름, 끝나면 NULL. UNIQUE라서 같은 작업이 동시에 둘 실행 중일 수 없음',
  ADD UNIQUE KEY uq_runs_active_job (active_job);
