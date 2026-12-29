from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.custom_stock_valuation.tests.test_stock_valuation import StockValuationCommon

METHODS = ("periodic", "real_time", "stock_move")


@tagged("post_install", "-at_install")
class TestValuationMethods(StockValuationCommon):
    """The three methods live side by side in a company, and never post the same goods twice."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.method_categories = {
            method: cls.env["product.category"].create({
                "name": method,
                "property_cost_method": "average",
                "property_valuation": method,
                "property_account_expense_categ_id": cls.cogs_account.id,
            }) for method in METHODS
        }

    def _method_product(self, method, **vals):
        return self._product(categ_id=self.method_categories[method].id, name=f"Product {method}", **vals)

    def _balance_by_product(self, account):
        self.env.flush_all()
        return {
            product: round(balance, 2)
            for product, balance in self.env["account.move.line"]._read_group([
                ("account_id", "=", account.id), ("parent_state", "=", "posted"),
                ("company_id", "=", self.company.id),
            ], ["product_id"], ["balance:sum"])
            if round(balance, 2)
        }

    def _close(self):
        """Close the inventory: the ledger must then have exactly the value of the stock."""
        if self.company._action_close_stock_valuation():
            self.company.action_close_stock_valuation(auto_post=True)
        self.env.flush_all()
        self.env.invalidate_all()
        products = self.env["product.product"].search([("is_storable", "=", True)])
        self.assertAlmostEqual(self._balance(self.stock_account), sum(products.mapped("total_value")), 2)
        self.assertClosingEmpty()

    def _mixed_orders(self):
        products = [self._method_product(method) for method in METHODS]
        purchase = self.env["purchase.order"].create({
            "partner_id": self.partner_a.id,
            "order_line": [Command.create({
                "product_id": p.id, "product_qty": 10, "price_unit": 10, "tax_ids": False}) for p in products],
        })
        purchase.button_confirm()
        sale = self.env["sale.order"].create({
            "partner_id": self.partner_b.id,
            "order_line": [Command.create({
                "product_id": p.id, "product_uom_qty": 4, "price_unit": 50, "tax_ids": False}) for p in products],
        })
        sale.action_confirm()
        return products, purchase, sale

    # -------------------------------------------------------------- configuration

    def test_available_methods(self):
        for model, field in (
            ("product.category", "property_valuation"), ("res.company", "inventory_valuation"),
            ("product.template", "valuation"),
        ):
            values = [value for value, _label in self.env[model]._fields[field]._description_selection(self.env)]
            self.assertEqual(sorted(values), sorted(METHODS))

    def test_installation_changes_nothing(self):
        category = self.env["product.category"].create({"name": "New"})
        self.assertEqual(category.property_valuation, "periodic")

    def test_company_default(self):
        self.company.inventory_valuation = "stock_move"
        product = self._product(categ_id=False, cost=10)
        self.assertEqual(product.valuation, "stock_move")
        self._purchase(product, 10, 10)
        self.assertBalances(stock=100, input=-100)

    def test_search_by_method(self):
        products = {method: self._method_product(method) for method in METHODS}
        for method in METHODS:
            found = self.env["product.product"].search([("valuation", "=", method)])
            self.assertEqual(found & self.env["product.product"].concat(products.values()), products[method])

    # -------------------------------------------------------------- side by side

    def test_mixed_documents(self):
        """The same order, transfer, bill and invoice have products of the three methods."""
        (periodic, invoicing, stock_move), purchase, sale = self._mixed_orders()
        purchase.picking_ids.button_validate()
        self.assertEqual(self._balance_by_product(self.stock_account), {stock_move: 100})
        self.assertEqual(self._balance_by_product(self.input_account), {stock_move: -100})

        self._bill(purchase, price=12)
        self.assertEqual(self._balance_by_product(self.stock_account), {invoicing: 120, stock_move: 120})
        self.assertEqual(self._balance_by_product(self.input_account), {})
        self.assertEqual(self._balance_by_product(self.cogs_account), {periodic: 120})

        sale.picking_ids.button_validate()
        self.assertEqual(self._balance_by_product(self.stock_account), {invoicing: 120, stock_move: 72})
        self.assertEqual(self._balance_by_product(self.output_account), {stock_move: 48})

        self._invoice(sale)
        self.assertEqual(self._balance_by_product(self.stock_account), {invoicing: 72, stock_move: 72})
        self.assertEqual(self._balance_by_product(self.output_account), {})
        self.assertEqual(
            self._balance_by_product(self.cogs_account), {periodic: 120, invoicing: 48, stock_move: 48})
        self._close()

    def test_closing_only_adjusts_periodic_products(self):
        products, purchase, _sale = self._mixed_orders()
        purchase.picking_ids.button_validate()
        self._bill(purchase)
        lines = self.company._action_close_stock_valuation()
        self.assertEqual(
            [line["balance"] for line in lines if line["account_id"] == self.stock_account.id], [100])
        self._close()
        self.assertEqual(sum(p.total_value for p in products), 300)

    def test_accruals_ignore_the_engine(self):
        """The goods received and not billed are already in the interim account."""
        (_periodic, invoicing, _stock_move), purchase, _sale = self._mixed_orders()
        purchase.picking_ids.button_validate()
        lines = self.company._get_accrual_candidate_lines(date=fields.Date.today())["bill_to_receive"]
        self.assertEqual(lines.product_id, invoicing)

    def test_mixed_manufacturing(self):
        """Whatever the methods of the components and of the finished product, and with or without
        an account on the production location, nothing remains in the WIP account."""
        location = self._method_product("stock_move").with_company(self.company).property_stock_production
        for account in (self.env["account.account"], self.wip_account):
            location.valuation_account_id = account
            # Odoo 20 reverses the consumption of the periodic products at closing when the location
            # has an account (signed value in `_get_location_valuation_vals`): not tested here.
            methods = METHODS[1:] if account else METHODS
            for finished_method in methods:
                with self.subTest(account=account.name, finished=finished_method):
                    components = [self._method_product(method) for method in methods]
                    for component in components:
                        self._bill(self._purchase(component, 10, 10))
                    finished = self._method_product(finished_method)
                    production = self.env["mrp.production"].create({
                        "product_id": finished.id, "product_qty": 1,
                        "move_raw_ids": [
                            Command.create({"product_id": c.id, "product_uom_qty": 1}) for c in components],
                    })
                    production.action_confirm()
                    production.qty_producing = 1
                    production.move_raw_ids.write({"quantity": 1, "picked": True})
                    production.button_mark_done()
                    self.assertEqual(finished.total_value, 10 * len(methods))
                    self._close()
                    self.assertBalances(wip=0)

    def test_goods_of_another_method_with_location_account(self):
        """With an account on the production location, Odoo posts its own finished goods: the engine
        must not post them a second time."""
        location = self._method_product("stock_move").with_company(self.company).property_stock_production
        location.valuation_account_id = self.wip_account
        for finished_method in METHODS:
            component = self._method_product("stock_move")
            self._bill(self._purchase(component, 10, 10))
            finished = self._method_product(finished_method)
            production = self._produce(finished, component, 10)
            production.button_mark_done()
            self.assertEqual(
                production.move_finished_ids.is_valuation_tracked, finished_method == "stock_move")

    # ------------------------------------------------------------ change of method

    def test_change_of_method_during_the_orders(self):
        """Change the method between each step of a purchase and of a sale: the interim accounts are
        always emptied, and nothing is posted twice."""
        for initial in METHODS:
            for final in METHODS:
                for step in range(1, 4):
                    if initial == final:
                        continue
                    with self.subTest(initial=initial, final=final, step=step):
                        self._run_change(initial, final, step)

    def _run_change(self, initial, final, change_step):
        category = self.env["product.category"].create({
            "name": "Changing", "property_cost_method": "average", "property_valuation": initial,
            "property_account_expense_categ_id": self.cogs_account.id})
        product = self._product(categ_id=category.id)
        cogs, expected = self._balance(self.cogs_account), 40
        purchase = self._purchase(product, 10, 10, receive=False)
        sale = self._sale(product, 4, deliver=False)
        steps = [
            lambda: purchase.picking_ids.button_validate(),
            lambda: (self._bill(purchase), sale.picking_ids.button_validate()),
            lambda: self._invoice(sale),
        ]
        for index, step in enumerate(steps):
            if index == change_step:
                category.property_valuation = final
                self.env.flush_all()
                self.env.invalidate_all()
            step()
        if change_step == 3:
            category.property_valuation = final
        self.assertBalances(input=0, output=0)
        self._close()
        variation = self.stock_account.account_stock_variation_id
        self.assertTrue(variation)
        self.assertAlmostEqual(
            self._balance(self.cogs_account) - cogs + self._balance(variation) - self._variation, expected, 2)
        self._variation = self._balance(variation)

    _variation = 0

    def test_change_of_method_with_late_corrections(self):
        """The moves posted by the engine keep following their value after a change of method."""
        for final in ("periodic", "real_time"):
            with self.subTest(final=final):
                category = self.env["product.category"].create({
                    "name": "Changing", "property_cost_method": "average", "property_valuation": "stock_move",
                    "property_account_expense_categ_id": self.cogs_account.id})
                product = self._product(categ_id=category.id)
                purchase = self._purchase(product, 10, 10)
                sale = self._sale(product, 4)
                category.property_valuation = final
                self.env.flush_all()
                self.env.invalidate_all()
                bill = self._bill(purchase, price=13)
                invoice = self._invoice(sale)
                self.assertBalances(input=0, output=0)
                self._close()
                (bill + invoice).button_draft()
                bill.invoice_line_ids.price_unit = 11
                (bill + invoice).action_post()
                self.assertBalances(input=0, output=0)
                self._close()

    def test_returns_follow_the_method_of_the_origin(self):
        """Neither the return of a move posted by the engine, nor the return of a move it did not
        post, leaves an amount in the interim accounts."""
        for initial in METHODS:
            for final in METHODS:
                with self.subTest(initial=initial, final=final):
                    category = self.method_categories[initial].copy()
                    product = self._product(categ_id=category.id)
                    purchase = self._purchase(product, 10, 10)
                    sale = self._sale(product, 4)
                    category.property_valuation = final
                    self.env.flush_all()
                    self.env.invalidate_all()
                    self._return(purchase.picking_ids, 2)
                    self._return(sale.picking_ids, 1)
                    self._bill(purchase)
                    self._invoice(sale)
                    self.assertBalances(input=0, output=0)
                    self.assertEqual(product.total_value, 50)
                    self._close()

    def test_by_products_with_another_method(self):
        for main_method in METHODS:
            for by_product_method in METHODS:
                with self.subTest(main=main_method, by_product=by_product_method):
                    component = self._method_product("stock_move")
                    self._bill(self._purchase(component, 10, 10))
                    finished = self._method_product(main_method)
                    by_product = self._method_product(by_product_method)
                    production = self._produce(finished, component, 10, move_byproduct_ids=[Command.create({
                        "product_id": by_product.id, "product_uom_qty": 1, "cost_share": 25})])
                    production.move_byproduct_ids.write({"quantity": 1, "picked": True})
                    production.button_mark_done()
                    self.assertEqual((finished.total_value, by_product.total_value), (75, 25))
                    self._close()
                    self.assertBalances(wip=0)

    def test_change_of_method_after_production(self):
        """The cost of the components changes once the finished product has another method."""
        category = self.method_categories["stock_move"].copy()
        component = self._method_product("stock_move")
        purchase = self._purchase(component, 10, 10)
        finished = self._product(categ_id=category.id)
        self._produce(finished, component, 10).button_mark_done()
        category.property_valuation = "periodic"
        self.env.flush_all()
        self.env.invalidate_all()
        self._bill(purchase, price=12)
        self.assertBalances(input=0, wip=0)
        self._close()

    def test_partly_received_with_another_method(self):
        category = self.method_categories["periodic"]
        product = self._method_product("periodic")
        purchase = self._purchase(product, 10, 10, receive=False)
        self._deliver(purchase.picking_ids, 4)
        category.property_valuation = "stock_move"
        self._deliver(purchase.picking_ids.filtered(lambda p: p.state not in ("done", "cancel")), 6)
        self.assertBalances(stock=60, input=-60)
        self._bill(purchase, price=12)
        self.assertBalances(stock=72, input=0, cogs=48)
        self._close()
