def post_init_hook(env):
    """Fill in the accounts of the companies that already have a chart of accounts.

    Companies whose chart is loaded later are handled by
    ``account.chart.template._post_load_data``.
    """
    env["res.company"].search([("chart_template", "!=", False), ("parent_id", "=", False)])._csv_setup_accounts()
