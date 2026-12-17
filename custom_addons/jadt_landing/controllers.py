from odoo.addons.web.controllers.database import Database
from odoo.addons.web.controllers.webmanifest import WebManifest


class JadtWebManifest(WebManifest):
    def _icon_path(self):
        return 'jadt_landing/static/src/img/jadt-icon-192.png'

    def _get_webmanifest(self):
        manifest = super()._get_webmanifest()
        manifest['icons'] = [
            {'src': f'/{self._icon_path()}', 'sizes': '192x192', 'type': 'image/png'},
            {'src': '/jadt_landing/static/src/img/jadt-icon-512.png', 'sizes': '512x512', 'type': 'image/png'},
        ]
        return manifest


class JadtDatabase(Database):
    def _render_template(self, **values):
        # The standalone database selector renders outside the inherited web.layout.
        page = super()._render_template(**values)
        return page.replace('/web/static/img/favicon.ico', '/favicon.ico').replace(
            '/web/static/img/logo2.png', '/logo.png'
        )
