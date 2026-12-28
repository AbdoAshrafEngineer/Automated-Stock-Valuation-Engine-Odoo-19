from odoo import api, fields, models


class ProductCategory(models.Model):
    """Per-category overrides; leave them blank to use the company accounts.

    The stock valuation and expense accounts are the standard Odoo fields of the
    category, so they are not redefined here.
    """

    _inherit = "product.category"

    custom_stock_valuation_enabled = fields.Boolean(compute="_compute_custom_stock_valuation_enabled")

    property_stock_input_account_id = fields.Many2one(
        "account.account", string="Stock Input (GR/IR)",
        company_dependent=True, ondelete="restrict", check_company=True,
        domain="[('account_type', '=', 'liability_current')]",
        help="Credited on receipt, debited on vendor bill.")
    property_stock_output_account_id = fields.Many2one(
        "account.account", string="Stock Output (Interim)",
        company_dependent=True, ondelete="restrict", check_company=True,
        domain="[('account_type', '=', 'asset_current')]",
        help="Debited on delivery, credited when the cost of goods sold is recognised.")
    property_production_account_id = fields.Many2one(
        "account.account", string="Production / WIP",
        company_dependent=True, ondelete="restrict", check_company=True,
        domain="[('account_type', '=', 'asset_current')]",
        help="Debited on component consumption, credited on finished goods receipt.")
    property_inventory_loss_account_id = fields.Many2one(
        "account.account", string="Inventory Loss",
        company_dependent=True, ondelete="restrict", check_company=True,
        domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]",
        help="Used for inventory counts and scrap.")

    @api.depends_context("company")
    def _compute_custom_stock_valuation_enabled(self):
        self.custom_stock_valuation_enabled = self.env.company.custom_stock_valuation_enabled
