-- 003 적용 전 점검: 새 CHECK 규칙을 어기는 기존 행이 몇 개인지 센다. 모두 0이어야 003을 적용할 수 있다.
-- 읽기만 하므로 몇 번을 실행해도 안전하다.
SELECT 'prices_daily: close <= 0' AS rule, COUNT(*) AS violations FROM prices_daily WHERE close <= 0
UNION ALL SELECT 'prices_daily: volume < 0', COUNT(*) FROM prices_daily WHERE volume < 0
UNION ALL SELECT 'index_daily: close <= 0', COUNT(*) FROM index_daily WHERE close <= 0
UNION ALL SELECT 'features_daily: 점수가 -1~1 밖', COUNT(*) FROM features_daily
  WHERE ma7_score NOT BETWEEN -1 AND 1 OR ma14_score NOT BETWEEN -1 AND 1 OR ma30_score NOT BETWEEN -1 AND 1
     OR ma120_score NOT BETWEEN -1 AND 1 OR market_score NOT BETWEEN -1 AND 1 OR market5_score NOT BETWEEN -1 AND 1
     OR us_score NOT BETWEEN -1 AND 1 OR volume_score NOT BETWEEN -1 AND 1
UNION ALL SELECT 'features_daily: target_date <= base_date', COUNT(*) FROM features_daily WHERE target_date <= base_date
UNION ALL SELECT 'model_versions: n_days <= 0', COUNT(*) FROM model_versions WHERE n_days <= 0
UNION ALL SELECT 'model_versions: 적중률이 0~1 밖', COUNT(*) FROM model_versions
  WHERE direction_acc NOT BETWEEN 0 AND 1 OR baseline_acc NOT BETWEEN 0 AND 1
UNION ALL SELECT 'model_versions: train_start > train_end', COUNT(*) FROM model_versions WHERE train_start > train_end
UNION ALL SELECT 'predictions: base_close <= 0', COUNT(*) FROM predictions WHERE base_close <= 0
UNION ALL SELECT 'predictions: up_prob가 0~1 밖', COUNT(*) FROM predictions WHERE up_prob NOT BETWEEN 0 AND 1
UNION ALL SELECT 'predictions: price_low > price_high', COUNT(*) FROM predictions WHERE price_low > price_high
UNION ALL SELECT 'predictions: target_date <= base_date', COUNT(*) FROM predictions WHERE target_date <= base_date
UNION ALL SELECT 'pipeline_runs: running인데 active_job이 비었거나 다름', COUNT(*) FROM pipeline_runs
  WHERE status = 'running' AND (active_job IS NULL OR active_job <> job)
UNION ALL SELECT 'pipeline_runs: running이 아닌데 active_job이 남음', COUNT(*) FROM pipeline_runs
  WHERE status <> 'running' AND active_job IS NOT NULL;
