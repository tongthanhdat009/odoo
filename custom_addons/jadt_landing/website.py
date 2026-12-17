import base64

from odoo import api, models, tools


class Website(models.Model):
    _inherit = 'website'

    @api.model
    def _apply_jadt_brand(self):
        """Replace the initial Odoo assets on install and upgrade, preserving custom branding."""
        site = self.env.ref('website.default_website')
        with tools.file_open('jadt_landing/static/src/img/jadt-logo.png', 'rb') as image:
            logo = base64.b64encode(image.read())

        values = {}
        if site.name == 'My Website':
            values['name'] = 'JADT'
        if not site.logo or site.logo == site._default_logo():
            values['logo'] = logo
        if not site.favicon or site.favicon == site._default_favicon():
            with tools.file_open('jadt_landing/static/src/img/jadt-icon-512.png', 'rb') as image:
                values['favicon'] = base64.b64encode(image.read())
        if values:
            site.write(values)

        company = self.env.ref('base.main_company')
        if site.company_id == company and company.uses_default_logo:
            company.logo = logo
