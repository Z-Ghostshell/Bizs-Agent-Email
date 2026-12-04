-- Prefix legacy handle-first r2_object_key with bizs.dev (bizs.dev migration).
-- Run against hysp-mail dev Postgres after migrate-r2-legacy-to-domain-prefix.sh completes.
--
-- Legacy:  z/2026-05-25/.../foo.eml
-- Target:  bizs.dev/z/2026-05-25/.../foo.eml
--
-- Domains below must match MAIL_GROUP_DOMAIN + MAIL_EXTRA_DOMAINS (see values-dev.yaml).

-- Count
SELECT COUNT(*) AS legacy_rows
FROM mail_messages
WHERE r2_object_key LIKE '%.eml'
  AND r2_object_key NOT LIKE 'internal/%'
  AND split_part(r2_object_key, '/', 1) NOT IN (
    'bizs.dev', 'hysp.org', 'moe-team.com', 'inflab.org'
  );

-- Preview
SELECT r2_object_key,
       'bizs.dev/' || r2_object_key AS new_key
FROM mail_messages
WHERE r2_object_key LIKE '%.eml'
  AND r2_object_key NOT LIKE 'internal/%'
  AND split_part(r2_object_key, '/', 1) NOT IN (
    'bizs.dev', 'hysp.org', 'moe-team.com', 'inflab.org'
  )
LIMIT 50;

-- Apply
-- BEGIN;
-- UPDATE mail_messages
-- SET r2_object_key = 'bizs.dev/' || r2_object_key
-- WHERE r2_object_key LIKE '%.eml'
--   AND r2_object_key NOT LIKE 'internal/%'
--   AND split_part(r2_object_key, '/', 1) NOT IN (
--     'bizs.dev', 'hysp.org', 'moe-team.com', 'inflab.org'
--   );
-- COMMIT;
