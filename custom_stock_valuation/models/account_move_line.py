from odoo import fields, models


class AccountMoveLine(models.Model):
    """Like the stock moves, the invoice lines are state-based: the `_csv_sync_*` methods compare
    the amount that must be posted now with `valuation_amount`, and post the difference."""

    _inherit = 'account.move.line'

    valuation_amount = fields.Monetary(
        string="Valuation Amount", currency_field='company_currency_id', readonly=True, copy=False,
        help="Cost of goods sold (customer) or goods received (vendor) posted by the valuation "
             "engine for this invoice line. Negative on credit notes.")

    def _csv_is_eligible(self):
        self.ensure_one()
        return (
            self.display_type == 'product'
            and self.product_id.is_storable
            and self.product_id.valuation == 'stock_move'
        )

    def _csv_get_product_qty(self):
        self.ensure_one()
        return self.product_uom_id._compute_quantity(self.quantity, self.product_id.uom_id, round=False)

    def _csv_get_signed_qty(self, uom):
        return sum(
            line.product_uom_id._compute_quantity(line.quantity, uom, round=False)
            * (-1 if line.move_id.move_type == 'out_refund' else 1)
            for line in self
        )

    def _csv_post_difference(self, prefix, debit, credit, amount):
        """Post the difference between `amount` and the amount already posted for the line."""
        self.ensure_one()
        currency = self.company_id.currency_id
        amount = currency.round(amount)
        difference = currency.round(amount - self.valuation_amount)
        if currency.is_zero(difference):
            return
        vals = self.company_id._csv_prepare_entry_vals(
            ref=f"{prefix}/{self.move_id.name}/L{self.id}",
            date=fields.Date.context_today(self) if self.valuation_amount else self.move_id.date,
            label=f"{self.move_id.name} - {self.product_id.display_name}",
            lines=[(debit, difference), (credit, -difference)],
            product=self.product_id,
            partner=self.move_id.commercial_partner_id,
        )
        self.env['account.move']._csv_create_entries([{**vals, 'valuation_origin_id': self.move_id.id}])
        self.valuation_amount = amount

    # === VENDOR BILLS === #

    def _csv_sync_vendor_document(self):
        (self | self.purchase_line_id.invoice_lines)._csv_sync_goods_invoice_clearing()
        # The price of the goods received, or returned, is now the one of the document.
        self.purchase_line_id.move_ids.filtered(
            lambda m: m.is_valuation_tracked and m.state == 'done')._csv_sync_ledger()
        self.purchase_line_id.move_ids.sale_line_id._csv_sync_cogs()  # Dropshipping

    def _csv_sync_goods_invoice_clearing(self):
        """Debit Stock Input / credit the account used on the bill line."""
        for line in self:
            if line.parent_state != 'posted' or line.display_type != 'product':
                continue
            line = line.with_company(line.company_id)
            amount = line._csv_get_clearing_amount()
            if not amount and not line.valuation_amount:
                continue
            line._csv_post_difference(
                'GRIR/CLR',
                line.product_id.product_tmpl_id._csv_get_account('input', line.company_id),
                line.account_id,
                amount,
            )

    def _csv_is_kit(self):
        self.ensure_one()
        moves = self.purchase_line_id.move_ids.filtered('is_valuation_tracked')
        return self.display_type == 'product' and bool(moves) and moves.product_id != self.product_id

    def _csv_get_clearing_amount(self):
        """Value of the goods of the line that are, or will be, in the Stock Input account.

        The line may cover moves valued with different methods, if it was changed in between. The
        document lines are allocated to the moves, oldest first, and only the moves posted by the
        engine count.
        """
        self.ensure_one()
        purchase_line = self.purchase_line_id
        is_refund = self.move_id.move_type == 'in_refund'
        sign = -1 if is_refund else 1
        if not purchase_line:
            return sign * abs(self.balance) if self._csv_is_eligible() else 0

        value = self.env['stock.move'].new({'product_id': self.product_id.id})._get_value_from_bill(self)
        moves = purchase_line._csv_get_vendor_returns() if is_refund else purchase_line._csv_get_receipts()
        if self._csv_is_kit():
            return sign * value if moves.filtered('is_valuation_tracked') else 0

        qty = self._csv_get_product_qty()
        if not qty:
            return 0
        lines = purchase_line.invoice_lines.filtered(
            lambda l: l.parent_state == 'posted' and l.move_id.move_type == self.move_id.move_type)
        start = sum(l._csv_get_product_qty() for l in lines if (l.date, l.id) < (self.date, self.id))
        end = start + qty
        covered_qty = position = 0
        for move in moves.sorted(lambda m: (m.date, m.id)):
            move_end = position + move._get_valued_qty()
            if move.is_valuation_tracked:
                covered_qty += max(min(end, move_end) - max(start, position), 0)
            position = move_end
        if not is_refund and self._csv_is_eligible():
            # Bill before receipt: the account is debited until the goods arrive. A credit note
            # may be a mere discount, and waits for the goods to leave.
            covered_qty += max(end - max(start, position), 0)
        if not all(moves.mapped('is_valuation_tracked')):
            # Same average price as the moves, since the bills are not entirely cleared.
            total_qty, total_value = purchase_line._csv_get_document_totals(self.move_id.move_type)
            return sign * total_value * covered_qty / total_qty
        return sign * value * covered_qty / qty

    # === CUSTOMER INVOICES === #

    def _csv_sync_cogs(self):
        """Debit Cost of Goods Sold / credit Stock Output.

        The amount is the total cost to recognise for the sales order line, less what its other
        invoices have already recognised. Partial deliveries at different costs, returns and credit
        notes therefore always end up with an empty Stock Output account.
        """
        for line in self:
            if line.parent_state != 'posted' or line.display_type != 'product' or not line.product_id:
                continue
            line = line.with_company(line.company_id)
            amount = line._csv_get_cogs_amount()
            if amount or line.valuation_amount:
                # After a change of method, Odoo may have posted the cost of goods sold itself,
                # against the stock valuation account.
                debit_key = 'valuation' if line._csv_has_standard_cogs() else 'cogs'
                line._csv_post_difference(
                    'COGS',
                    line.product_id.product_tmpl_id._csv_get_account(debit_key, line.company_id),
                    line.product_id.product_tmpl_id._csv_get_account('output', line.company_id),
                    amount,
                )

    def _csv_has_standard_cogs(self):
        self.ensure_one()
        return bool(self.move_id.line_ids.filtered(lambda l: l.display_type == 'cogs' and l.cogs_origin_id == self))

    def _csv_get_cogs_amount(self):
        self.ensure_one()
        product = self.product_id
        sale_line = self.sale_line_ids[:1]
        if not sale_line:
            return self._csv_get_cogs_amount_without_order()

        done = sale_line.move_ids.filtered(lambda m: m.state == 'done')
        deliveries = done.filtered(lambda m: m.is_out or (m.is_dropship and m._is_dropshipped()))
        returns = (done - deliveries).filtered(lambda m: m.is_in or m.is_dropship)
        tracked_deliveries = deliveries.filtered('is_valuation_tracked')
        if deliveries and not tracked_deliveries:
            return 0  # Delivered with another valuation method.
        if not deliveries and not self._csv_is_eligible():
            return 0

        invoice_lines = sale_line.invoice_lines.filtered(lambda l: l.parent_state == 'posted')
        invoiced_qty = invoice_lines._csv_get_signed_qty(sale_line.product_uom_id)
        other_amount = sum((invoice_lines - self).mapped('valuation_amount'))
        if not deliveries:
            unit_cost = product.uom_id._compute_price(product.standard_price, sale_line.product_uom_id)
            return unit_cost * invoiced_qty - other_amount

        value = sum(deliveries.mapped('valuation_posted_counterpart'))
        if deliveries.product_id == product:
            qty, returned_qty = (
                sum(m.product_uom._compute_quantity(m.quantity, sale_line.product_uom_id, round=False) for m in moves)
                for moves in (deliveries, returns.filtered('to_refund'))
            )
        else:  # Kit: the delivered quantity is only known on the sales order line.
            qty, returned_qty = sale_line.qty_delivered, 0
        if sale_line.product_uom_id.compare(qty, returned_qty) > 0:
            value -= sum(returns.mapped('valuation_posted_counterpart'))
            qty -= returned_qty
        return (value / qty if qty else 0) * invoiced_qty - other_amount

    def _csv_get_cogs_amount_without_order(self):
        """Direct invoice: use the current cost of the product, and never change it afterwards."""
        if self.valuation_amount:
            return self.valuation_amount
        if not self._csv_is_eligible() or self._csv_is_pos():
            return 0
        qty = self._csv_get_signed_qty(self.product_id.uom_id)
        origin_lines = self.move_id.reversed_entry_id.invoice_line_ids.filtered(
            lambda l: l.product_id == self.product_id and l.valuation_amount)
        origin_qty = origin_lines._csv_get_signed_qty(self.product_id.uom_id)
        if origin_qty:
            return qty * sum(origin_lines.mapped('valuation_amount')) / origin_qty
        return qty * self.product_id.standard_price

    def _csv_is_pos(self):
        """The cost of the Point of Sale orders is recognised on delivery."""
        # `point_of_sale` is not a dependency.
        return 'pos_order_ids' in self.move_id._fields and bool(self.move_id.pos_order_ids)
