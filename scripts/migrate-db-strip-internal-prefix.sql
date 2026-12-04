-- Strip legacy internal/ prefix from mail_messages.r2_object_key (bizs.dev migration).
-- Run against hysp-mail dev Postgres after R2 copy completes.

-- Preview
SELECT r2_object_key,
       regexp_replace(r2_object_key, '^internal/', '') AS new_key
FROM mail_messages
WHERE r2_object_key LIKE 'internal/%'
LIMIT 50;

-- Apply
-- BEGIN;
-- UPDATE mail_messages
-- SET r2_object_key = regexp_replace(r2_object_key, '^internal/', '')
-- WHERE r2_object_key LIKE 'internal/%';
-- COMMIT;
