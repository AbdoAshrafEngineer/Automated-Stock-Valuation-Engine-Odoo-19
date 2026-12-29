from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    csv_inventory_valuation = fields.Selection(
        related='company_id.inventory_valuation', string="Inventory Valuation", readonly=False)
    # Standard company accounts: the engine and Odoo's closing entry must use the same ones.
    csv_stock_valuation_account_id = fields.Many2one(
        related='company_id.account_stock_valuation_id', string="Stock Valuation", readonly=False,
        domain="[('account_type', '=', 'asset_current')]")
    csv_expense_account_id = fields.Many2one(
        related='company_id.expense_account_id', string="Cost of Goods Sold", readonly=False,
        domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]")
    property_stock_input_account_id = fields.Many2one(
        related='company_id.property_stock_input_account_id', readonly=False,
        domain="[('account_type', '=', 'liability_current')]")
    property_stock_output_account_id = fields.Many2one(
        related='company_id.property_stock_output_account_id', readonly=False,
        domain="[('account_type', '=', 'asset_current')]")
    property_production_account_id = fields.Many2one(
        related='company_id.property_production_account_id', readonly=False,
        domain="[('account_type', '=', 'asset_current')]")
    property_inventory_loss_account_id = fields.Many2one(
        related='company_id.property_inventory_loss_account_id', readonly=False,
        domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]")
