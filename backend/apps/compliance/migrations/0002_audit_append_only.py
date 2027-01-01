"""The staff audit log can only grow: UPDATE and DELETE are rejected by the database itself."""
from django.db import migrations

SQL = """
CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'audit_log is append-only';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_audit_log_append_only ON audit_log;
CREATE TRIGGER trg_audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION audit_log_append_only();
"""
REVERSE = "DROP TRIGGER IF EXISTS trg_audit_log_append_only ON audit_log; DROP FUNCTION IF EXISTS audit_log_append_only();"


class Migration(migrations.Migration):
    dependencies = [("compliance", "0001_initial")]
    operations = [migrations.RunSQL(SQL, REVERSE)]
