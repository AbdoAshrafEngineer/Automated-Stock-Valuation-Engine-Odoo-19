import random

from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.custom_stock_valuation.tests.test_stock_valuation import StockValuationCommon


@tagged("post_install", "-at_install")
class TestRandomFlows(StockValuationCommon):
    """Whatever the order of the operations, once everything is billed, invoiced and credited:

    - the goods received and goods delivered accounts are empty;
    - the ledger has exactly what the engine recorded on the moves;
    - Odoo's closing entry aligns it with the value of the stock. It may not be empty: Odoo 19 does
      not re-evaluate the deliveries after a late change of the purchase price.
    """

    SEEDS = range(3)
    STEPS = 14

    def test_random_flows(self):
        for method in ("standard", "average", "fifo"):
            for seed in self.SEEDS:
                with self.subTest(method=method, seed=seed):
                    self._run_flow(method, random.Random(f"{method}-{seed}"))

    def test_random_flows_with_changes_of_method(self):
        """The inventory valuation of the category also changes, at any time."""
        for method in ("standard", "average", "fifo"):
            for seed in self.SEEDS:
                with self.subTest(method=method, seed=seed):
                    self._run_flow(method, random.Random(f"change-{method}-{seed}"), change_method=True)

    def _run_flow(self, method, rng, change_method=False):
        category = self.categories[method].copy({"property_valuation": "stock_move"})
        product = self._product(method, cost=10 if method == "standard" else 0, categ_id=category.id)
        purchases, sales, log = [], [], []
        self._purchase(product, 20, 9.99)

        def purchase():
            order = self._purchase(product, rng.randint(1, 9), rng.choice([7, 10, 12.35, 33.33]))
            purchases.append(order)

        def bill():
            if order := pick(purchases, lambda o: o.invoice_status == "to invoice"):
                self._bill(order, price=rng.choice([None, 8, 11.11]))

        def vendor_return():
            order = pick(purchases, lambda o: not o.picking_ids.return_ids and product.qty_available > 3)
            if order:
                self._return(order.picking_ids[:1], 1)

        def sale():
            if product.qty_available >= 1:
                sales.append(self._sale(product, rng.randint(1, max(int(product.qty_available / 2), 1))))

        def invoice():
            if order := pick(sales, lambda o: o.invoice_status == "to invoice"):
                self._invoice(order)

        def customer_return():
            if order := pick(sales, lambda o: not o.picking_ids.return_ids):
                self._return(order.picking_ids[:1], 1)

        def redraft():
            invoices = self.env["account.move"].concat(*(o.invoice_ids for o in purchases + sales))
            if move := pick(invoices, lambda m: m.state == "posted" and m.is_invoice()):
                move.button_draft()
                if move.move_type == "in_invoice":
                    move.invoice_line_ids.price_unit = rng.choice([9, 10.01])
                move.action_post()

        def count():
            self.env["stock.quant"].with_context(inventory_mode=True).create({
                "product_id": product.id, "location_id": self.warehouse.lot_stock_id.id,
                "inventory_quantity": max(product.qty_available + rng.choice([-1, 1]), 1),
            }).action_apply_inventory()

        def landed_cost():
            if method != "standard" and (order := pick(purchases, lambda o: True)):
                freight = self.env["product.product"].create({
                    "name": "Freight", "type": "service", "landed_cost_ok": True})
                self.env["stock.landed.cost"].create({
                    "picking_ids": [Command.set(order.picking_ids[:1].ids)],
                    "cost_lines": [Command.create({
                        "name": "Freight", "product_id": freight.id, "price_unit": 7.77,
                        "split_method": "equal", "account_id": self.cogs_account.id})],
                }).button_validate()

        def change():
            category.property_valuation = rng.choice(["periodic", "real_time", "stock_move"])
            log[-1] = f"change to {category.property_valuation}"
            self.env.flush_all()
            self.env.invalidate_all()

        def pick(records, condition):
            candidates = [r for r in records if condition(r)]
            return rng.choice(candidates) if candidates else None

        steps = [purchase, bill, vendor_return, sale, invoice, customer_return, redraft, count, landed_cost]
        if change_method:
            steps += [change, change]
        for _index in range(self.STEPS):
            step = rng.choice(steps)
            log.append(step.__name__)
            step()

        # Bill, invoice and credit everything.
        first = self.env["purchase.order"].search([("order_line.product_id", "=", product.id)], order="id", limit=1)
        for order in [first, *purchases]:
            if order.invoice_status == "to invoice":
                self._bill(order)
        for order in sales:
            if order.invoice_status == "to invoice":
                self._invoice(order)

        moves = self.env["stock.move"].search([("product_id", "=", product.id), ("state", "=", "done")])
        ledger = sum(m.valuation_posted_value * (-1 if m.is_out else 1) for m in moves)
        message = f"{log}"
        self.assertAlmostEqual(self._balance_of(product, self.input_account), 0, 2, message)
        self.assertAlmostEqual(self._balance_of(product, self.output_account), 0, 2, message)
        if not change_method:
            self.assertAlmostEqual(self._balance_of(product, self.stock_account), ledger, 2, message)
        if self.company._action_close_stock_valuation():
            self.company.action_close_stock_valuation(auto_post=True)
        self.env.flush_all()
        self.env.invalidate_all()
        products = self.env["product.product"].search([("is_storable", "=", True)])
        self.assertAlmostEqual(
            self._balance(self.stock_account), sum(products.mapped("total_value")), 1, message)
        self.assertClosingEmpty()

    def _balance_of(self, product, account):
        self.env.flush_all()
        self.env.invalidate_all()
        return round(sum(self.env["account.move.line"].search([
            ("account_id", "=", account.id), ("product_id", "=", product.id), ("parent_state", "=", "posted"),
            ("company_id", "=", self.company.id), ("date", "<=", fields.Date.today()),
        ]).mapped("balance")), 2)
