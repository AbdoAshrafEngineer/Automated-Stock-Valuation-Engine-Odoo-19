from collections import defaultdict

from odoo import fields, models


class MrpProduction(models.Model):
    """Debit the work center and subcontracting costs to the WIP account, that the finished goods
    credit with their full production cost."""

    _inherit = 'mrp.production'

    company_currency_id = fields.Many2one(related='company_id.currency_id', string="Company Currency")
    valuation_posted_labour = fields.Monetary(
        string="Posted Labour", currency_field='company_currency_id', readonly=True, copy=False)
    valuation_posted_extra = fields.Monetary(
        string="Posted Extra Cost", currency_field='company_currency_id', readonly=True, copy=False)

    def _post_inventory(self, cancel_backorder=False):
        res = super()._post_inventory(cancel_backorder=cancel_backorder)
        # The caller is a manufacturing user, without access to the accounting models.
        self.sudo()._csv_sync_production_cost()
        return res

    def action_reset_to_progress(self):
        res = super().action_reset_to_progress()
        self._csv_reverse_production_cost()
        return res

    def action_reset_to_draft(self):
        res = super().action_reset_to_draft()
        self._csv_reverse_production_cost()
        return res

    def _csv_get_added_costs(self, main_qty):
        """Return the costs of the work centers and the extra costs, e.g. of the subcontractor."""
        self.ensure_one()
        currency = self.company_id.currency_id
        labour = sum(currency.round(workorder._cal_cost()) for workorder in self.workorder_ids)
        return labour, currency.round(self.extra_cost * main_qty)

    def _csv_sync_production_cost(self):
        for production in self:
            production = production.with_company(production.company_id)
            main_moves = production.move_finished_ids.filtered(
                lambda m: m.is_valuation_tracked and m.product_id == production.product_id)
            if not main_moves:
                continue
            currency = production.company_id.currency_id
            labour, extra = production._csv_get_added_costs(sum(m._get_valued_qty() for m in main_moves))
            labour_diff = currency.round(labour - production.valuation_posted_labour)
            extra_diff = currency.round(extra - production.valuation_posted_extra)
            if currency.is_zero(labour_diff) and currency.is_zero(extra_diff):
                continue

            product = production.product_id
            template = product.product_tmpl_id
            company = production.company_id
            credits = defaultdict(float)
            if labour:
                for workorder in production.workorder_ids:
                    account = workorder.workcenter_id.expense_account_id or template._csv_get_account('cogs', company)
                    credits[account] += currency.round(workorder._cal_cost()) * labour_diff / labour
            else:
                credits[template._csv_get_account('cogs', company)] += labour_diff
            if production._csv_is_subcontracted():  # Cleared by the bill of the subcontractor.
                extra_account = template._csv_get_account('input', company)
            else:
                extra_account = (
                    company._csv_get_account('account_production_wip_overhead_account_id')
                    or template._csv_get_account('cogs', company))
            credits[extra_account] += extra_diff
            credits = {account: currency.round(amount) for account, amount in credits.items()}

            _prefix, _stock_account, wip_account = main_moves[:1]._csv_get_entry_accounts()
            vals = company._csv_prepare_entry_vals(
                ref=f"MFG-COST/{production.name}",
                date=fields.Date.context_today(production),
                label=self.env._("%s - Production costs", production.name),
                lines=[(wip_account, sum(credits.values())), *((acc, -amount) for acc, amount in credits.items())],
                product=product,
            )
            self.env['account.move']._csv_create_entries([{**vals, 'valuation_production_id': production.id}])
            production.write({'valuation_posted_labour': labour, 'valuation_posted_extra': extra})

    def _csv_is_subcontracted(self):
        # `mrp_subcontracting` is not a dependency.
        moves = self.move_finished_ids.move_dest_ids
        return 'is_subcontract' in moves._fields and any(moves.mapped('is_subcontract'))

    def _csv_reverse_production_cost(self):
        productions = self.sudo()
        productions.env['account.move'].search([
            ('valuation_production_id', 'in', productions.ids),
        ])._csv_reverse()
        productions.write({'valuation_posted_labour': 0, 'valuation_posted_extra': 0})
