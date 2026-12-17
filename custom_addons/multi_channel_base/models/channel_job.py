# Part of Odoo. See LICENSE file for full copyright and licensing details.

import json
import logging
import math
import re
from datetime import timedelta

from markupsafe import Markup, escape
from psycopg2 import IntegrityError

import requests

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

JOB_OPERATIONS = [
    ('confirm_order', 'Confirm Order'),
    ('create_invoice', 'Create Invoice'),
    ('post_invoice', 'Post Invoice'),
    ('register_payment', 'Register Payment'),
    ('create_refund', 'Create Refund (Credit Note)'),
    ('process_return', 'Process Delivery Return'),
    ('discuss_reply', 'Discuss AI Reply'),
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


def _return_quantities(payload):
    """Only an omitted lines field requests a full return."""
    if not isinstance(payload, dict):
        raise UserError(_('Return payload must be an object.'))
    if 'lines' not in payload:
        if payload.keys() - {'channel_code', 'reason'}:
            raise UserError(_('Use lines to specify products for return.'))
        return None
    lines = payload['lines']
    if not isinstance(lines, list) or not lines:
        raise UserError(_('Return lines must be a non-empty list.'))
    quantities = {}
    for line in lines:
        if not isinstance(line, dict):
            raise UserError(_('Invalid return line.'))
        product_id = str(line.get('product_id'))
        if not re.fullmatch(r'[1-9][0-9]{0,9}', product_id):
            raise UserError(_('A positive product_id is required for every return line.'))
        product_id = int(product_id)
        if product_id in quantities:
            raise UserError(_('Specify each product only once per return.'))
        try:
            qty = float(line.get('qty'))
        except (ValueError, TypeError, OverflowError):
            raise UserError(_('Invalid return quantity.'))
        if isinstance(line['qty'], bool) or not math.isfinite(qty) or qty <= 0:
            raise UserError(_('Return quantity must be positive and finite.'))
        quantities[product_id] = qty
    return quantities


def _check_confirm_approval(env, channel, order, *, request=True):
    threshold = channel.agent_approve_over
    if channel.code != 'airline' and (not threshold or order.amount_total <= threshold):
        return True, None
    order.lock_for_update()
    Suggestion = env['channel.ai.suggestion'].sudo()
    domain = [
        ('channel_id', '=', channel.id), ('kind', '=', 'approval'),
        ('target_model', '=', 'sale.order'), ('target_res_id', '=', order.id),
        ('source', '=', 'agent-guard'), ('approval_snapshot', '=', order._approval_snapshot()),
    ]
    approved = Suggestion.search(domain + [
        ('state', '=', 'approved'), ('approved_by', '!=', False),
    ], limit=1)
    if approved:
        return True, approved.id
    if not request:
        return False, None
    draft = Suggestion.search(domain + [('state', '=', 'draft')], limit=1)
    if not draft:
        draft = Suggestion.create_suggestion(
            channel, kind='approval', target_model='sale.order',
            target_res_id=order.id, target_field='name',
            content=env._('Duyệt đơn %s, tổng tiền %s %s.') % (
                order.name, order.amount_total, order.currency_id.name),
            source='agent-guard', model_name='policy', model_version='v1')
    return False, draft.id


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
        orders = self.env['sale.order'].sudo()
        return orders._channel_orders_by_ref(self.channel_id, [self.external_id]).get(self.external_id, orders)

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

    def _run_discuss_reply(self):
        """Ask the AI gateway agent and post the answer as OdooBot.

        Transport failures raise (retry with backoff via the job queue);
        an empty answer posts a polite fallback and marks done."""
        from .channel_discuss_bot import (
            DISCUSS_FALLBACK_PARAM, GATEWAY_DEFAULT, GATEWAY_PARAM,
            REPLY_BUDGET_SECONDS, _odoobot_id,
        )
        data = self._payload_dict()
        discuss_id = data.get('discuss_channel_id')
        task = (data.get('task') or '').strip()
        if not discuss_id or not task:
            raise UserError(_('discuss_reply needs discuss_channel_id and task.'))
        params = self.env['ir.config_parameter'].sudo()
        gateway = (params.get_param(GATEWAY_PARAM) or GATEWAY_DEFAULT).rstrip('/')
        key = params.get_param('channel_ai.gateway_key')
        headers = {'X-Gateway-Key': key} if key else {}
        resp = requests.post(gateway + '/agent/run', json={
            'channel_code': self.channel_id.code,
            'task': task,
            'budget_seconds': REPLY_BUDGET_SECONDS,
        }, headers=headers, timeout=REPLY_BUDGET_SECONDS + 30, allow_redirects=False)
        resp.raise_for_status()
        result = resp.json()
        if not isinstance(result, dict):
            raise UserError(_('Bad gateway response.'))
        answer = (result.get('answer') or '').strip()
        if result.get('status') != 'done' or not answer:
            answer = self.env['ir.config_parameter'].sudo().get_param(
                DISCUSS_FALLBACK_PARAM,
                _('Xin lỗi, tôi chưa tìm được câu trả lời. Bạn thử lại sau nhé.'),
            ) or _('Xin lỗi, tôi chưa tìm được câu trả lời. Bạn thử lại sau nhé.')
            if result.get('error'):
                _logger.warning('discuss agent failed: %s', result.get('error'))
        discuss = self.env['discuss.channel'].browse(discuss_id)
        if not discuss.exists():
            raise UserError(_('Discuss channel not found.'))
        body = Markup('<p>%s</p>' % '<br/>'.join(
            re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', escape(line))
            for line in answer.splitlines() if line.strip()))
        discuss.with_context(skip_ai_reply=True).sudo().message_post(
            author_id=_odoobot_id(self.env), body=body,
            message_type='comment', subtype_xmlid='mail.mt_comment')
        return {'discuss_channel': discuss_id, 'answered': True}

    def _run_confirm_order(self):
        order = self._find_order().with_company(self.channel_id.company_id)
        if not order:
            raise UserError(_('Order not found: %s') % self.external_id)
        if order.state == 'sale':
            outcome = {'order': order.name, 'duplicate': True}
        else:
            if order.state not in ('draft', 'sent'):
                raise UserError(_('Order %s is %s, cannot confirm.') % (order.name, order.state))
            allowed, _suggestion_id = _check_confirm_approval(self.env, self.channel_id, order)
            if not allowed:
                raise UserError(_('Order %s needs approval before confirm.') % order.name)
            order.action_confirm()
            self.sale_order_id = order.id
            outcome = {'order': order.name, 'state': order.state}
        if self.channel_id.auto_invoice and self.channel_id.code != 'airline':
            self._enqueue(self.env, self.channel_id, 'create_invoice',
                          self.external_id, {'post': True})
        return outcome

    def _check_invoice_policy(self, order):
        """Strict invoice policy: delivery-based lines need at least a
        partial delivery; nothing-delivered blocks unless force=True
        (human-approved exception, audited). Partial never invoices the
        undelivered part (Odoo standard: delivered qty only)."""
        if self._payload_flag('force'):
            return True
        has_delivery_policy = any(
            ln.product_id.invoice_policy == 'delivery'
            for ln in order.order_line.filtered(lambda ln: not ln.display_type))
        if has_delivery_policy and order.delivery_status in (False, None, 'pending', 'no'):
            raise UserError(
                _('Order %s has delivery-based lines but nothing delivered: '
                  'deliver first or retry with force=True.') % order.name)
        return True

    def _run_create_invoice(self):
        order = self._find_order().with_company(self.channel_id.company_id)
        if not order:
            raise UserError(_('Order not found: %s') % self.external_id)
        if order.invoice_status == 'invoiced':
            if self.channel_id.auto_invoice:
                self._enqueue_auto_payments(order.invoice_ids.filtered(
                    lambda m: m.move_type == 'out_invoice'))
            return {'order': order.name, 'duplicate': True,
                    'invoices': order.invoice_ids.mapped('name')}
        if order.invoice_status == 'no':
            raise UserError(_('Order %s has nothing invoiceable.') % order.name)
        self._check_invoice_policy(order)
        invoices = order._create_invoices()
        self.sale_order_id = order.id
        if self._payload_flag('post'):
            invoices.filtered(lambda m: m.state == 'draft').action_post()
        if self.channel_id.auto_invoice:
            self._enqueue_auto_payments(invoices)
        return {'order': order.name,
                'invoices': invoices.mapped('name'),
                'states': invoices.mapped('state')}

    def _enqueue_auto_payments(self, invoices):
        """Chain helper for auto_invoice: one register_payment job per posted,
        unpaid invoice. Idempotent via the job unique key; paid ones skipped."""
        if self.channel_id.code == 'airline':
            return
        for invoice in invoices.filtered(lambda m: m.state == 'posted'):
            if invoice.payment_state == 'paid':
                continue
            self._enqueue(self.env, self.channel_id, 'register_payment',
                          invoice.name,
                          {'invoice': invoice.name,
                           'amount': invoice.amount_total})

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
        if not invoice_name or amount is None or isinstance(amount, bool):
            raise UserError(_('register_payment needs invoice and amount.'))
        try:
            amount = float(amount)
        except (TypeError, ValueError, OverflowError):
            raise UserError(_('Invalid amount: %r') % (payload.get('amount'),))
        if not math.isfinite(amount) or amount <= 0:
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
        if not journal_id:
            journal = self.channel_id._channel_default_journal()
            if not journal:
                raise UserError(
                    _('No bank/cash journal for company %s: set sale.channel journal.')
                    % self.channel_id.company_id.name)
        else:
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
        currency = self.channel_id.currency_id
        if invoice.currency_id != currency or wizard.currency_id != currency:
            raise UserError(_('Payment and invoice currencies must match the channel currency.'))
        ref = (payload.get('transaction_ref') or '').strip()
        report = self._payment_report(ref, invoice, amount) if ref else None
        payments = wizard._create_payments()
        if report and report.state != 'confirmed':
            report.state = report._match_state() if payments else 'pending'
        return {'invoice': invoice.name, 'payments': payments.mapped('name')}

    def _run_create_refund(self):
        """Credit note for a posted out_invoice. Idempotent: same job ref
        replays the existing refund. Never deletes posted documents."""
        payload = self._payload_dict()
        invoice_name = payload.get('invoice')
        reason = (payload.get('reason') or '')[:500]
        if not invoice_name:
            raise UserError(_('create_refund needs invoice.'))
        order = self._find_order()
        invoice = order.invoice_ids.filtered(
            lambda move: move.name == invoice_name and move.move_type == 'out_invoice'
            and move.company_id == self.channel_id.company_id)
        if len(invoice) != 1 or invoice.invoice_line_ids.sale_line_ids.order_id != order:
            raise UserError(_('Invoice not found: %s') % invoice_name)
        if invoice.state != 'posted':
            raise UserError(_('Only posted invoices can be refunded: %s.') % invoice_name)
        existing = self.env['account.move'].sudo().search([
            ('reversed_entry_id', '=', invoice.id),
            ('company_id', '=', self.channel_id.company_id.id),
        ], limit=1)
        if existing:
            return {'invoice': invoice.name, 'duplicate': True,
                    'refund': existing.name, 'state': existing.state}
        reverses = invoice.with_company(
            self.channel_id.company_id)._reverse_moves(
            default_values_list=[{'invoice_origin': invoice.name,
                                  'ref': reason or 'Channel refund %s' % self.external_id}])
        refund = reverses[0] if reverses else False
        if not refund:
            raise UserError(_('Refund creation failed for %s.') % invoice_name)
        if self._payload_flag('post'):
            refund.filtered(lambda m: m.state == 'draft').action_post()
        return {'invoice': invoice.name, 'refund': refund.name,
                'state': refund.state}

    def _return_plan(self, remaining):
        order = self._find_order().with_company(self.channel_id.company_id)
        if not order:
            raise UserError(_('Order not found: %s') % self.external_id)
        done_pickings = order.picking_ids.filtered(
            lambda p: p.state == 'done' and p.picking_type_code == 'outgoing'
            and not p.return_id and p.company_id == self.channel_id.company_id).sorted('id')
        if not done_pickings:
            raise UserError(
                _('Order %s has no done delivery to return.') % order.name)
        returned = done_pickings.return_ids.filtered(lambda r: r.state != 'cancel')
        if returned:
            if remaining is not None:
                previous = {}
                for move in returned.move_ids.filtered(lambda m: m.state != 'cancel'):
                    product_id = move.product_id.id
                    previous[product_id] = previous.get(product_id, 0) + move.product_uom_qty
                if remaining != previous:
                    raise UserError(_('A different return already exists for this order.'))
            return order, done_pickings, {}
        amounts = {}
        for picking in done_pickings:
            for move in picking.move_ids:
                if move.state != 'done' or move.location_dest_usage == 'inventory':
                    continue
                quantity = max(move.quantity, 0)
                if remaining is not None:
                    product_id = move.product_id.id
                    requested = remaining.get(product_id, 0)
                    if not math.isclose(move.product_uom.round(requested), requested, rel_tol=1e-12):
                        raise UserError(_('Return quantity does not match the product unit precision.'))
                    quantity = min(quantity, requested)
                    remaining[product_id] = move.product_uom.round(requested - quantity)
                if quantity:
                    amounts[move.id] = quantity
        if remaining and any(qty > 0 for qty in remaining.values()):
            raise UserError(_('Requested products or quantities exceed the completed deliveries.'))
        if not amounts:
            raise UserError(_('No quantities to return.'))
        return order, done_pickings, amounts

    def _run_process_return(self):
        order, done_pickings, amounts = self._return_plan(_return_quantities(self._payload_dict()))
        if not amounts:
            returned = done_pickings.return_ids.filtered(lambda r: r.state != 'cancel')
            return {'order': order.name, 'duplicate': True, 'return': returned[0].name}
        wizards = []
        for picking in done_pickings:
            wizard = self.env['stock.return.picking'].sudo().with_company(order.company_id).with_context(
                active_id=picking.id, active_model='stock.picking',
                active_ids=picking.ids).create({'picking_id': picking.id})
            for line in wizard.product_return_moves:
                line.quantity = amounts.get(line.move_id.id, 0)
            if any(line.quantity > 0 for line in wizard.product_return_moves):
                wizards.append(wizard)
        if not wizards:
            raise UserError(_('No quantities to return.'))
        returns = [wizard._create_return().name for wizard in wizards]
        result = {'order': order.name, 'return': returns[0], 'origin': wizards[0].picking_id.name}
        if len(returns) > 1:
            result['returns'] = returns
        return result

    def _payment_report(self, ref, invoice, amount):
        Recon = self.env['channel.payment.reconcile'].sudo()
        existing = Recon.search([
            ('channel_id', '=', self.channel_id.id),
            ('transaction_ref', '=', ref),
        ], limit=1)
        if not existing:
            return Recon.create({
                'channel_id': self.channel_id.id, 'transaction_ref': ref, 'invoice_id': invoice.id,
                'amount': amount, 'currency_id': self.channel_id.currency_id.id,
            })
        existing.lock_for_update()
        if (existing.currency_id != self.channel_id.currency_id or existing.amount != amount
                or (existing.invoice_id and existing.invoice_id != invoice)):
            raise UserError(_('Payment conflicts with the original reconciliation report.'))
        if not existing.invoice_id:
            existing.invoice_id = invoice
        return existing

    # --- helpers ---

    def _payload_dict(self):
        try:
            data = json.loads(self.payload or '{}')
        except ValueError:
            data = None
        if self.operation == 'process_return' and not isinstance(data, dict):
            raise UserError(_('Invalid return payload.'))
        return data if isinstance(data, dict) else {}

    def _payload_flag(self, key):
        return bool(self._payload_dict().get(key))

    def action_requeue(self):
        """Human requeue of dead/error jobs. Keeps the idempotency row."""
        if not self.env.su and not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(self.env._('Chỉ quản lý được chạy lại tác vụ.'))
        self.check_access('read')
        self.lock_for_update()
        for rec in self:
            if rec.state not in ('dead', 'error'):
                raise UserError(_('Only dead or failed jobs can be requeued.'))
            rec.sudo().write({'state': 'pending', 'attempts': 0,
                              'next_run': False, 'error': False, 'started_at': False})
        return True

    @classmethod
    def _enqueue(cls, env, channel, operation, ref, payload_dict):
        """Idempotent enqueue. Returns (job, created). Replay-safe."""
        if operation not in JOB_OP_CODES:
            raise UserError(_('Unknown job operation: %s') % operation)
        payload = json.dumps(payload_dict or {}, ensure_ascii=False, default=str)
        if operation != 'process_return':
            payload = payload[:4000]
        Job = env['channel.sync.job'].sudo()
        existing = Job.search([
            ('channel_id', '=', channel.id),
            ('operation', '=', operation),
            ('external_id', '=', ref),
        ], limit=1)
        if existing:
            return existing, False
        if operation == 'process_return' and payload_dict and 'lines' in payload_dict:
            proposed = Job.new({'channel_id': channel.id, 'external_id': ref})
            proposed._return_plan(_return_quantities(payload_dict))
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
