from odoo import fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain


class ProductCategory(models.Model):
    """The engine is a third method of the standard Inventory Valuation field, so that each category
    is posted by the closing entry, by the invoices, or by the stock moves, and never by two of them.

    The accounts are optional: the parent category, then the company, are used by default. The
    stock valuation, expense and price difference accounts are the standard Odoo fields.
    """

    _inherit = 'product.category'

    property_valuation = fields.Selection(
        selection_add=[('stock_move', "Perpetual (at stock move)")],
        ondelete={'stock_move': 'set periodic'},
        help="""Periodic (at closing): The inventory is valued by the closing entry of the inventory valuation report.
        Perpetual (at invoicing): The inventory is valued when the products are billed or invoiced.
        Perpetual (at stock move): The inventory is valued when the products are received, delivered, produced or scrapped. Interim accounts hold the goods received but not billed, and delivered but not invoiced.
        """)
    property_stock_input_account_id = fields.Many2one(
        'account.account', string="Stock Input (GR/IR)",
        company_dependent=True, ondelete='restrict', check_company=True, tracking=True,
        help="Credited on receipt, debited on vendor bill.")
    property_stock_output_account_id = fields.Many2one(
        'account.account', string="Stock Output (Interim)",
        company_dependent=True, ondelete='restrict', check_company=True, tracking=True,
        help="Debited on delivery, credited when the cost of goods sold is recognised.")
    property_production_account_id = fields.Many2one(
        'account.account', string="Production / WIP",
        company_dependent=True, ondelete='restrict', check_company=True, tracking=True,
        help="Debited on component consumption, credited on finished goods receipt.")
    property_inventory_loss_account_id = fields.Many2one(
        'account.account', string="Inventory Loss",
        company_dependent=True, ondelete='restrict', check_company=True, tracking=True,
        help="Used for inventory counts and scrap.")


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    valuation = fields.Selection(selection_add=[('stock_move', "Perpetual (at stock move)")])

    def _search_valuation(self, operator, value):
        """Override of `account`, that only accepts the standard methods."""
        if operator != '=' or value != 'stock_move':
            return super()._search_valuation(operator, value)
        no_category_value = Domain('categ_id', '=', False) | Domain('categ_id.property_valuation', '=', False)
        company_domain = Domain('company_id.inventory_valuation', '=', value)
        if self.env.company.inventory_valuation == value:
            company_domain |= Domain('company_id', '=', False)
        return Domain('is_storable', '=', True) & (
            Domain('categ_id.property_valuation', '=', value) | (no_category_value & company_domain))

    def _csv_get_account(self, key, company):
        """Return the account of the product for `key`: valuation, cogs, price_difference, input,
        output, production or inventory_loss.

        :raise UserError: If the account is not configured.
        """
        self.ensure_one()
        product = self.with_company(company)
        match key:
            case 'valuation':
                account = (
                    product._get_product_accounts()['stock_valuation']
                    or company._csv_get_account('account_stock_valuation_id'))
                label = self.env._("Stock Valuation")
            case 'cogs' | 'price_difference':
                account = (
                    (key == 'price_difference'
                     and product._get_category_account('property_price_difference_account_id'))
                    or product._get_product_accounts()['expense']
                    or company._csv_get_account('expense_account_id'))
                label = self.env._("Expense")
            case _:
                field_name = f'property_{"stock_" if key in ("input", "output") else ""}{key}_account_id'
                account = product._get_category_account(field_name) or company._csv_get_account(field_name)
                label = product.categ_id._fields[field_name]._description_string(self.env)
        if not account:
            raise UserError(self.env._(
                "The account '%(account)s' is missing for the product '%(product)s'.\n"
                "Set it on the product category '%(category)s' or in Invoicing > Configuration > "
                "Settings > Inventory Valuation.",
                account=label, product=self.display_name, category=self.categ_id.display_name or "-",
            ))
        return account
