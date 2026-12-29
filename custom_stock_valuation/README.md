# Automated Stock Valuation Engine (Odoo 19)

Adds a third method to the **Inventory Valuation** of Odoo, with interim accounts for goods received
but not billed and goods delivered but not invoiced.

| Method | The value of the stock is posted by |
|---|---|
| Periodic (at closing) | Odoo's inventory closing entry |
| Perpetual (at invoicing) | Odoo, with the vendor bill and the customer invoice |
| **Perpetual (at stock move)** | **This module, with the receipt, delivery, production, count or scrap** |

Demo: https://www.youtube.com/watch?v=N3dWU1puGzQ

## Entries

| When you validate | Debit | Credit | Reference |
|---|---|---|---|
| Purchase receipt | Stock Valuation | Stock Input (GR/IR) | `GR/` |
| Vendor bill | Stock Input (GR/IR) | Account of the bill line | `GRIR/CLR/` |
| Bill price difference | Stock Valuation / COGS | Stock Input (GR/IR) | `DIFF/` |
| Delivery | Stock Output (Interim) | Stock Valuation | `DO/` |
| Customer invoice | Cost of Goods Sold | Stock Output (Interim) | `COGS/` |
| Component consumption | Production / WIP | Stock Valuation | `MFG-IN/` |
| Finished goods | Stock Valuation | Production / WIP | `MFG-OUT/` |
| Inventory count, scrap | Inventory Loss | Stock Valuation | `INV-ADJ/`, `SCRAP/` |
| Landed cost | Stock Valuation | Account of the cost line | `LC/` |
| Dropshipping | Stock Output (Interim) | Stock Input (GR/IR) | `DROP/` |

Returns (`RET/`, `PRET/`, `DROP-RET/`) and credit notes post the opposite entry.

## Setup

1. Install the module. It creates the interim accounts that are missing and never replaces an account
   that is already set. It does not change the method of any category.
2. Choose where the new method applies: on a product category (*Stock Valuation* page), or for the
   whole company in *Invoicing > Configuration > Settings > Inventory Valuation*.
3. If these products already have stock, post Odoo's inventory closing entry once.

An account set on the inventory loss or production location has priority over the category, which has
priority over the company.

## The three methods side by side

- One order, transfer, bill, invoice or manufacturing order may have products of the three methods.
- The closing entry of Odoo has nothing to correct for the products posted at stock move, and the
  accruals of Odoo ignore them.
- **Changing the method** of a category only affects the next operations. What the engine has started
  it finishes: the bill, the invoice, the return and the late cost corrections of a move that it posted
  still clear the interim accounts. The operations started with another method stay with that method.
- After a change of method, post the inventory closing entry: it aligns the ledger with the stock.
- Uninstalling the module sets the categories back to *Periodic (at closing)*.

## Limits

- Storable products only (*Track Inventory*).
- Odoo 19 does not re-evaluate the goods already delivered or consumed. After a late bill at another
  price, or a landed cost, only the share of the goods still in stock changes the stock value; the
  rest of a price difference is an expense. Odoo's closing entry aligns the ledger if needed.
- Goods delivered before they are received have no known cost yet: Odoo's closing entry posts the
  difference, as with the standard methods.
- A manual change of a product cost is posted by Odoo's closing entry.
- Unbuild orders return the cost of the components: the labour of the original order stays in WIP.
- Do not use the *Accrued Orders* wizard for the orders posted at stock move: they are already in the
  interim accounts.

## Upgrade from 19.0.3.0.0

For the companies where *Automated Stock Valuation* was enabled, the categories *Periodic (at closing)*
become *Perpetual (at stock move)*, and the moves already posted are recognised. The companies where it
was disabled do not change. Work center costs are now posted. Try it on a copy of the database first.

## Tests

    odoo-bin -d test_db -i custom_stock_valuation,stock_dropshipping,mrp_subcontracting_purchase,repair \
        --test-tags /custom_stock_valuation --stop-after-init

License: LGPL-3
