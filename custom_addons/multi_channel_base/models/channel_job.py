# Part of Odoo. See LICENSE file for full copyright and licensing details.

import json
from datetime import timedelta

from psycopg2 import IntegrityError

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

JOB_OPERATIONS = [
    ('confirm_order', 'Confirm Order'),
    ('create_invoice', 'Create Invoice'),
    ('post_invoice', 'Post Invoice'),
    ('register_payment', 'Register Payment'),
]
JOB_OP_CODES = {code for code, _ in JOB_OPERATIONS}

JOB_STATES = [
    ('pending', 'Pending'),
    ('running', 'Running'),
    ('done', 'Done'),
    ('error', 'Error'),
    ('dead', 'Dead Letter'),
]

STALE_RUNNING_MINUTES = 15


class ChannelSyncJob(models.Model):
    """Async integration work queue. One row per (channel, operation, ref):
    the unique constraint is the idempotency key. A 1-minute cron claims
    rows with SELECT ... FOR UPDATE SKIP LOCKED so N workers never run the
    same job twice. Validation failures are permanent (error); unexpected
    failures retry with backoff until max_attempts, then dead-letter."""
    _name = 'channel.sync.job'
    _description = 'Channel sync job'
    _order = 'id'

    name = fields.Char(compute='_compute_name', store=True)
    channel_id = fields.Many2one(
        comodel_name='sale.channel', required=True, index=True, ondelete='cascade')
    operation = fields.Selection(selection=JOB_OPERATIONS, required=True, index=True)
    external_id = fields.Char(
        required=True, index=True,
        help='Order external_id, or payment transaction reference.')
    payload = fields.Text(help='Filtered JSON params, never secrets or raw PII.')
    state = fields.Selection(
        selection=JOB_STATES, default='pending', required=True, index=True)
    attempts = fields.Integer(default=0)
    max_attempts = fields.Integer(default=5)
    next_run = fields.Datetime()
    started_at = fields.Datetime()
    error = fields.Text()
    result = fields.Text(help='JSON summary of the outcome, for deterministic replay.')
    sale_order_id = fields.Many2one(comodel_name='sale.order', ondelete='set null')

    _channel_op_ref_uniq = models.Constraint(
        'unique(channel_id, operation, external_id)',
        'Job already queued for this channel, operation and reference.')

    @api.depends('operation', 'external_id')
    def _compute_name(self):
        for rec in self:
            rec.name = '%s/%s' % (rec.operation or '?', rec.external_id or '?')

    # --- claiming ---

    def _claim_jobs(self, limit=50):
        """Return up to `limit` pending due jobs, locked SKIP LOCKED.

        Flushes pending ORM writes first: Odoo defers write flushing and
        raw SQL would otherwise read stale rows (e.g. just-reaped jobs)."""
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT id FROM channel_sync_job
               WHERE state = 'pending'
                 AND (next_run IS NULL OR next_run <= (now() at time zone 'UTC'))
               ORDER BY id FOR UPDATE SKIP LOCKED LIMIT %s""", (limit,))
        return self.browse([r[0] for r in self.env.cr.fetchall()])

    def _reap_stale_running(self):
        cutoff = fields.Datetime.to_string(
            fields.Datetime.now() - timedelta(minutes=STALE_RUNNING_MINUTES))
        stale = self.search([('state', '=', 'running'), ('started_at', '<', cutoff)])
        stale.write({'state': 'pending', 'started_at': False})
        return len(stale)

    def _cron_process_jobs(self, limit=50, commit=False):
        reaped = self._reap_stale_running()
        jobs = self._claim_jobs(limit=limit)
        for job in jobs:
            job._process_one(commit=commit)
        return {'reaped': reaped, 'processed': len(jobs)}

    # --- processing ---

    def _find_order(self):
        return self.env['sale.order'].sudo().search([
            ('channel_id', '=', self.channel_id.id),
            ('external_id', '=', self.external_id),
        ], limit=1)

    def _process_one(self, commit=False):
        self.ensure_one()
        if self.state != 'pending':
            return self.state
        self.write({'state': 'running',
                    'started_at': fields.Datetime.now()})
        if commit:
            self.env.cr.commit()
        try:
            with self.env.cr.savepoint():
                handler = getattr(self, '_run_' + self.operation)
                outcome = handler()
        except (UserError, ValidationError) as exc:
            self.write({'state': 'error', 'error': str(exc)[:2000],
                        'started_at': False})
            if commit:
                self.env.cr.commit()
            return 'error'
        except Exception as exc:  # noqa: BLE001 - retryable by definition
            attempts = self.attempts + 1
            vals = {'attempts': attempts, 'error': str(exc)[:2000],
                    'started_at': False}
            if attempts >= (self.max_attempts or 5):
                vals['state'] = 'dead'
                vals['next_run'] = False
            else:
                vals['state'] = 'pending'
                vals['next_run'] = fields.Datetime.to_string(
                    fields.Datetime.now() + timedelta(
                        minutes=min(2 ** min(attempts, 6), 60)))
            self.write(vals)
            if commit:
                self.env.cr.commit()
            return vals['state']
        self.write({'state': 'done', 'error': False,
                    'result': json.dumps(outcome, ensure_ascii=False, default=str)[:4000],
                    'started_at': False})
        if commit:
            self.env.cr.commit()
        return 'done'

    # --- op handlers (all idempotent: replay returns the same outcome) ---

    def _run_confirm_order(self):
        order = self._find_order().with_company(self.channel_id.company_id)
        if not order:
            raise UserError(_('Order not found: %s') % self.external_id)
        if order.state == 'sale':
            return {'order': order.name, 'duplicate': True}
        if order.state not in ('draft', 'sent'):
            raise UserError(_('Order %s is %s, cannot confirm.') % (order.name, order.state))
        order.action_confirm()
        self.sale_order_id = order.id
        return {'order': order.name, 'state': order.state}

    def _run_create_invoice(self):
        order = self._find_order().with_company(self.channel_id.company_id)
        if not order:
            raise UserError(_('Order not found: %s') % self.external_id)
        if order.invoice_status == 'invoiced':
            return {'order': order.name, 'duplicate': True,
                    'invoices': order.invoice_ids.mapped('name')}
        if order.invoice_status == 'no':
            raise UserError(_('Order %s has nothing invoiceable.') % order.name)
        invoices = order._create_invoices()
        self.sale_order_id = order.id
        if self._payload_flag('post'):
            invoices.filtered(lambda m: m.state == 'draft').action_post()
        return {'order': order.name,
                'invoices': invoices.mapped('name'),
                'states': invoices.mapped('state')}

    def _run_post_invoice(self):
        order = self._find_order().with_company(self.channel_id.company_id)
        if not order:
            raise UserError(_('Order not found: %s') % self.external_id)
        drafts = order.invoice_ids.filtered(lambda m: m.state == 'draft')
        if not drafts:
            return {'order': order.name, 'duplicate': True,
                    'invoices': order.invoice_ids.mapped('name')}
        drafts.action_post()
        return {'order': order.name, 'invoices': drafts.mapped('name')}

    def _run_register_payment(self):
        payload = self._payload_dict()
        invoice_name = payload.get('invoice')
        amount = payload.get('amount')
        journal_id = payload.get('journal_id')
        if not invoice_name or amount is None or not journal_id:
            raise UserError(_('register_payment needs invoice, amount, journal_id.'))
        try:
            amount = float(amount)
        except (TypeError, ValueError):
            raise UserError(_('Invalid amount: %r') % (payload.get('amount'),))
        if amount <= 0:
            raise UserError(_('Amount must be > 0.'))
        invoice = self.env['account.move'].sudo().search([
            ('name', '=', invoice_name),
            ('company_id', '=', self.channel_id.company_id.id),
            ('move_type', '=', 'out_invoice'),
        ], limit=1)
        if not invoice:
            raise UserError(_('Invoice not found: %s') % invoice_name)
        if invoice.state != 'posted':
            raise UserError(_('Invoice %s is not posted.') % invoice_name)
        if invoice.payment_state == 'paid':
            return {'invoice': invoice.name, 'duplicate': True}
        journal = self.env['account.journal'].sudo().browse(int(journal_id))
        if not journal.exists() or journal.company_id != self.channel_id.company_id \
                or journal.type not in ('bank', 'cash'):
            raise UserError(_('Invalid journal for this company.'))
        method_lines = journal.inbound_payment_method_line_ids
        if not method_lines:
            raise UserError(_('Journal %s has no inbound payment method.') % journal.name)
        wizard = self.env['account.payment.register'].sudo().with_context(
            active_model='account.move', active_ids=invoice.ids).create({
                'amount': amount,
                'journal_id': journal.id,
                'payment_method_line_id': method_lines[0].id,
            })
        payments = wizard._create_payments()
        return {'invoice': invoice.name, 'payments': payments.mapped('name')}

    # --- helpers ---

    def _payload_dict(self):
        try:
            data = json.loads(self.payload or '{}')
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _payload_flag(self, key):
        return bool(self._payload_dict().get(key))

    def action_requeue(self):
        """Human requeue of dead/error jobs. Keeps the idempotency row."""
        for rec in self:
            if rec.state not in ('dead', 'error'):
                raise UserError(_('Only dead or failed jobs can be requeued.'))
            rec.write({'state': 'pending', 'attempts': 0,
                       'next_run': False, 'error': False, 'started_at': False})
        return True

    @classmethod
    def _enqueue(cls, env, channel, operation, ref, payload_dict):
        """Idempotent enqueue. Returns (job, created). Replay-safe."""
        if operation not in JOB_OP_CODES:
            raise UserError(_('Unknown job operation: %s') % operation)
        payload = json.dumps(payload_dict or {}, ensure_ascii=False, default=str)[:4000]
        Job = env['channel.sync.job'].sudo()
        existing = Job.search([
            ('channel_id', '=', channel.id),
            ('operation', '=', operation),
            ('external_id', '=', ref),
        ], limit=1)
        if existing:
            return existing, False
        try:
            with env.cr.savepoint():
                job = Job.create({
                    'channel_id': channel.id,
                    'operation': operation,
                    'external_id': ref,
                    'payload': payload,
                })
        except IntegrityError:
            existing = Job.search([
                ('channel_id', '=', channel.id),
                ('operation', '=', operation),
                ('external_id', '=', ref),
            ], limit=1)
            return existing, False
        return job, True
