from odoo import models


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    def _csv_get_receipts(self):
        return self.move_ids.filtered(
            lambda m: m.state == 'done' and (m.is_in or (m.is_dropship and not m._is_dropshipped_returned())))

    def _csv_get_vendor_returns(self):
        return self.move_ids.filtered(lambda m: m.state == 'done' and m._csv_is_vendor_return())

    def _csv_get_document_totals(self, move_type):
        """Return the quantity and the value of the posted bills or credit notes of the line."""
        self.ensure_one()
        lines = self.invoice_lines.filtered(
            lambda l: l.parent_state == 'posted' and l.move_id.move_type == move_type)
        move = self.env['stock.move'].new({'product_id': self.product_id.id})
        return (
            sum(line._csv_get_product_qty() for line in lines),
            sum(move._get_value_from_bill(line) for line in lines),
        )

    def _csv_get_price_unit(self, date):
        """Purchase price in company currency, with the exchange rate of the day of the move."""
        self.ensure_one()
        return self.with_context(conversion_date=date)._get_stock_move_price_unit()
