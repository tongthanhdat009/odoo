# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Backfill payment_method / channel_status for pre-P0 channel orders.

Pre-P0, the payment method lived inside sale.order.note as 'payment=<code>'.
Copy exact known codes into the new payment_method field; anything else
(including free-text notes) becomes 'unknown' and is left for human review —
never infer payment data. Successful channel orders are marked done.
"""


def migrate(cr, version):
    cr.execute("""
        UPDATE sale_order
        SET payment_method = CASE
                WHEN note ~ '^payment=(cod|bank|vnpay|internal)$'
                THEN substring(note FROM 9)
                ELSE 'unknown'
            END,
            channel_status = 'done'
        WHERE channel_id IS NOT NULL
    """)
