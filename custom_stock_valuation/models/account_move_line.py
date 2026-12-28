from odoo import fields, models


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    valuation_amount = fields.Monetary(
        string="Valuation Amount", currency_field="company_currency_id", readonly=True, copy=False,
        help="Cost of goods sold (customer) or goods received (vendor) posted by the valuation "
             "engine for this invoice line. Negative on credit notes.")

    def _csv_is_handled(self):
        self.ensure_one()
        return (
            self.display_type == "product"
            and self.product_id.is_storable
            and self.product_id.valuation != "real_time"
        )

    def _csv_post_line_entry(self, prefix, debit, credit, amount):
        self.ensure_one()
        currency = self.company_id.currency_id
        amount = currency.round(amount)
        if currency.is_zero(amount):
            return
        vals = self.company_id._csv_prepare_entry_vals(
            ref=f"{prefix}/{self.move_id.name}/L{self.id}",
            date=self.move_id.date,
            label=f"{self.move_id.name} - {self.product_id.display_name}",
            lines=[(debit, amount), (credit, -amount)],
            product=self.product_id,
            partner=self.move_id.commercial_partner_id,
        )
        self.env["account.move"]._csv_create_entries([{**vals, "valuation_origin_id": self.move_id.id}])
        self.valuation_amount += amount

    # -------------------------------------------------------------------------
    # Vendor bills: clear the goods received account
    # -------------------------------------------------------------------------

    def _csv_post_goods_invoice_clearing(self):
        """Debit Stock Input / credit the account used on the bill line."""
        for line in self:
            if not line._csv_is_handled() or line.valuation_amount:
                continue
            amount = line._csv_get_goods_received_amount()
            if amount:
                line._csv_post_line_entry(
                    "GRIR/CLR", line.product_id._csv_get_account("input", line.company_id), line.account_id, amount)

    def _csv_get_goods_received_amount(self):
        self.ensure_one()
        is_refund = self.move_id.move_type == "in_refund"
        product = self.product_id
        qty = self.product_uom_id._compute_quantity(self.quantity, product.uom_id)
        moves = self.purchase_line_id.move_ids.filtered(lambda m: m.state == "done")
        moves = moves.filtered("is_out") if is_refund else moves.filtered(lambda m: m.is_in or m.is_dropship)
        posted_moves = moves.filtered("valuation_posted_value")
        if moves and not posted_moves:
            # Received before the engine was enabled: nothing to clear.
            return 0
        if is_refund and posted_moves:
            # Clear what the return debited; a price difference stays in expenses.
            amount = qty * sum(posted_moves.mapped("valuation_posted_value")) \
                / sum(m._get_valued_qty() for m in posted_moves)
        elif product.cost_method == "standard" and not posted_moves.filtered("is_dropship"):
            # Goods are received at standard price; the price variance stays in expenses.
            unit = product.standard_price
            if posted_moves:
                unit = sum(posted_moves.mapped("valuation_posted_value")) \
                    / sum(m._get_valued_qty() for m in posted_moves)
            amount = qty * unit
        elif posted_moves:
            # Same computation as the value of the receipt (non-deductible taxes included).
            amount = posted_moves[0]._get_value_from_bill(self)
        else:
            amount = abs(self.balance)
        return -amount if is_refund else amount

    # -------------------------------------------------------------------------
    # Customer invoices: recognise the cost of goods sold
    # -------------------------------------------------------------------------

    def _csv_post_cogs(self):
        """Debit Cost of Goods Sold / credit Stock Output.

        The amount is the total cost to recognise for the sale order line, less
        what its invoices have already recognised. Partial deliveries at
        different costs, returns and credit notes therefore always end up with
        an empty Stock Output account.
        """
        for line in self:
            if line.display_type != "product" or not line.product_id:
                continue
            amount = line._csv_get_cogs_amount()
            if amount:
                line._csv_post_line_entry(
                    "COGS",
                    line.product_id._csv_get_account("cogs", line.company_id),
                    line.product_id._csv_get_account("output", line.company_id),
                    amount)

    def _csv_get_signed_qty(self, uom):
        return sum(
            line.product_uom_id._compute_quantity(line.quantity, uom)
            * (-1 if line.move_id.move_type == "out_refund" else 1)
            for line in self
        )

    def _csv_get_cogs_amount(self):
        self.ensure_one()
        product = self.product_id
        sale_line = self.sale_line_ids[:1]
        if not sale_line:
            if not self._csv_is_handled() or self.valuation_amount:
                return 0
            return self._csv_get_signed_qty(product.uom_id) * product.standard_price

        done = sale_line.move_ids.filtered(lambda m: m.state == "done")
        deliveries = done.filtered(lambda m: m.is_out or (m.is_dropship and m._is_dropshipped()))
        returns = (done - deliveries).filtered(lambda m: (m.is_in or m.is_dropship) and m.to_refund)
        posted_deliveries = deliveries.filtered("valuation_posted_value")
        if deliveries and not posted_deliveries:
            return 0  # delivered before the engine was enabled, or at no cost
        if not deliveries and not self._csv_is_handled():
            return 0

        invoice_lines = sale_line.invoice_lines.filtered(lambda l: l.parent_state == "posted") | self
        invoiced_qty = invoice_lines._csv_get_signed_qty(sale_line.product_uom_id)
        already_posted = sum(invoice_lines.mapped("valuation_amount"))
        if not deliveries:
            unit_cost = product.uom_id._compute_price(product.standard_price, sale_line.product_uom_id)
        else:
            value = sum(deliveries.mapped("valuation_posted_value"))
            if deliveries.product_id == product:
                qty = sum(m.product_uom._compute_quantity(m.quantity, sale_line.product_uom_id) for m in deliveries)
                returned_qty = sum(
                    m.product_uom._compute_quantity(m.quantity, sale_line.product_uom_id) for m in returns)
            else:  # kit: the delivered quantity is only known on the sale order line
                qty, returned_qty = sale_line.qty_delivered, 0
            if sale_line.product_uom_id.compare(qty, returned_qty) > 0:
                value -= sum(returns.mapped("valuation_posted_value"))
                qty -= returned_qty
            unit_cost = value / qty if qty else 0
        return unit_cost * invoiced_qty - already_posted
