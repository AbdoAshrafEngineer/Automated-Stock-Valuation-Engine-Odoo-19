from odoo import fields, models


class StockLandedCost(models.Model):
    _inherit = 'stock.landed.cost'

    valuation_move_ids = fields.One2many(
        'account.move', 'stock_landed_cost_valuation_id',
        string="Valuation Entries", readonly=True, copy=False)

    def button_validate(self):
        costs = self.filtered(lambda c: c.state == 'draft')
        costs.filtered(lambda c: not c.valuation_adjustment_lines).compute_landed_cost()
        # Post before the validation, that changes the value of the moves: the engine then finds
        # that the receipts are up to date.
        for cost in costs:
            if cost._get_targeted_move_ids() and cost._check_sum():
                # Inventory managers may not have accounting rights.
                cost.sudo().with_company(cost.company_id)._csv_post_landed_cost()
        return super().button_validate()

    def _csv_post_landed_cost(self):
        """Debit Stock Valuation / credit the account of the cost line."""
        self.ensure_one()
        currency = self.company_id.currency_id
        vals_list = []
        for line in self.valuation_adjustment_lines:
            move = line.move_id
            amount = line.additional_landed_cost
            if (
                not move.is_valuation_tracked
                or not move.is_in
                or move.product_id.cost_method == 'standard'  # Never changes the value of the stock.
                or self.env['product.value'].search_count([('move_id', '=', move.id)], limit=1)  # Neither with a value set by hand.
                or currency.is_zero(amount)
            ):
                continue
            # As in standard Odoo, only the share of the goods still in stock is capitalised: the
            # rest stays in the expense account of the freight bill.
            in_stock = currency.round(amount * min(max(move.remaining_qty / line.quantity, 0), 1)) if line.quantity else 0
            move.valuation_posted_value += in_stock
            move.valuation_move_value += amount
            move.valuation_landed_cost += amount
            if move.product_id.valuation == 'real_time':
                continue  # The method changed since the receipt: Odoo posts this landed cost.
            if currency.is_zero(in_stock):
                continue
            cost_product = line.cost_line_id.product_id
            credit = (
                line.cost_line_id.account_id
                or cost_product.product_tmpl_id._csv_get_account('cogs', self.company_id))
            stock_account = move.product_id.product_tmpl_id._csv_get_account('valuation', self.company_id)
            vals_list.append({
                **self.company_id._csv_prepare_entry_vals(
                    ref=f"LC/{self.name}/L{line.id}",
                    date=self.date,
                    label=f"{self.name} - {cost_product.display_name} - {move.product_id.display_name}",
                    lines=[(stock_account, in_stock), (credit, -in_stock)],
                    product=move.product_id,
                ),
                'stock_landed_cost_valuation_id': self.id,
            })
        self.env['account.move']._csv_create_entries(vals_list)
