# Part of Odoo. See LICENSE file for full copyright and licensing details.

{
    'name': 'Multi Channel Base',
    'version': '19.0.1.10.0',
    'category': 'Sales/Sales',
    'summary': 'Odoo master for external ecom channels (order push + stock pull)',
    'description': """
Central ERP hub: external shops (WibuStore, OnlineMarket, Airline)
push orders in, pull stock out. Odoo owns product/stock/accounting.
    """,
    'depends': ['sale_management', 'sale_stock', 'stock', 'account', 'mail_bot'],
    'data': [
        'security/ir.model.access.csv',
        'security/channel_rules.xml',
        'security/hub_insights_security.xml',
        'data/channel_seed.xml',
        'data/channel_cron.xml',
        'views/sale_channel_views.xml',
        'views/channel_ops_views.xml',
        'views/shop_report_views.xml',
        'views/channel_hub_views.xml',
        'views/hub_insights_views.xml',
        'views/discuss_bot_views.xml',
        'wizard/channel_map_import_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'multi_channel_base/static/src/revenue/*',
            'multi_channel_base/static/src/hub/*',
            'multi_channel_base/static/src/hub_insights/*',
        ],
    },
    'installable': True,
    'application': False,
    'author': 'Custom',
    'license': 'LGPL-3',
}
