from odoo import SUPERUSER_ID, api
from odoo.tools import SQL
from odoo.tools.sql import column_exists

CATEGORY_COLUMNS = (
    "property_stock_input_account_id",
    "property_stock_output_account_id",
    "property_production_account_id",
    "property_inventory_loss_account_id",
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env["res.company"].search([])

    # Category accounts: keep the value for the companies that own the account.
    for name in CATEGORY_COLUMNS:
        old = f"{name}_v2"
        if not column_exists(cr, "product_category", old):
            continue
        cr.execute(SQL(
            "SELECT id, %(old)s FROM product_category WHERE %(old)s IS NOT NULL", old=SQL.identifier(old)))
        for category_id, account_id in cr.fetchall():
            account = env["account.account"].browse(account_id).exists()
            for company in companies.filtered(lambda c: c.root_id in account.company_ids):
                env["product.category"].browse(category_id).with_company(company)[name] = account
        cr.execute(SQL("ALTER TABLE product_category DROP COLUMN %s", SQL.identifier(old)))

    # Stock valuation account: now the standard company field.
    if column_exists(cr, "res_company", "csv_valuation_account_v2"):
        cr.execute("SELECT id, csv_valuation_account_v2 FROM res_company WHERE csv_valuation_account_v2 IS NOT NULL")
        for company_id, account_id in cr.fetchall():
            company = env["res.company"].browse(company_id)
            if not company.account_stock_valuation_id:
                company.account_stock_valuation_id = account_id
        cr.execute("ALTER TABLE res_company DROP COLUMN csv_valuation_account_v2")

    env.flush_all()
    # What the previous version already posted, so that it is not posted twice.
    cr.execute("""
        UPDATE stock_move sm
           SET valuation_posted_value = am.amount_total
          FROM account_move am
         WHERE am.id = sm.valuation_move_id AND am.state = 'posted'
    """)
    cr.execute(r"""
        UPDATE account_move_line line
           SET valuation_amount = CASE WHEN inv.move_type IN ('out_refund', 'in_refund')
                                       THEN -entry.amount_total ELSE entry.amount_total END
          FROM account_move entry, account_move inv
         WHERE entry.move_type = 'entry' AND entry.state = 'posted'
           AND inv.id = line.move_id
           AND inv.state = 'posted'
           AND entry.company_id = inv.company_id
           AND entry.ref IN ('COGS/' || inv.name || '/L' || line.id, 'GRIR/CLR/' || inv.name || '/L' || line.id)
    """)
    cr.execute(r"""
        UPDATE account_move entry
           SET valuation_origin_id = line.move_id
          FROM account_move_line line, account_move inv
         WHERE entry.move_type = 'entry' AND entry.state = 'posted'
           AND inv.id = line.move_id
           AND entry.company_id = inv.company_id
           AND line.valuation_amount != 0
           AND entry.ref IN ('COGS/' || inv.name || '/L' || line.id, 'GRIR/CLR/' || inv.name || '/L' || line.id)
    """)
    env.invalidate_all()

    env["res.company"].search([
        ("chart_template", "!=", False), ("parent_id", "=", False),
    ])._csv_setup_accounts()
