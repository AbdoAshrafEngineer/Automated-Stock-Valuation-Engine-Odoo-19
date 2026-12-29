def post_init_hook(env):
    """Complete the accounts of the companies. The valuation method of the categories is not
    changed: the user chooses where the new one applies."""
    env['res.company'].search([
        ('chart_template', '!=', False), ('parent_id', '=', False),
    ])._csv_setup_accounts()


def uninstall_hook(env):
    """Go back to the periodic valuation, in every company: Odoo's closing entry then takes over
    from the balance of the stock valuation account."""
    for company in env['res.company'].with_context(active_test=False).search([]):
        if company.inventory_valuation == 'stock_move':
            company.inventory_valuation = 'periodic'
        categories = env['product.category'].with_company(company).search([])
        categories.filtered(lambda c: c.property_valuation == 'stock_move').property_valuation = 'periodic'
