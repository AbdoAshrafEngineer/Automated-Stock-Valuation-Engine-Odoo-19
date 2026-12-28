from odoo import fields, models


class StockLandedCost(models.Model):
    _inherit = "stock.landed.cost"

    valuation_move_ids = fields.One2many(
        "account.move", "stock_landed_cost_valuation_id",
        string="Valuation Entries", readonly=True, copy=False)

    def button_validate(self):
        # Quantities still in stock must be read before the costs are applied.
        remaining = {
            line: line.move_id.remaining_qty
            for line in self.valuation_adjustment_lines
        }
        res = super().button_validate()
        for cost in self.filtered(
            lambda c: c.state == "done" and c.company_id.custom_stock_valuation_enabled
        ):
            # Inventory managers may not have accounting rights.
            cost.sudo().with_company(cost.company_id)._csv_post_landed_cost(remaining)
        return res

    def _csv_post_landed_cost(self, remaining):
        """Debit Stock Valuation / credit the account of the cost line.

        As in standard Odoo, only the share of the goods still in stock is
        capitalised: the rest is a cost of goods already sold and stays in the
        expense account of the freight bill.
        """
        self.ensure_one()
        currency = self.company_id.currency_id
        vals_list = []
        for line in self.valuation_adjustment_lines:
            move = line.move_id
            if not move or not line.quantity or not move._csv_is_handled():
                continue
            if move.valuation_posted_value:
                move.valuation_posted_value += line.additional_landed_cost
            remaining_qty = remaining.get(line, move.remaining_qty)
            amount = currency.round(line.additional_landed_cost * remaining_qty / line.quantity)
            if currency.is_zero(amount):
                continue
            cost_product = line.cost_line_id.product_id
            credit = line.cost_line_id.account_id or cost_product.product_tmpl_id._get_product_accounts()["expense"]
            vals_list.append({
                **self.company_id._csv_prepare_entry_vals(
                    ref=f"LC/{self.name}/L{line.id}",
                    date=self.date,
                    label=f"{self.name} - {cost_product.display_name} - {move.product_id.display_name}",
                    lines=[(move._csv_get_account("valuation"), amount), (credit, -amount)],
                    product=move.product_id,
                ),
                "stock_landed_cost_valuation_id": self.id,
            })
        self.env["account.move"]._csv_create_entries(vals_list)
