{
    "name": "Automated Stock Valuation Engine",
    "version": "20.0.1.0.0",
    "summary": "Journal entries at every stock move: GR/IR, COGS, WIP, inventory loss and landed costs",
    "description": """
Automated Stock Valuation Engine
================================
Adds a third method to the Inventory Valuation of the product categories:

- Periodic (at closing): standard Odoo
- Perpetual (at invoicing): standard Odoo
- Perpetual (at stock move): a journal entry when the goods actually move

The three methods can be used side by side in the same company.

What the new method posts:

- Purchase: goods received / invoice received (GR/IR) clearing
- Sale: interim account on delivery, cost of goods sold on invoice
- Manufacturing: components, work centers, subcontracting and finished goods through a WIP account
- Inventory counts and scrap
- Landed costs
- Returns, dropshipping and multi-currency
    """,
    "category": "Inventory/Inventory",
    "author": "Abdelrahman Ashraf",
    "website": "https://www.linkedin.com/in/abdelrahman-ashraf-ahmed-ahmed/",
    "license": "LGPL-3",
    "images": ["static/description/banner.png"],
    "depends": [
        "sale_management",
        "sale_stock",
        "purchase_stock",
        "mrp_account",
        "stock_landed_costs",
    ],
    "data": [
        "views/res_config_settings_views.xml",
        "views/product_category_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
    "application": False,
    "auto_install": False,
}
