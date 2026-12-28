from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestStockValuation(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids += (
            cls.env.ref("stock.group_stock_manager")
            + cls.env.ref("sales_team.group_sale_manager")
            + cls.env.ref("purchase.group_purchase_manager")
            + cls.env.ref("mrp.group_mrp_manager")
        )
        cls.company = cls.env.company
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.stock_account = cls.company.property_stock_valuation_account_id
        cls.input_account = cls.company.property_stock_input_account_id
        cls.output_account = cls.company.property_stock_output_account_id
        cls.wip_account = cls.company.property_production_account_id
        cls.loss_account = cls.company.property_inventory_loss_account_id
        cls.cogs_account = cls.env["account.account"].create({
            "name": "Test COGS", "code": "TCOGS", "account_type": "expense"})
        cls.categories = {
            method: cls.env["product.category"].create({
                "name": method,
                "property_cost_method": method,
                "property_valuation": "periodic",
                "property_account_expense_categ_id": cls.cogs_account.id,
            }) for method in ("standard", "average", "fifo")
        }

    # ------------------------------------------------------------------ helpers

    def _product(self, method="average", cost=0, **vals):
        return self.env["product.product"].create({
            "name": f"Product {method}",
            "is_storable": True,
            "categ_id": self.categories[method].id,
            "standard_price": cost,
            "taxes_id": False,
            "supplier_taxes_id": False,
            "purchase_method": "receive",
            "invoice_policy": "delivery",
            **vals,
        })

    def _deliver(self, picking, qty):
        """Deliver `qty` and create a backorder for the rest."""
        picking.move_ids.write({"quantity": qty, "picked": True})
        picking.with_context(skip_backorder=True).button_validate()
        self.assertEqual(picking.state, "done")

    def _purchase(self, product, qty, price, receive=True, **line):
        order = self.env["purchase.order"].create({
            "partner_id": self.partner_a.id,
            "order_line": [Command.create({
                "product_id": product.id, "product_qty": qty, "price_unit": price, "tax_ids": False, **line})],
        })
        order.button_confirm()
        if receive:
            order.picking_ids.button_validate()
            self.assertEqual(order.picking_ids.state, "done")
        return order

    def _sale(self, product, qty, deliver=True, **line):
        order = self.env["sale.order"].create({
            "partner_id": self.partner_b.id,
            "order_line": [Command.create({
                "product_id": product.id, "product_uom_qty": qty, "price_unit": 100, "tax_ids": False, **line})],
        })
        order.action_confirm()
        if deliver:
            order.picking_ids.button_validate()
            self.assertEqual(order.picking_ids.state, "done")
        return order

    def _bill(self, order, price=None):
        order.action_create_invoice()
        bill = order.invoice_ids.filtered(lambda m: m.state == "draft")
        bill.invoice_date = fields.Date.today()
        if price is not None:
            bill.invoice_line_ids.price_unit = price
        bill.action_post()
        return bill

    def _invoice(self, order):
        invoice = order._create_invoices(final=True)
        invoice.action_post()
        return invoice

    def _return(self, picking, qty):
        wizard = self.env["stock.return.picking"].with_context(
            active_id=picking.id, active_model="stock.picking").create({})
        wizard.product_return_moves.quantity = qty
        returned = self.env["stock.picking"].browse(wizard.action_create_returns()["res_id"])
        returned.button_validate()
        self.assertEqual(returned.state, "done")
        return returned

    def _credit_note(self, move):
        wizard = self.env["account.move.reversal"].with_context(
            active_model="account.move", active_ids=move.ids).create({"journal_id": move.journal_id.id})
        refund = self.env["account.move"].browse(wizard.refund_moves()["res_id"])
        refund.invoice_date = fields.Date.today()
        refund.action_post()
        return refund

    def _balance(self, account):
        self.env.flush_all()
        return self.company.currency_id.round(sum(self.env["account.move.line"].search([
            ("account_id", "=", account.id), ("parent_state", "=", "posted"),
            ("company_id", "=", self.company.id),
        ]).mapped("balance")))

    def assertBalances(self, **expected):
        for name, value in expected.items():
            self.assertAlmostEqual(self._balance(getattr(self, name + "_account")), value, 2, name)

    def assertClosingEmpty(self):
        """Odoo's own closing entry has nothing left to correct."""
        self.env.flush_all()
        self.assertFalse(self.company._action_close_stock_valuation())

    # -------------------------------------------------------------------- setup

    def test_setup_accounts(self):
        self.assertEqual(self.stock_account, self.company.account_stock_valuation_id)
        self.assertEqual(self.input_account.account_type, "liability_current")
        self.assertIn("Stock Input", self.input_account.name)
        self.assertIn("Inventory Loss", self.loss_account.name)
        accounts = self.input_account | self.output_account | self.wip_account | self.loss_account
        self.assertEqual(len(accounts), 4)

    def test_category_accounts_are_company_dependent(self):
        category = self.categories["average"]
        category.property_stock_input_account_id = self.input_account
        other = self.setup_other_company()
        self.assertFalse(category.with_company(other["company"]).property_stock_input_account_id)

    # ----------------------------------------------------------------- purchase

    def test_purchase_uom_discount(self):
        product = self._product()
        order = self._purchase(product, 1, 120, discount=50, product_uom_id=self.env.ref("uom.product_uom_dozen").id)
        self.assertBalances(stock=60, input=-60)
        self._bill(order)
        self.assertBalances(stock=60, input=0, cogs=0)
        self.assertClosingEmpty()

    def test_purchase_currency(self):
        currency = self.setup_other_currency("EUR", rates=[("2016-01-01", 0.5)])
        product = self._product()
        order = self.env["purchase.order"].create({
            "partner_id": self.partner_a.id, "currency_id": currency.id,
            "order_line": [Command.create({
                "product_id": product.id, "product_qty": 10, "price_unit": 10, "tax_ids": False})],
        })
        order.button_confirm()
        order.picking_ids.button_validate()
        self.assertBalances(stock=200, input=-200)
        self._bill(order)
        self.assertBalances(stock=200, input=0, cogs=0)

    def test_bill_price_difference(self):
        """6 of 10 units still in stock: 60% of the difference goes to the stock."""
        product = self._product("fifo")
        order = self._purchase(product, 10, 10)
        self._sale(product, 4)
        bill = self._bill(order, price=12)
        self.assertBalances(stock=72, output=40, input=0, cogs=8)
        # Back to draft, then posted at the original price.
        bill.button_draft()
        self.assertBalances(stock=60, input=-100, cogs=0)
        bill.invoice_line_ids.price_unit = 10
        bill.action_post()
        self.assertBalances(stock=60, input=0, cogs=0)
        self.assertClosingEmpty()

    def test_bill_before_receipt(self):
        product = self._product(purchase_method="purchase")
        order = self._purchase(product, 10, 10, receive=False)
        self._bill(order, price=11)
        self.assertBalances(input=110, stock=0)
        order.picking_ids.button_validate()
        self.assertBalances(input=0, stock=110, cogs=0)

    def test_standard_price_variance(self):
        product = self._product("standard", cost=10)
        order = self._purchase(product, 10, 12)
        self.assertBalances(stock=100, input=-100)
        self._bill(order)
        self.assertBalances(stock=100, input=0, cogs=20)
        self.assertClosingEmpty()

    def test_purchase_return(self):
        product = self._product()
        order = self._purchase(product, 10, 10)
        bill = self._bill(order)
        self._return(order.picking_ids, 10)
        self.assertBalances(stock=0, input=100)
        self._credit_note(bill)
        self.assertBalances(stock=0, input=0, cogs=0)

    def test_quantity_correction(self):
        product = self._product()
        order = self._purchase(product, 10, 10)
        order.picking_ids.move_ids.move_line_ids.quantity = 8
        self.assertBalances(stock=80, input=-80)

    # --------------------------------------------------------------------- sale

    def test_sale_flow_and_reset_to_draft(self):
        product = self._product()
        self._purchase(product, 10, 10)
        order = self._sale(product, 4)
        self.assertBalances(stock=60, output=40, cogs=0)
        invoice = self._invoice(order)
        self.assertBalances(stock=60, output=0, cogs=40)
        invoice.button_draft()
        self.assertBalances(output=40, cogs=0)
        invoice.action_post()
        self.assertBalances(output=0, cogs=40)

    def test_sale_uom(self):
        product = self._product()
        self._purchase(product, 24, 5)
        order = self._sale(product, 1, product_uom_id=self.env.ref("uom.product_uom_dozen").id)
        self._invoice(order)
        self.assertBalances(stock=60, output=0, cogs=60)

    def test_fifo_partial_invoices(self):
        product = self._product("fifo")
        self._purchase(product, 5, 10)
        self._purchase(product, 5, 20)
        order = self._sale(product, 10, deliver=False)
        self._deliver(order.picking_ids, 5)
        self._invoice(order)
        self.assertBalances(output=0, cogs=50)
        self._deliver(order.picking_ids.filtered(lambda p: p.state != "done"), 5)
        self._invoice(order)
        self.assertBalances(stock=0, output=0, cogs=150)

    def test_invoice_before_delivery(self):
        product = self._product("fifo", invoice_policy="order")
        self._purchase(product, 5, 10)
        order = self._sale(product, 5, deliver=False)
        self._invoice(order)
        self.assertBalances(output=-50, cogs=50)
        order.picking_ids.button_validate()
        self.assertBalances(stock=0, output=0, cogs=50)

    def test_sale_return_credit_note(self):
        product = self._product()
        self._purchase(product, 10, 10)
        order = self._sale(product, 10)
        invoice = self._invoice(order)
        self._return(order.picking_ids, 4)
        self.assertBalances(stock=40, output=-40, cogs=100)
        self._invoice(order)  # credit note for the 4 returned units
        self.assertBalances(stock=40, output=0, cogs=60)
        self.assertTrue(invoice)
        self.assertClosingEmpty()

    def test_dropship(self):
        if "stock_dropshipping" not in self.env.registry._init_modules:
            self.skipTest("stock_dropshipping is not installed")
        product = self._product(route_ids=[Command.set(
            self.env.ref("stock_dropshipping.route_drop_shipping").ids)], seller_ids=[Command.create({
                "partner_id": self.partner_a.id, "price": 30})])
        sale = self._sale(product, 2, deliver=False)
        purchase = sale._get_purchase_orders()
        purchase.button_confirm()
        purchase.picking_ids.button_validate()
        self.assertEqual(purchase.picking_ids.state, "done")
        self.assertBalances(stock=0, output=60, input=-60)
        self._invoice(sale)
        self.assertBalances(output=0, cogs=60)
        self._bill(purchase, price=35)
        self.assertBalances(stock=0, output=0, input=0, cogs=70)

    def test_kit(self):
        component = self._product()
        self._purchase(component, 10, 10)
        kit = self._product(name="Kit", is_storable=False)
        self.env["mrp.bom"].create({
            "product_tmpl_id": kit.product_tmpl_id.id, "type": "phantom",
            "bom_line_ids": [Command.create({"product_id": component.id, "product_qty": 2})],
        })
        order = self._sale(kit, 3)
        self.assertBalances(stock=40, output=60)
        self._invoice(order)
        self.assertBalances(output=0, cogs=60)

    # ---------------------------------------------------- inventory, scrap, MRP

    def test_inventory_count_and_scrap(self):
        product = self._product()
        self._purchase(product, 10, 10)
        quant = self.env["stock.quant"].with_context(inventory_mode=True)
        for counted, stock in ((7, 70), (9, 90)):
            quant.create({
                "product_id": product.id, "location_id": self.warehouse.lot_stock_id.id,
                "inventory_quantity": counted,
            }).action_apply_inventory()
            self.assertBalances(stock=stock, loss=100 - stock)
        self.env["stock.scrap"].create({"product_id": product.id, "scrap_qty": 2}).action_validate()
        self.assertBalances(stock=70, loss=30)
        self.assertClosingEmpty()

    def test_manufacturing(self):
        component = self._product()
        self._purchase(component, 10, 10)
        finished = self._product(name="Finished")
        production = self.env["mrp.production"].create({
            "product_id": finished.id, "product_qty": 2,
            "move_raw_ids": [Command.create({"product_id": component.id, "product_uom_qty": 6})],
        })
        production.action_confirm()
        production.qty_producing = 2
        production.move_raw_ids.write({"quantity": 6, "picked": True})
        production.button_mark_done()
        self.assertEqual(production.state, "done")
        self.assertIn("MFG-IN", production.move_raw_ids.valuation_move_id.ref)
        self.assertIn("MFG-OUT", production.move_finished_ids.valuation_move_id.ref)
        self.assertEqual(production.move_raw_ids.valuation_posted_value, 60)
        self.assertEqual(production.move_finished_ids.valuation_posted_value, 60)
        self.assertBalances(stock=100, wip=0)

    # ------------------------------------------------------------- landed costs

    def test_landed_cost_partly_sold(self):
        product = self._product("fifo")
        order = self._purchase(product, 10, 10)
        self._sale(product, 4)
        freight = self.env["product.product"].create({
            "name": "Freight", "type": "service", "landed_cost_ok": True,
            "property_account_expense_id": self.cogs_account.id})
        cost = self.env["stock.landed.cost"].create({
            "picking_ids": [Command.set(order.picking_ids.ids)],
            "cost_lines": [Command.create({
                "name": "Freight", "product_id": freight.id, "price_unit": 50, "split_method": "equal",
                "account_id": self.cogs_account.id})],
        })
        cost.button_validate()
        self.assertEqual(len(cost.valuation_move_ids), 1)
        self.assertBalances(stock=90, cogs=-30)
        self._bill(order)
        self.assertBalances(stock=90, input=0, cogs=-30)
        self.assertClosingEmpty()

    # ------------------------------------------------------------------- guards

    def test_perpetual_category_is_left_to_odoo(self):
        product = self._product()
        self.categories["average"].property_valuation = "real_time"
        order = self._purchase(product, 10, 10)
        self._bill(order)
        self._invoice(self._sale(product, 4))
        self.assertFalse(self.env["account.move"].search([
            "|", ("valuation_origin_id", "!=", False), ("ref", "=like", "GR/%"),
            ("company_id", "=", self.company.id)]))
        self.assertBalances(input=0, output=0)

    def test_consumable_and_disabled(self):
        self._purchase(self._product(is_storable=False), 10, 10)
        self.company.custom_stock_valuation_enabled = False
        order = self._purchase(self._product(), 10, 10)
        self.assertBalances(stock=0, input=0)
        # Received while the engine was off: the bill has nothing to clear.
        self.company.custom_stock_valuation_enabled = True
        self._bill(order)
        self.assertBalances(input=0)

    def test_warehouse_user(self):
        user = self.env["res.users"].create({
            "name": "Warehouse", "login": "csv_warehouse_user",
            "company_id": self.company.id, "company_ids": [Command.set(self.company.ids)],
            "group_ids": [Command.set(self.env.ref("stock.group_stock_user").ids)],
        })
        order = self._purchase(self._product(), 10, 10, receive=False)
        self.env.flush_all()
        self.env.invalidate_all()
        order.picking_ids.with_user(user).button_validate()
        self.assertBalances(stock=100, input=-100)
