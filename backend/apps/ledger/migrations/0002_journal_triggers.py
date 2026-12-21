"""Database guarantees for the journal (rule R4). PostgreSQL only.

1. ledger_line_matches_entry (BEFORE INSERT on lines): a line belongs to the same
   business as its entry and its account, and carries the entry's date.
2. ledger_entry_balanced (deferred constraint triggers, checked at COMMIT): every entry
   has at least two lines and total debit = total credit.
3. ledger_refuse_change (BEFORE UPDATE OR DELETE): posted entries and lines are never
   changed or deleted, not even by queryset.update() or raw SQL. Corrections are
   reversal entries. (TRUNCATE, used only by test database resets, is not affected.)
"""

from django.db import migrations

FORWARD = r"""
CREATE FUNCTION ledger_line_matches_entry() RETURNS trigger AS $$
DECLARE
    entry_business uuid;
    entry_date date;
    account_business uuid;
BEGIN
    SELECT business_id, date INTO entry_business, entry_date
        FROM ledger_journalentry WHERE id = NEW.entry_id;
    SELECT business_id INTO account_business FROM ledger_account WHERE id = NEW.account_id;
    IF NEW.business_id <> entry_business OR NEW.business_id <> account_business THEN
        RAISE EXCEPTION 'Journal line business does not match its entry or account'
            USING ERRCODE = 'foreign_key_violation';
    END IF;
    IF NEW.date <> entry_date THEN
        RAISE EXCEPTION 'Journal line date % does not match its entry date %', NEW.date, entry_date
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;

CREATE TRIGGER ledger_line_matches_entry
    BEFORE INSERT ON ledger_journalline
    FOR EACH ROW EXECUTE FUNCTION ledger_line_matches_entry();

CREATE FUNCTION ledger_entry_balanced() RETURNS trigger AS $$
DECLARE
    checked_entry uuid;
    line_count integer;
    total_debit numeric;
    total_credit numeric;
BEGIN
    IF TG_TABLE_NAME = 'ledger_journalentry' THEN
        checked_entry := NEW.id;
    ELSE
        checked_entry := NEW.entry_id;
    END IF;
    SELECT count(*), coalesce(sum(debit), 0), coalesce(sum(credit), 0)
        INTO line_count, total_debit, total_credit
        FROM ledger_journalline WHERE entry_id = checked_entry;
    IF line_count < 2 OR total_debit <> total_credit THEN
        RAISE EXCEPTION 'Journal entry % is not balanced (% lines, debit %, credit %)',
            checked_entry, line_count, total_debit, total_credit
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER ledger_entry_balanced
    AFTER INSERT ON ledger_journalentry
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION ledger_entry_balanced();

CREATE CONSTRAINT TRIGGER ledger_line_balanced
    AFTER INSERT ON ledger_journalline
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION ledger_entry_balanced();

CREATE FUNCTION ledger_refuse_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Posted journal entries cannot be changed or deleted; post a reversal (%).',
        TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END
$$ LANGUAGE plpgsql;

CREATE TRIGGER ledger_entry_refuse_change
    BEFORE UPDATE OR DELETE ON ledger_journalentry
    FOR EACH ROW EXECUTE FUNCTION ledger_refuse_change();

CREATE TRIGGER ledger_line_refuse_change
    BEFORE UPDATE OR DELETE ON ledger_journalline
    FOR EACH ROW EXECUTE FUNCTION ledger_refuse_change();
"""

BACKWARD = r"""
DROP TRIGGER IF EXISTS ledger_line_refuse_change ON ledger_journalline;
DROP TRIGGER IF EXISTS ledger_entry_refuse_change ON ledger_journalentry;
DROP FUNCTION IF EXISTS ledger_refuse_change();
DROP TRIGGER IF EXISTS ledger_line_balanced ON ledger_journalline;
DROP TRIGGER IF EXISTS ledger_entry_balanced ON ledger_journalentry;
DROP FUNCTION IF EXISTS ledger_entry_balanced();
DROP TRIGGER IF EXISTS ledger_line_matches_entry ON ledger_journalline;
DROP FUNCTION IF EXISTS ledger_line_matches_entry();
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0001_initial")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
