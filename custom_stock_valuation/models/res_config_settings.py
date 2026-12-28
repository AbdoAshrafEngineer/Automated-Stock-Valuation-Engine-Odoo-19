from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    custom_stock_valuation_enabled = fields.Boolean(
        related="company_id.custom_stock_valuation_enabled", readonly=False)
    property_stock_valuation_account_id = fields.Many2one(
        related="company_id.property_stock_valuation_account_id", readonly=False,
        domain="[('account_type', '=', 'asset_current')]")
    property_stock_input_account_id = fields.Many2one(
        related="company_id.property_stock_input_account_id", readonly=False,
        domain="[('account_type', '=', 'liability_current')]")
    property_stock_output_account_id = fields.Many2one(
        related="company_id.property_stock_output_account_id", readonly=False,
        domain="[('account_type', '=', 'asset_current')]")
    property_account_expense_categ_id = fields.Many2one(
        related="company_id.property_account_expense_categ_id", readonly=False,
        domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]")
    property_production_account_id = fields.Many2one(
        related="company_id.property_production_account_id", readonly=False,
        domain="[('account_type', '=', 'asset_current')]")
    property_inventory_loss_account_id = fields.Many2one(
        related="company_id.property_inventory_loss_account_id", readonly=False,
        domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]")
