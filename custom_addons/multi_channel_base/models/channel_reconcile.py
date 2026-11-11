# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ChannelPaymentReconcile(models.Model):
    """Ordinary shop↔Odoo reconciliation (no VNPay/bank auto).

    Shops report (transaction_ref, amount); Odoo matches to posted
    out_invoice + account.payment by ref. Manual confirm only.
    """
    _name = 'channel.payment.reconcile'
    _description = 'Channel payment reconciliation'
    _order = 'create_date desc'

    channel_id = fields.Many2one(
        comodel_name='sale.channel', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(
        comodel_name='res.company', related='channel_id.company_id',
        readonly=True, store=True)
    currency_id = fields.Many2one(comodel_name='res.currency')
    invoice_id = fields.Many2one(comodel_name='account.move', ondelete='set null')
    transaction_ref = fields.Char(required=True, index=True)
    amount = fields.Float(required=True)
    state = fields.Selection(
        [('pending', 'Pending'), ('matched', 'Matched'),
         ('confirmed', 'Confirmed'), ('mismatch', 'Mismatch')],
        default='pending', required=True, index=True)
    note = fields.Char()

    _channel_ref_uniq = models.Constraint(
        'unique(channel_id, transaction_ref)',
        'Transaction ref already reconciled for this channel.')

    @api.constrains('amount')
    def _check_amount(self):
        for rec in self:
            if rec.amount <= 0:
                raise UserError(_('Reconcile amount must be > 0.'))

    def action_confirm(self):
        for rec in self:
            if rec.state not in ('matched', 'mismatch', 'pending'):
                raise UserError(_('Only pending/matched/mismatch can be confirmed.'))
            if rec.invoice_id and abs(rec.invoice_id.amount_total - rec.amount) > 0.01:
                rec.state = 'mismatch'
                continue
            rec.state = 'confirmed'

    def action_reset(self):
        self.write({'state': 'pending'})

    @api.model
    def _cron_auto_match(self, limit=200):
        """Match pending refs to posted invoices by amount + company."""
        pending = self.search([('state', '=', 'pending')], limit=limit)
        matched = 0
        for rec in pending:
            inv = rec.invoice_id
            if inv and inv.state == 'posted' \
                    and abs(inv.amount_total - rec.amount) <= 0.01 \
                    and inv.company_id == rec.company_id:
                rec.state = 'matched'
                matched += 1
        return matched
