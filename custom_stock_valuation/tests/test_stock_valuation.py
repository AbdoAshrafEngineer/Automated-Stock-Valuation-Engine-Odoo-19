from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class StockValuationCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids += (
            cls.env.ref("stock.group_stock_manager")
            + cls.env.ref("sales_team.group_sale_manager")
            + cls.env.ref("purchase.group_purchase_manager")
            + cls.env.ref("mrp.group_mrp_manager")
            + cls.env.ref("account.group_account_manager")
        )
        cls.company = cls.env.company
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.stock_account = cls.company.account_stock_valuation_id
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
                "property_valuation": "stock_move",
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
        returned = picking._create_return()
        returned.move_ids.product_uom_qty = qty
        returned.action_confirm()
        returned.move_ids.write({"quantity": qty, "picked": True})
        returned.with_context(skip_backorder=True).button_validate()
        self.assertEqual(returned.state, "done")
        return returned

    def _produce(self, finished, component, component_qty, qty=1, **values):
        production = self.env["mrp.production"].create({
            "product_id": finished.id, "product_qty": qty,
            "move_raw_ids": [Command.create({"product_id": component.id, "product_uom_qty": component_qty})],
            **values,
        })
        production.action_confirm()
        production.qty_producing = qty
        production.move_raw_ids.write({"quantity": component_qty, "picked": True})
        return production

    def _credit_note(self, move, **line_values):
        wizard = self.env["account.move.reversal"].with_context(
            active_model="account.move", active_ids=move.ids).create({"journal_id": move.journal_id.id})
        refund = self.env["account.move"].browse(wizard.refund_moves()["res_id"])
        refund.invoice_date = fields.Date.today()
        if line_values:
            values = {"price_unit": line_values.pop("price")} if "price" in line_values else {}
            refund.invoice_line_ids.write({**values, **line_values})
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

    def _reset(self, picking):
        """Set a done transfer back to draft."""
        picking.move_ids._action_reset_to_draft()

    def assertClosingEmpty(self):
        """Odoo's own closing entry has nothing left to correct."""
        self.env.flush_all()
        self.assertFalse(self.company._action_close_stock_valuation())


@tagged("post_install", "-at_install")
class TestStockValuation(StockValuationCommon):

    # -------------------------------------------------------------------- setup

    def test_setup_accounts(self):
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
        order = self._purchase(product, 1, 120, discount=50, uom_id=self.env.ref("uom.product_uom_dozen").id)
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
        self.assertBalances(stock=72, output=48, input=0, cogs=0)
        # Back to draft, then posted at the original price.
        bill.button_draft()
        self.assertBalances(stock=60, output=40, input=-100, cogs=0)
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
        self.assertBalances(stock=100, input=-120, cogs=20)
        bill = self._bill(order, price=13)
        self.assertBalances(stock=100, input=0, cogs=30)
        bill.button_draft()
        self.assertBalances(stock=100, input=-120, cogs=20)
        bill.action_post()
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
        scrap = self.env["stock.move"].create({
            "product_id": product.id, "product_uom_qty": 2, "quantity": 2, "is_scrap": True, "picked": True,
            "location_id": self.warehouse.lot_stock_id.id,
            "location_dest_id": self.company.scrap_location_id.id,
        })
        scrap._action_done()
        self.assertIn("SCRAP/", scrap.valuation_move_id.ref)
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
        self.assertBalances(stock=90, output=60, cogs=-50)
        self._bill(order)
        self.assertBalances(stock=90, output=60, input=0, cogs=-50)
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

    def test_consumable(self):
        self._purchase(self._product(is_storable=False), 10, 10)
        self.assertBalances(stock=0, input=0)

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

    # ---------------------------------------------------------- Odoo 20 behaviour

    def test_past_cost_change_reaches_invoiced_goods(self):
        """The bill changes the cost of goods that are already sold and invoiced."""
        for method in ("average", "fifo"):
            with self.subTest(method=method):
                before = {n: self._balance(getattr(self, n + "_account")) for n in ("stock", "output", "input", "cogs")}
                product = self._product(method)
                order = self._purchase(product, 10, 10)
                self._invoice(self._sale(product, 4))
                self._bill(order, price=15)
                self.assertBalances(
                    stock=before["stock"] + 90, output=before["output"], input=before["input"],
                    cogs=before["cogs"] + 60)
        self.assertClosingEmpty()

    def test_reset_receipt_to_draft(self):
        product = self._product()
        order = self._purchase(product, 10, 10)
        picking = order.picking_ids
        self._reset(picking)
        self.assertBalances(stock=0, input=0)
        self.assertFalse(picking.move_ids.is_valuation_tracked)
        picking.move_ids.write({"quantity": 6, "picked": True})
        picking.move_ids._action_done()
        self.assertBalances(stock=60, input=-60)

    def test_reset_invoiced_delivery_to_draft(self):
        product = self._product()
        self._purchase(product, 10, 10)
        order = self._sale(product, 4)
        self._invoice(order)
        self._reset(order.picking_ids)
        self.assertBalances(stock=100, output=-40, cogs=40)
        order.picking_ids.move_ids.write({"quantity": 4, "picked": True})
        order.picking_ids.move_ids._action_done()
        self.assertBalances(stock=60, output=0, cogs=40)

    def test_manual_value_goes_to_the_variance(self):
        product = self._product()
        order = self._purchase(product, 10, 10)
        order.picking_ids.move_ids.value_manual = 130
        self.assertBalances(stock=130, input=-100, cogs=-30)
        self._bill(order)
        self.assertBalances(stock=130, input=0, cogs=-30)

    # ------------------------------------------------------------- purchase cases

    def test_partial_receipts_and_bills_without_rounding_residue(self):
        product = self._product()
        order = self._purchase(product, 3, 33.33, receive=False)
        for _index in range(3):
            picking = order.picking_ids.filtered(lambda p: p.state not in ("done", "cancel"))
            self._deliver(picking, 1)
        self._bill(order, price=33.337)
        self.assertBalances(input=0)
        self.assertClosingEmpty()

    def test_partial_bill(self):
        product = self._product()
        order = self._purchase(product, 10, 10)
        order.action_create_invoice()
        bill = order.invoice_ids
        bill.invoice_date = fields.Date.today()
        bill.invoice_line_ids.write({"quantity": 4, "price_unit": 12})
        bill.action_post()
        self.assertBalances(stock=108, input=-60)
        self._bill(order, price=12)
        self.assertBalances(stock=120, input=0)

    def test_discount_credit_note_leaves_the_goods_received_account(self):
        product = self._product()
        bill = self._bill(self._purchase(product, 10, 10))
        refund = self._credit_note(bill, price=1)
        self.assertEqual(refund.amount_total, 10)
        self.assertBalances(input=0)

    def test_credit_note_before_return(self):
        product = self._product()
        order = self._purchase(product, 10, 10)
        bill = self._bill(order)
        self._credit_note(bill, quantity=4)
        self.assertBalances(input=0)
        self._return(order.picking_ids, 4)
        self.assertBalances(stock=60, input=0)

    def test_return_credited_at_another_price(self):
        product = self._product()
        order = self._purchase(product, 10, 10)
        bill = self._bill(order)
        self._return(order.picking_ids, 10)
        self._credit_note(bill, price=9)
        self.assertBalances(stock=0, input=0, cogs=10)

    def test_non_deductible_tax(self):
        tax = self.percent_tax(10, type_tax_use="purchase", invoice_repartition_line_ids=[
            Command.create({"repartition_type": "base"}), Command.create({"repartition_type": "tax"})])
        product = self._product()
        order = self._purchase(product, 10, 10, tax_ids=[Command.set(tax.ids)])
        self.assertBalances(stock=110, input=-110)
        self._bill(order)
        self.assertBalances(stock=110, input=0, cogs=0)

    def test_two_orders_in_one_bill(self):
        product = self._product()
        orders = self._purchase(product, 5, 10) + self._purchase(product, 5, 20)
        orders.action_create_invoice()
        bill = orders.invoice_ids
        bill.invoice_date = fields.Date.today()
        bill.action_post()
        self.assertBalances(stock=150, input=0, cogs=0)

    # ----------------------------------------------------------------- sale cases

    def test_draft_of_one_of_two_invoices(self):
        product = self._product("fifo")
        self._purchase(product, 5, 10)
        self._purchase(product, 5, 20)
        order = self._sale(product, 10, deliver=False)
        self._deliver(order.picking_ids, 5)
        first = self._invoice(order)
        self._deliver(order.picking_ids.filtered(lambda p: p.state not in ("done", "cancel")), 5)
        self._invoice(order)
        first.button_draft()
        self.assertBalances(output=75, cogs=75)
        first.action_post()
        self.assertBalances(output=0, cogs=150)

    def test_full_reversal_of_invoice(self):
        product = self._product()
        self._purchase(product, 10, 10)
        order = self._sale(product, 4)
        invoice = self._invoice(order)
        self.env["account.move.reversal"].with_context(
            active_model="account.move", active_ids=invoice.ids,
        ).create({"journal_id": invoice.journal_id.id}).modify_moves()
        self.assertBalances(output=40, cogs=0)

    def test_direct_invoice_and_credit_note(self):
        product = self._product(cost=7)
        invoice = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": self.partner_a.id,
            "invoice_line_ids": [Command.create({
                "product_id": product.id, "quantity": 2, "price_unit": 20, "tax_ids": False})]})
        invoice.action_post()
        self.assertBalances(output=-14, cogs=14)
        product.standard_price = 9
        self._credit_note(invoice)
        self.assertBalances(output=0, cogs=0)

    # -------------------------------------------------------------- manufacturing

    def _workcenter_production(self, finished):
        component = self._product(name="Component")
        self._purchase(component, 10, 10)
        workcenter = self.env["mrp.workcenter"].create({"name": "Assembly", "costs_hour": 60})
        production = self._produce(finished, component, 5, workorder_ids=[Command.create({
            "name": "Assemble", "workcenter_id": workcenter.id})])
        production.workorder_ids.duration = 30
        production.button_mark_done()
        self.assertEqual(production.state, "done")
        return production

    def test_work_center_cost(self):
        finished = self._product(name="Finished")
        production = self._workcenter_production(finished)
        self.assertEqual(finished.total_value, 80)
        self.assertBalances(stock=130, wip=0, cogs=-30)
        self.assertClosingEmpty()
        production.action_reset_to_draft()
        self.assertBalances(stock=100, wip=0, cogs=0)

    def test_production_at_standard_price(self):
        finished = self._product("standard", cost=100, name="Finished")
        self._workcenter_production(finished)
        self.assertBalances(stock=150, wip=0, cogs=-50)

    def test_by_product(self):
        component, finished = self._product(name="Component"), self._product(name="Finished")
        by_product = self._product("fifo", name="By-product")
        self._purchase(component, 10, 10)
        production = self._produce(finished, component, 10, move_byproduct_ids=[Command.create({
            "product_id": by_product.id, "product_uom_qty": 1, "cost_share": 25})])
        production.move_byproduct_ids.write({"quantity": 1, "picked": True})
        production.button_mark_done()
        self.assertEqual((finished.total_value, by_product.total_value), (75, 25))
        self.assertBalances(stock=100, wip=0)

    def test_component_bill_reaches_the_finished_goods(self):
        component, finished = self._product("fifo", name="Component"), self._product("fifo", name="Finished")
        order = self._purchase(component, 10, 10)
        self._produce(finished, component, 10).button_mark_done()
        self._bill(order, price=12)
        self.assertEqual(finished.total_value, 120)
        self.assertBalances(stock=120, wip=0, input=0)

    # --------------------------------------------------------------------- others

    def test_consigned_goods_are_not_valued(self):
        product = self._product(cost=10)
        picking = self.env["stock.picking"].create({
            "picking_type_id": self.warehouse.in_type_id.id, "owner_id": self.partner_a.id,
            "location_id": self.env.ref("stock.stock_location_suppliers").id,
            "location_dest_id": self.warehouse.lot_stock_id.id,
            "move_ids": [Command.create({
                "product_id": product.id, "product_uom_qty": 5,
                "location_id": self.env.ref("stock.stock_location_suppliers").id,
                "location_dest_id": self.warehouse.lot_stock_id.id})],
        })
        picking.action_confirm()
        picking.button_validate()
        self.assertEqual(picking.state, "done")
        self.assertBalances(stock=0, input=0)

    def test_internal_transfer_posts_nothing(self):
        product = self._product()
        self._purchase(product, 10, 10)
        shelf = self.env["stock.location"].create({
            "name": "Shelf", "location_id": self.warehouse.lot_stock_id.id})
        move = self.env["stock.move"].create({
            "product_id": product.id, "product_uom_qty": 5, "quantity": 5, "picked": True,
            "location_id": self.warehouse.lot_stock_id.id, "location_dest_id": shelf.id})
        move._action_done()
        self.assertEqual(move.state, "done")
        self.assertFalse(move.valuation_move_id)

    def test_locked_period(self):
        """A change of cost in a locked period is posted today."""
        product = self._product()
        order = self._purchase(product, 10, 10)
        entry = order.picking_ids.move_ids.valuation_move_id
        self.assertEqual(
            self.company._csv_get_open_date(entry.date), entry.date)
        self.company.fiscalyear_lock_date = fields.Date.subtract(fields.Date.today(), days=5)
        self.assertEqual(
            self.company._csv_get_open_date(fields.Date.subtract(fields.Date.today(), days=10)),
            fields.Date.today())

    def test_account_of_parent_category(self):
        account = self.input_account.copy({"name": "Parent input", "code": "PARINP"})
        parent = self.env["product.category"].create({
            "name": "Parent", "property_stock_input_account_id": account.id})
        self.categories["average"].parent_id = parent
        self._purchase(self._product(), 10, 10)
        self.assertEqual(self._balance(account), -100)

    def test_lot_valuation(self):
        product = self._product(tracking="lot", lot_valuated=True)
        lots = self.env["stock.lot"].create([{"name": n, "product_id": product.id} for n in ("A", "B")])
        for lot, price in zip(lots, (10, 20), strict=True):
            order = self._purchase(product, 5, price, receive=False)
            order.picking_ids.move_ids.move_line_ids.lot_id = lot
            order.picking_ids.move_ids.picked = True
            order.picking_ids.button_validate()
        self.assertBalances(stock=150)
        order = self._sale(product, 5, deliver=False)
        order.picking_ids.move_ids.move_line_ids.lot_id = lots[1]
        order.picking_ids.move_ids.picked = True
        order.picking_ids.button_validate()
        self._invoice(order)
        self.assertBalances(stock=50, output=0, cogs=100)
        self.assertClosingEmpty()

    def test_subcontracting(self):
        if "mrp_subcontracting_purchase" not in self.env.registry._init_modules:
            self.skipTest("mrp_subcontracting_purchase is not installed")
        component, finished = self._product(name="Component"), self._product(name="Finished")
        self._purchase(component, 10, 10)
        self.env["mrp.bom"].create({
            "product_tmpl_id": finished.product_tmpl_id.id, "type": "subcontract",
            "subcontractor_ids": [Command.set(self.partner_a.ids)],
            "bom_line_ids": [Command.create({"product_id": component.id, "product_qty": 2})],
        })
        self.env["stock.quant"]._update_available_quantity(
            component, self.partner_a.with_company(self.company).property_stock_subcontractor, 10)
        order = self._purchase(finished, 3, 25)
        self.assertEqual(finished.total_value, 135)
        self.assertBalances(input=-175, wip=0)
        self._bill(order)
        self.assertBalances(input=-100, wip=0)

    def test_point_of_sale_cost(self):
        if "pos_stock" not in self.env.registry._init_modules:
            self.skipTest("pos_stock is not installed")
        product = self._product()
        self._purchase(product, 10, 10)
        self.env.user.group_ids += self.env.ref("point_of_sale.group_pos_manager")
        config = self.env["pos.config"].create({"name": "Shop"})
        config.open_ui()
        customers = self.env.ref("stock.stock_location_customers")
        picking = self.env["stock.picking"].create({
            "picking_type_id": self.warehouse.out_type_id.id, "pos_session_id": config.current_session_id.id,
            "location_id": self.warehouse.lot_stock_id.id, "location_dest_id": customers.id,
            "move_ids": [Command.create({
                "product_id": product.id, "product_uom_qty": 3, "location_id": self.warehouse.lot_stock_id.id,
                "location_dest_id": customers.id})],
        })
        picking.action_confirm()
        picking.move_ids.write({"quantity": 3, "picked": True})
        picking.move_ids._action_done()
        self.assertBalances(stock=70, output=0, cogs=30)

    def test_dropship_return(self):
        if "stock_dropshipping" not in self.env.registry._init_modules:
            self.skipTest("stock_dropshipping is not installed")
        product = self._product(route_ids=[Command.set(
            self.env.ref("stock_dropshipping.route_drop_shipping").ids)], seller_ids=[Command.create({
                "partner_id": self.partner_a.id, "price": 30})])
        sale = self._sale(product, 2, deliver=False)
        purchase = sale._get_purchase_orders()
        purchase.button_confirm()
        purchase.picking_ids.button_validate()
        self._invoice(sale)
        bill = self._bill(purchase)
        self._return(purchase.picking_ids, 2)
        self._invoice(sale)
        self._credit_note(bill)
        self.assertBalances(stock=0, output=0, input=0, cogs=0)

    def test_purchase_of_a_kit(self):
        if "purchase_mrp" not in self.env.registry._init_modules:
            self.skipTest("purchase_mrp is not installed")
        component = self._product()
        kit = self._product(name="Kit")
        self.env["mrp.bom"].create({
            "product_tmpl_id": kit.product_tmpl_id.id, "type": "phantom",
            "bom_line_ids": [Command.create({"product_id": component.id, "product_qty": 2})],
        })
        order = self._purchase(kit, 3, 20)
        self.assertBalances(stock=60, input=-60)
        self._bill(order, price=22)
        self.assertBalances(stock=66, input=0, cogs=0)

    def test_customer_return_not_refunded(self):
        """The goods come back for free: their cost is no longer an expense."""
        for invoice_first in (True, False):
            with self.subTest(invoice_first=invoice_first):
                product = self._product()
                self._purchase(product, 10, 10)
                order = self._sale(product, 4)
                if invoice_first:
                    self._invoice(order)
                returned = order.picking_ids._create_return()
                returned.move_ids.write({"product_uom_qty": 1, "to_refund": False})
                returned.action_confirm()
                returned.move_ids.write({"quantity": 1, "picked": True})
                returned.with_context(skip_backorder=True).button_validate()
                if not invoice_first:
                    self._invoice(order)
                self.assertBalances(output=0)
                self.assertEqual(sum(order.order_line.invoice_lines.mapped("valuation_amount")), 30)

    def test_unit_cost_with_many_decimals(self):
        """The difference between two amounts is a rounded one, and never leaves a cent."""
        product = self._product()
        self._bill(self._purchase(product, 7, 1.43))
        self._bill(self._purchase(product, 3, 2.22))
        orders = [self._sale(product, 1) for _index in range(4)]
        for order in orders:
            self._return(order.picking_ids, 1)
        self.assertBalances(output=0)
        for order in orders:
            self.assertFalse(order.order_line.invoice_lines)

    def test_sale_before_purchase(self):
        """Odoo re-evaluates the goods sold before their receipt with FIFO, but not with the average
        cost: as with the standard valuation, the closing entry posts the difference."""
        for method, difference in (("average", 40), ("fifo", 0)):
            with self.subTest(method=method):
                product = self._product(method)
                order = self._sale(product, 4, deliver=False)
                order.picking_ids.move_ids.write({"quantity": 4, "picked": True})
                order.picking_ids.button_validate()
                self._invoice(order)
                self._bill(self._purchase(product, 10, 10))
                self.assertBalances(output=0, input=0)
                self.env.flush_all()
                entries = self.env["account.move.line"].search([
                    ("account_id", "=", self.stock_account.id), ("product_id", "=", product.id)])
                self.assertEqual(sum(entries.mapped("balance")) - product.total_value, difference)
        self.company.action_close_stock_valuation(auto_post=True)
        self.assertClosingEmpty()

    def test_repair_parts(self):
        if "repair" not in self.env.registry._init_modules:
            self.skipTest("repair is not installed")
        part = self._product()
        self._purchase(part, 10, 10)
        repair = self.env["repair.order"].create({
            "product_id": self._product(name="Laptop", is_storable=False).id,
            "partner_id": self.partner_a.id,
            "move_ids": [Command.create({
                "product_id": part.id, "product_uom_qty": 2, "repair_line_type": "add"})],
        })
        repair.action_validate()
        repair.move_ids.write({"quantity": 2, "picked": True})
        repair.action_repair_done()
        self.assertBalances(stock=80, wip=0, cogs=20)
