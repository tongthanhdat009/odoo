from odoo import models
from odoo.http import request


class ChannelMenu(models.Model):
    _inherit = 'ir.ui.menu'

    def _channel_menu_companies(self):
        if not request or 'allowed_company_ids' in self.env.context:
            return self.env.companies.ids
        selected = set(request.cookies.get('cids', '').split('-'))
        allowed = {str(cid): cid for cid in self.env.user._get_company_ids()}
        if not selected.issubset(allowed):
            return self.env.user.company_id.ids
        return [allowed[cid] for cid in selected]

    def load_web_menus(self, debug):
        menus = super().load_web_menus(debug)
        stock_id = self.env['ir.model.data']._xmlid_to_res_id('multi_channel_base.menu_channel_stock')
        if stock_id not in menus:
            return menus

        scope = [('company_id', 'in', self._channel_menu_companies()), ('scope_stock', '=', True)]
        if not self.env['sale.channel'].search_count(scope, limit=1):
            stock = menus.pop(stock_id)
            app = menus[stock['appID']]
            app['children'] = [mid for mid in app['children'] if mid != stock_id]
            for child in stock['children']:
                menus.pop(child, None)
        return menus
