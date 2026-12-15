# Part of Odoo. See LICENSE file for full copyright and licensing details.

import math

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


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

    @api.constrains('amount', 'channel_id', 'invoice_id', 'currency_id', 'state')
    def _check_report(self):
        for rec in self:
            if not math.isfinite(rec.amount) or rec.amount <= 0:
                raise UserError(_('Reconcile amount must be > 0.'))
            invoice = rec.invoice_id
            if invoice and (invoice.company_id != rec.channel_id.company_id or invoice.move_type != 'out_invoice'):
                raise ValidationError(_('Select a customer invoice from the channel company.'))
            if rec.state == 'confirmed' and rec._match_state() != 'matched':
                raise ValidationError(_('Confirmation requires a matching posted invoice.'))

    def _match_state(self):
        self.ensure_one()
        invoice = self.invoice_id
        if not invoice or invoice.state != 'posted':
            return 'pending'
        if invoice.company_id != self.channel_id.company_id or invoice.move_type != 'out_invoice':
            return 'mismatch'
        if self.currency_id != self.channel_id.currency_id or invoice.currency_id != self.currency_id:
            return 'mismatch'
        if invoice.currency_id.compare_amounts(invoice.amount_total, self.amount):
            return 'mismatch'
        return 'matched'

    def action_confirm(self):
        for rec in self:
            if rec.state not in ('matched', 'mismatch', 'pending'):
                raise UserError(_('Only pending/matched/mismatch can be confirmed.'))
            state = rec._match_state()
            if state == 'pending':
                raise UserError(_('Select a posted customer invoice before confirmation.'))
            rec.state = 'confirmed' if state == 'matched' else state

    def action_reset(self):
        self.write({'state': 'pending'})

    @api.model
    def _cron_auto_match(self, limit=200):
        """Match pending refs to posted invoices by amount + company."""
        pending = self.search([('state', '=', 'pending'), ('invoice_id.state', '=', 'posted')], limit=limit)
        matched = 0
        for rec in pending:
            rec.state = rec._match_state()
            if rec.state == 'matched':
                matched += 1
        return matched
