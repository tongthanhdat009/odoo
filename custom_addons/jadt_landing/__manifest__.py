# Part of Odoo. See LICENSE file for full copyright and licensing details.

{
    'name': 'JADT Landing',
    'version': '19.0.1.0.0',
    'category': 'Website',
    'summary': 'Landing page B2B thay homepage Odoo (odoo.jadt.io.vn)',
    'description': """
    Giới thiệu dịch vụ ERP đa kênh: Odoo làm trung tâm, các shop bán hàng
    (WibuStore, OnlineMarket, Airline) đẩy đơn về và nhận tồn kho/danh mục
    đồng bộ ngược lại. CTA chính: liên hệ / đặt demo tại /contactus.
    Module tách riêng khỏi multi_channel_base để không ép cài website
    vào DB chỉ dùng ERP (test DB mc_base_* không có website).
    """,
    'depends': ['website'],
    'data': [
        'views/landing_views.xml',
        'views/auth_views.xml',
        'views/utility_views.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'jadt_landing/static/src/scss/landing.scss',
            'jadt_landing/static/src/scss/website.scss',
            'jadt_landing/static/src/js/hero_video.js',
        ],
    },
    'installable': True,
    'application': False,
    'author': 'JADT',
    'license': 'LGPL-3',
}
