-- Existing sessions have no reliable firmware report.
ALTER TABLE device_sessions ADD COLUMN firmware_version INTEGER;
