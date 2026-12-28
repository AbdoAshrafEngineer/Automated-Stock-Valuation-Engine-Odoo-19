from odoo import models
from odoo.exceptions import UserError


class ProductProduct(models.Model):
    _inherit = "product.product"

    def _csv_get_account(self, key, company):
        self.ensure_one()
        category = self.with_company(company).categ_id
        account = {
            "valuation": lambda: self.with_company(company).product_tmpl_id._get_product_accounts()["stock_valuation"],
            "cogs": lambda: category.property_account_expense_categ_id
            or company._csv_get_account("property_account_expense_categ_id"),
            "input": lambda: category.property_stock_input_account_id
            or company._csv_get_account("property_stock_input_account_id"),
            "output": lambda: category.property_stock_output_account_id
            or company._csv_get_account("property_stock_output_account_id"),
            "production": lambda: category.property_production_account_id
            or company._csv_get_account("property_production_account_id"),
            "inventory_loss": lambda: category.property_inventory_loss_account_id
            or company._csv_get_account("property_inventory_loss_account_id"),
        }[key]()
        if not account:
            label = {
                "valuation": self.env._("Stock Valuation"),
                "cogs": self.env._("Cost of Goods Sold"),
                "input": self.env._("Stock Input (GR/IR)"),
                "output": self.env._("Stock Output (Interim)"),
                "production": self.env._("Production / WIP"),
                "inventory_loss": self.env._("Inventory Loss"),
            }[key]
            raise UserError(self.env._(
                "The account '%(account)s' is missing for the product '%(product)s'.\n"
                "Set it on the product category '%(category)s' or in Invoicing > Configuration > "
                "Settings > Automated Stock Valuation.",
                account=label, product=self.display_name, category=category.display_name or "-",
            ))
        return account
