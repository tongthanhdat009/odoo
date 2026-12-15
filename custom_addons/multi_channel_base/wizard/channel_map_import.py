# Part of Odoo. See LICENSE file for full copyright and licensing details.

import base64
import csv
import io

from odoo import _, fields, models
from odoo.exceptions import UserError


class ChannelMapImportLine(models.TransientModel):
    _name = 'channel.map.import.line'
    _description = 'Channel map import preview line'

    wizard_id = fields.Many2one(
        comodel_name='channel.map.import', required=True, ondelete='cascade')
    row_no = fields.Integer(required=True)
    external_sku = fields.Char()
    default_code = fields.Char()
    status = fields.Selection(
        [('ok', 'OK'), ('error', 'Error'), ('skipped', 'Skipped')],
        default='error', required=True)
    message = fields.Char()


class ChannelMapImport(models.TransientModel):
    """CSV import of (external_sku, default_code) mappings with row-by-row
    preview/validation. Never writes ambiguous rows."""
    _name = 'channel.map.import'
    _description = 'Channel SKU map CSV import'

    channel_id = fields.Many2one(
        comodel_name='sale.channel', required=True)
    csv_file = fields.Binary(required=True, help='CSV with header external_sku,default_code')
    filename = fields.Char()
    line_ids = fields.One2many(
        comodel_name='channel.map.import.line', inverse_name='wizard_id')

    def _find_products(self, code):
        return self.env['product.product'].sudo().search([
            ('default_code', '=', code),
            ('company_id', 'in', [False, self.channel_id.company_id.id]),
        ], limit=2)

    def action_preview(self):
        self.ensure_one()
        if not self.csv_file:
            raise UserError(_('Upload a CSV file first.'))
        try:
            text = base64.b64decode(self.csv_file).decode('utf-8-sig')
        except (ValueError, UnicodeDecodeError):
            raise UserError(_('File is not valid base64/UTF-8 CSV.'))
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or \
                {'external_sku', 'default_code'} - set(reader.fieldnames or []):
            raise UserError(_('CSV must have header: external_sku,default_code'))
        self.line_ids.unlink()
        seen = set()
        lines = []
        Map = self.env['channel.product.map']
        for i, row in enumerate(reader, start=2):
            sku = (row.get('external_sku') or '').strip()
            code = (row.get('default_code') or '').strip()
            status, message = 'ok', ''
            if not sku or not code:
                status, message = 'error', _('Row %d: both columns required.') % i
            elif sku in seen:
                status, message = 'error', _('Row %d: duplicate SKU in file.') % i
            else:
                seen.add(sku)
                products = self._find_products(code)
                if not products:
                    status, message = 'error', _('Unknown product default_code: %s') % code
                elif len(products) > 1:
                    status, message = 'error', _(
                        'Ambiguous default_code %s matches %d products; not imported.') % (code, len(products))
                elif Map.search([('channel_id', '=', self.channel_id.id),
                                  ('external_sku', '=', sku)], limit=1):
                    status, message = 'skipped', _('Already mapped; skipped.')
            lines.append((0, 0, {
                'row_no': i, 'external_sku': sku, 'default_code': code,
                'status': status, 'message': message,
            }))
        self.line_ids = lines
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'channel.map.import',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_confirm(self):
        self.ensure_one()
        if not self.line_ids:
            raise UserError(_('Preview the file first.'))
        Map = self.env['channel.product.map']
        created = skipped = 0
        for line in self.line_ids.filtered(lambda ln: ln.status == 'ok'):
            products = self._find_products(line.default_code)
            if len(products) != 1:
                line.write({'status': 'error',
                            'message': _('Changed since preview; skipped.')})
                continue
            if Map.search([('channel_id', '=', self.channel_id.id),
                           ('external_sku', '=', line.external_sku)], limit=1):
                line.write({'status': 'skipped', 'message': _('Already mapped; skipped.')})
                skipped += 1
                continue
            try:
                with self.env.cr.savepoint():
                    Map.create({
                        'channel_id': self.channel_id.id,
                        'product_id': products.id,
                        'external_sku': line.external_sku,
                    })
            except Exception as exc:  # noqa: BLE001 - row-level failure only
                line.write({'status': 'error', 'message': str(exc)[:200]})
                continue
            created += 1
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'title': _('Map import'),
                       'message': _('Created %d, skipped %d.') % (created, skipped),
                       'type': 'success'},
        }
