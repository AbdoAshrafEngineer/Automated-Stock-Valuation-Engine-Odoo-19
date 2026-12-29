from odoo import Command, fields, models
from odoo.exceptions import UserError

# field name: (account name, preferred code, account type)
ACCOUNT_SEED = {
    'property_stock_input_account_id': ("Stock Input (GR/IR)", '251000', 'liability_current'),
    'property_stock_output_account_id': ("Stock Output (Interim)", '152000', 'asset_current'),
    'property_production_account_id': ("Production / WIP", '153000', 'asset_current'),
    'property_inventory_loss_account_id': ("Inventory Loss", '620000', 'expense'),
}


class ResCompany(models.Model):
    _inherit = 'res.company'

    inventory_valuation = fields.Selection(
        selection_add=[('stock_move', "Perpetual (at stock move)")],
        ondelete={'stock_move': 'set periodic'},
    )
    property_stock_input_account_id = fields.Many2one(
        'account.account', string="Stock Input (GR/IR)", check_company=True)
    property_stock_output_account_id = fields.Many2one(
        'account.account', string="Stock Output (Interim)", check_company=True)
    property_production_account_id = fields.Many2one(
        'account.account', string="Production / WIP", check_company=True)
    property_inventory_loss_account_id = fields.Many2one(
        'account.account', string="Inventory Loss", check_company=True)

    # === ACCOUNTS AND JOURNAL === #

    def _csv_get_account(self, field_name):
        """Return the account set on the company or on its closest parent (branches)."""
        self.ensure_one()
        for company in self.sudo().parent_ids[::-1]:
            if account := company[field_name]:
                return account
        return self.env['account.account']

    def _csv_get_journal(self):
        self.ensure_one()
        journal = self._csv_get_account('account_stock_journal_id')
        if not journal:
            domain = [*self.env['account.journal']._check_company_domain(self), ('type', '=', 'general')]
            journal = (
                self.env['account.journal'].search([*domain, ('code', '=', 'STJ')], limit=1)
                or self.env['account.journal'].search(domain, limit=1)
            )
        if not journal:
            raise UserError(self.env._(
                "The valuation entry cannot be posted: set the Stock Journal of the company %s.",
                self.display_name))
        return journal

    def _csv_setup_accounts(self):
        """Fill the empty engine accounts, without ever touching a configured one.

        The preferred codes are often taken in the localized charts by unrelated accounts: in that
        case the next free code is used.
        """
        for company in self:
            company = company.with_company(company)
            vals = {}
            if not company.account_stock_valuation_id:
                vals['account_stock_valuation_id'] = company._csv_find_or_create_account(
                    "Stock Valuation", '151000', 'asset_current').id
            if not company.expense_account_id:
                vals['expense_account_id'] = company._csv_find_or_create_account(
                    "Cost of Goods Sold", '600000', 'expense').id
            if not company.property_production_account_id and company.account_production_wip_account_id:
                vals['property_production_account_id'] = company.account_production_wip_account_id.id
            for field_name, seed in ACCOUNT_SEED.items():
                if not company[field_name] and field_name not in vals:
                    vals[field_name] = company._csv_find_or_create_account(*seed).id
            if vals:
                company.write(vals)

    def _csv_find_or_create_account(self, name, code, account_type):
        self.ensure_one()
        Account = self.env['account.account'].with_company(self)
        company_domain = Account._check_company_domain(self)
        account = Account.search([
            *company_domain, ('name', '=', name), ('account_type', '=', account_type),
        ], limit=1)
        if account:
            return account
        if Account.search_count([*company_domain, ('code', '=', code)], limit=1):
            code = Account._search_new_account_code(code)
        return Account.create({
            'name': name,
            'code': code,
            'account_type': account_type,
            'company_ids': [Command.link(self.id)],
        })

    # === ENTRIES === #

    def _csv_get_open_date(self, date):
        """Return the date, or today if it belongs to a locked period."""
        self.ensure_one()
        if self._get_lock_date_violations(date, sale=False, purchase=False):
            return fields.Date.context_today(self)
        return date

    def _csv_prepare_entry_vals(self, ref, date, label, lines, product, partner=None):
        """`lines` is a list of (account, signed balance in company currency)."""
        self.ensure_one()
        return {
            'move_type': 'entry',
            'company_id': self.id,
            'journal_id': self._csv_get_journal().id,
            'ref': ref,
            'date': self._csv_get_open_date(date),
            'line_ids': [
                Command.create({
                    'account_id': account.id,
                    'name': label,
                    'balance': self.currency_id.round(balance),
                    'product_id': product.id,
                    'partner_id': partner.id if partner else False,
                    'tax_ids': [Command.clear()],
                })
                for account, balance in lines
                if not self.currency_id.is_zero(balance)
            ],
        }
