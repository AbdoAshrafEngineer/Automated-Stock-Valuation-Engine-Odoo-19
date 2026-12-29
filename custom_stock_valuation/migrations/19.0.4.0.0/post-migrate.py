from odoo import SUPERUSER_ID, api
from odoo.tools.sql import column_exists


def migrate(cr, version):
    """Initialise the state of the engine from the entries posted by version 19.0.3.0.0."""
    # The cost of goods sold account of the company is now the standard field.
    if column_exists(cr, 'res_company', 'property_account_expense_categ_id'):
        cr.execute("""
            UPDATE res_company
               SET expense_account_id = COALESCE(expense_account_id, property_account_expense_categ_id)
        """)
    cr.execute("""
        UPDATE stock_move
           SET is_valuation_tracked = TRUE,
               valuation_posted_counterpart = valuation_posted_value,
               valuation_move_value = value
         WHERE valuation_move_id IS NOT NULL
    """)
    cr.execute("""
        UPDATE account_move entry
           SET valuation_stock_move_id = move.id
          FROM stock_move move
         WHERE move.valuation_move_id = entry.id
           AND entry.valuation_stock_move_id IS NULL
    """)
    # Landed costs are posted on the stock side only.
    cr.execute("""
        WITH landed_cost AS (
            SELECT line.move_id, SUM(line.additional_landed_cost) AS amount
              FROM stock_valuation_adjustment_lines line
              JOIN stock_landed_cost cost ON cost.id = line.cost_id AND cost.state = 'done'
             WHERE EXISTS (
                       SELECT 1 FROM account_move entry WHERE entry.stock_landed_cost_valuation_id = cost.id
                   )
          GROUP BY line.move_id
        )
        UPDATE stock_move move
           SET valuation_landed_cost = landed_cost.amount,
               valuation_posted_counterpart = move.valuation_posted_value - landed_cost.amount
          FROM landed_cost
         WHERE landed_cost.move_id = move.id
           AND move.is_valuation_tracked
    """)
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.invalidate_all()
    env['res.company'].search([
        ('chart_template', '!=', False), ('parent_id', '=', False),
    ])._csv_setup_accounts()
    _convert_switch_to_method(env)
    moves = env['stock.move'].search([('is_valuation_tracked', '=', True), ('state', '=', 'done')])
    for company, company_moves in moves.grouped('company_id').items():
        for move in company_moves.with_company(company):
            move.valuation_posted_qty = move._get_valued_qty()


def _convert_switch_to_method(env):
    """The switch of the company, that applied to the periodic categories, is now a valuation method."""
    if not column_exists(env.cr, 'res_company', 'custom_stock_valuation_enabled'):
        return
    env.cr.execute("SELECT id FROM res_company WHERE custom_stock_valuation_enabled")
    for company in env['res.company'].browse(row[0] for row in env.cr.fetchall()):
        if company.inventory_valuation == 'periodic':
            company.inventory_valuation = 'stock_move'
        categories = env['product.category'].with_company(company).search([])
        categories.filtered(lambda c: c.property_valuation == 'periodic').property_valuation = 'stock_move'
