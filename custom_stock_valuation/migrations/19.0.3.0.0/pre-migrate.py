from odoo.tools.sql import column_exists, rename_column, table_columns

CATEGORY_COLUMNS = (
    "property_stock_input_account_id",
    "property_stock_output_account_id",
    "property_production_account_id",
    "property_inventory_loss_account_id",
)


def migrate(cr, version):
    """The category accounts become company-dependent (integer -> jsonb)."""
    columns = table_columns(cr, "product_category")
    for name in CATEGORY_COLUMNS:
        if name in columns and columns[name]["udt_name"] != "jsonb":
            rename_column(cr, "product_category", name, f"{name}_v2")
    if column_exists(cr, "res_company", "property_stock_valuation_account_id"):
        rename_column(cr, "res_company", "property_stock_valuation_account_id", "csv_valuation_account_v2")
