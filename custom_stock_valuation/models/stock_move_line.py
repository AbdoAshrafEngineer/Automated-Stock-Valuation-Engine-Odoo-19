from odoo import models


class StockMoveLine(models.Model):
    _inherit = "stock.move.line"

    def _update_stock_move_value(self, old_qty_by_ml=None):
        # Called by Odoo when the quantity of a done move is corrected.
        res = super()._update_stock_move_value(old_qty_by_ml)
        self.move_id.sudo().filtered("valuation_move_id")._csv_post_value()
        return res
