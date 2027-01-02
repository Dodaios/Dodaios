-- STAGED rollback. Run only after disabling features, revoking native grants,
-- cancelling actuators, erasing keys/templates, and archiving minimal receipts.
-- Intentionally preserve revocation tombstones; do not remove or restore them.
DROP TABLE IF EXISTS nelson_voice_template;
DROP TABLE IF EXISTS nelson_voice_profile;
DROP TABLE IF EXISTS nelson_native_device_grant;
DROP TABLE IF EXISTS nelson_operation_receipt;
