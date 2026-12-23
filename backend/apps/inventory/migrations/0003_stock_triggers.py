"""Database guarantees for stock (rule R5), as for the journal (ledger/0002):

1. inventory_refuse_change (BEFORE UPDATE OR DELETE on movements): movements are never
   changed or deleted, not even by queryset.update() or raw SQL. Corrections are new
   movements. (TRUNCATE, used only by test database resets, is not affected.)
2. inventory_matches_business (BEFORE INSERT OR UPDATE on movements and balances): a
   row belongs to the same business as its product and its warehouse (I9).
"""

from django.db import migrations

FORWARD = r"""
CREATE FUNCTION inventory_refuse_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Stock movements cannot be changed or deleted; post a correcting movement (%).',
        TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
END
$$ LANGUAGE plpgsql;

CREATE TRIGGER inventory_movement_refuse_change
    BEFORE UPDATE OR DELETE ON inventory_stockmovement
    FOR EACH ROW EXECUTE FUNCTION inventory_refuse_change();

CREATE FUNCTION inventory_matches_business() RETURNS trigger AS $$
DECLARE
    product_business uuid;
    warehouse_business uuid;
BEGIN
    SELECT business_id INTO product_business FROM catalog_product WHERE id = NEW.product_id;
    SELECT business_id INTO warehouse_business FROM inventory_warehouse WHERE id = NEW.warehouse_id;
    IF NEW.business_id <> product_business OR NEW.business_id <> warehouse_business THEN
        RAISE EXCEPTION 'Stock row business does not match its product or warehouse (%)',
            TG_TABLE_NAME USING ERRCODE = 'foreign_key_violation';
    END IF;
    RETURN NEW;
END
$$ LANGUAGE plpgsql;

CREATE TRIGGER inventory_movement_matches_business
    BEFORE INSERT ON inventory_stockmovement
    FOR EACH ROW EXECUTE FUNCTION inventory_matches_business();

CREATE TRIGGER inventory_balance_matches_business
    BEFORE INSERT OR UPDATE OF business_id, product_id, warehouse_id ON inventory_stockbalance
    FOR EACH ROW EXECUTE FUNCTION inventory_matches_business();
"""

BACKWARD = r"""
DROP TRIGGER inventory_balance_matches_business ON inventory_stockbalance;
DROP TRIGGER inventory_movement_matches_business ON inventory_stockmovement;
DROP FUNCTION inventory_matches_business();
DROP TRIGGER inventory_movement_refuse_change ON inventory_stockmovement;
DROP FUNCTION inventory_refuse_change();
"""


class Migration(migrations.Migration):
    dependencies = [("inventory", "0002_stock")]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
