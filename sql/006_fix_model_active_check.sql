-- 006: 005의 CHECK(ck_model_active_consistent)를 고친다. 이미 "옛" 005를 실행한 DB만 한 번 실행한다.
--   옛 005의 식은 is_active = 1이고 active_slot이 NULL인 행을 통과시켰다(CHECK는 식이 NULL이면 통과하기 때문).
--   고친 005를 처음 실행한 DB와 001로 새로 만든 DB는 이미 올바르므로 실행하지 않는다.
-- 데이터는 건드리지 않는다. 제약만 지우고 다시 만든다(위반 행이 있으면 ADD에서 실패한다).

ALTER TABLE model_versions
  DROP CONSTRAINT ck_model_active_consistent,
  ADD CONSTRAINT ck_model_active_consistent CHECK (
    (is_active = 1 AND active_slot IS NOT NULL AND active_slot = 1) OR (is_active = 0 AND active_slot IS NULL));
