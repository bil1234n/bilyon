"""Database-level ledger invariants (defence in depth beyond the service layer).

1. trg_postings_balanced: DEFERRABLE INITIALLY DEFERRED constraint trigger. At COMMIT, every journal entry's
   postings must sum to zero per currency, so even raw SQL or a buggy code path cannot commit unbalanced money.
2. trg_postings_immutable: postings are append-only; corrections are new reversing entries.
"""
from django.db import migrations

BALANCED = """
CREATE OR REPLACE FUNCTION bilyon_check_entry_balanced() RETURNS trigger AS $$
DECLARE bad RECORD;
BEGIN
  SELECT currency, SUM(amount) AS s INTO bad
    FROM postings WHERE entry_id = NEW.entry_id
    GROUP BY currency HAVING SUM(amount) <> 0 LIMIT 1;
  IF FOUND THEN
    RAISE EXCEPTION 'journal entry % unbalanced in %: %', NEW.entry_id, bad.currency, bad.s
      USING ERRCODE = '23514';
  END IF;
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER trg_postings_balanced
  AFTER INSERT OR UPDATE ON postings
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION bilyon_check_entry_balanced();
"""

IMMUTABLE = """
CREATE OR REPLACE FUNCTION bilyon_postings_immutable() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'postings are append-only' USING ERRCODE = '42501'; END $$ LANGUAGE plpgsql;

CREATE TRIGGER trg_postings_immutable BEFORE UPDATE OR DELETE ON postings
  FOR EACH ROW EXECUTE FUNCTION bilyon_postings_immutable();
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0001_initial")]

    operations = [
        migrations.RunSQL(BALANCED, reverse_sql="""
            DROP TRIGGER IF EXISTS trg_postings_balanced ON postings;
            DROP FUNCTION IF EXISTS bilyon_check_entry_balanced();"""),
        migrations.RunSQL(IMMUTABLE, reverse_sql="""
            DROP TRIGGER IF EXISTS trg_postings_immutable ON postings;
            DROP FUNCTION IF EXISTS bilyon_postings_immutable();"""),
    ]
