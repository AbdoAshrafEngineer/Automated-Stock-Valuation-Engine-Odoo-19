from odoo import models


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def _csv_sync_cogs(self):
        """Align the cost of goods sold already posted with the cost of the deliveries."""
        for line in self:
            invoice_lines = line.invoice_lines.filtered(
                lambda l: l.parent_state == 'posted')
            if invoice_lines:
                invoice_lines.sorted(lambda l: (l.date, l.id))[-1:]._csv_sync_cogs()
