from odoo import Command, fields, models

# field name: (account name, preferred code, account type)
ACCOUNT_SEED = {
    "property_stock_input_account_id": ("Stock Input (GR/IR)", "251000", "liability_current"),
    "property_stock_output_account_id": ("Stock Output (Interim)", "152000", "asset_current"),
    "property_production_account_id": ("Production / WIP", "153000", "asset_current"),
    "property_inventory_loss_account_id": ("Inventory Loss", "620000", "expense"),
}


class ResCompany(models.Model):
    _inherit = "res.company"

    custom_stock_valuation_enabled = fields.Boolean(
        string="Automated Stock Valuation",
        default=True,
        help="Post a journal entry at each stock move for the product categories "
             "whose Inventory Valuation is 'Periodic (at closing)'.",
    )
    # Same account as the standard Inventory Valuation report, so that the
    # engine and Odoo's closing entry can never work on two different accounts.
    property_stock_valuation_account_id = fields.Many2one(
        related="account_stock_valuation_id",
        string="Engine: Stock Valuation",
        readonly=False,
    )
    property_stock_input_account_id = fields.Many2one(
        "account.account", string="Stock Input (GR/IR)", check_company=True)
    property_stock_output_account_id = fields.Many2one(
        "account.account", string="Stock Output (Interim)", check_company=True)
    property_account_expense_categ_id = fields.Many2one(
        "account.account", string="Engine: Cost of Goods Sold", check_company=True)
    property_production_account_id = fields.Many2one(
        "account.account", string="Production / WIP", check_company=True)
    property_inventory_loss_account_id = fields.Many2one(
        "account.account", string="Inventory Loss", check_company=True)

    # -------------------------------------------------------------------------
    # Accounts and journal
    # -------------------------------------------------------------------------

    def _csv_get_account(self, field_name):
        """Return the account set on the company or on its closest parent (branches)."""
        self.ensure_one()
        for company in self.sudo().parent_ids[::-1]:
            if account := company[field_name]:
                return account
        return self.env["account.account"]

    def _csv_get_journal(self):
        self.ensure_one()
        journal = self.account_stock_journal_id
        if not journal:
            domain = [*self.env["account.journal"]._check_company_domain(self), ("type", "=", "general")]
            journal = (
                self.env["account.journal"].search([*domain, ("code", "=", "STJ")], limit=1)
                or self.env["account.journal"].search(domain, limit=1)
            )
        return journal

    def _csv_setup_accounts(self):
        """Fill the empty engine accounts, without ever touching a configured one.

        Accounts that already exist in the chart are reused only when they are
        known to have the right meaning. The preferred codes are often taken in
        the localized charts (e.g. 251000 is 'Tax Received' in the generic one):
        in that case the next free code is used.
        """
        for company in self:
            company = company.with_company(company)
            category = self.env["product.category"].with_company(company)
            vals = {}
            if not company.account_stock_valuation_id:
                vals["account_stock_valuation_id"] = company._csv_find_or_create_account(
                    "Stock Valuation", "151000", "asset_current").id
            if not company.property_account_expense_categ_id:
                expense = category._fields["property_account_expense_categ_id"].get_company_dependent_fallback(category)
                vals["property_account_expense_categ_id"] = (
                    expense or company.expense_account_id
                    or company._csv_find_or_create_account("Cost of Goods Sold", "600000", "expense")
                ).id
            if not company.property_production_account_id and company.account_production_wip_account_id:
                vals["property_production_account_id"] = company.account_production_wip_account_id.id
            for field_name, seed in ACCOUNT_SEED.items():
                if not company[field_name] and field_name not in vals:
                    vals[field_name] = company._csv_find_or_create_account(*seed).id
            if vals:
                company.write(vals)

    def _csv_find_or_create_account(self, name, code, account_type):
        self.ensure_one()
        Account = self.env["account.account"].with_company(self)
        company_domain = Account._check_company_domain(self)
        account = Account.search([
            *company_domain, ("name", "=", name), ("account_type", "=", account_type),
        ], limit=1)
        if account:
            return account
        if Account.search_count([*company_domain, ("code", "=", code)], limit=1):
            code = Account._search_new_account_code(code)
        return Account.create({
            "name": name,
            "code": code,
            "account_type": account_type,
            "company_ids": [Command.link(self.id)],
        })

    def _csv_prepare_entry_vals(self, ref, date, label, lines, product, partner=False):
        """`lines` is a list of (account, signed balance in company currency)."""
        self.ensure_one()
        return {
            "move_type": "entry",
            "company_id": self.id,
            "journal_id": self._csv_get_journal().id,
            "ref": ref,
            "date": date,
            "line_ids": [
                Command.create({
                    "account_id": account.id,
                    "name": label,
                    "balance": self.currency_id.round(balance),
                    "product_id": product.id,
                    "partner_id": partner.id if partner else False,
                    "tax_ids": [Command.clear()],
                })
                for account, balance in lines
                if not self.currency_id.is_zero(balance)
            ],
        }

    # -------------------------------------------------------------------------
    # Inventory closing
    # -------------------------------------------------------------------------

    def _get_location_valuation_vals(self, at_date=None, location_domain=False):
        """The engine already posted the moves to the valued locations (loss,
        production...): the closing entry must not reclassify them again."""
        if self.custom_stock_valuation_enabled:
            return []
        return super()._get_location_valuation_vals(at_date=at_date, location_domain=location_domain)
