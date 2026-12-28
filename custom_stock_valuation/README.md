# Automated Stock Valuation Engine (Odoo 19)

Odoo 19 values inventory at closing (periodic) or at invoicing (perpetual). This module posts a
journal entry when the goods actually move, with interim accounts for goods received but not billed
and goods delivered but not invoiced.

Demo: https://www.youtube.com/watch?v=XohD6VEksXQ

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

1. Install the module. It reuses the stock and expense accounts of the chart, creates the missing
   ones, and never replaces an account that is already set.
2. Check the accounts in *Invoicing > Configuration > Settings > Automated Stock Valuation*.
3. Set **Inventory Valuation** (not Costing Method) to **Periodic (at closing)** on the product
   categories. Categories set to *Perpetual* are left to standard Odoo.
4. If there is already stock, post Odoo's inventory closing entry once.

An account set on the inventory loss or production location has priority over the category, which has
priority over the company.

## Limits

- Storable products only (*Track Inventory*).
- Work center costs are included in the finished goods value, but the labour expense is not posted:
  the difference stays in the WIP account.
- Manual changes of a product cost are posted by Odoo's inventory closing entry.
- Point of Sale is not covered.

## Upgrade from 19.0.2.1.0

The migration keeps the configured accounts and marks the documents already posted. It does not
correct old entries. The previous version could select unrelated accounts that used the same code
(in the generic chart: *Tax Received* for 251000, *Bank Fees* for 620000, *Fixed Asset* for 151000):
check the settings and reclassify the old balances if needed.

## Tests

    odoo-bin -d test_db -i custom_stock_valuation,stock_dropshipping \
        --test-tags /custom_stock_valuation --stop-after-init

License: LGPL-3
