SELECT
    geography_version_id,
    observation_start,
    observation_end,
    value_double,
    unit,
    estimate_status,
    support_count
FROM gold.approved_department_indicator_source
WHERE geography_version_id = ?
  AND observation_start >= ?
  AND observation_end <= ?
ORDER BY observation_start, observation_end
LIMIT 1000
