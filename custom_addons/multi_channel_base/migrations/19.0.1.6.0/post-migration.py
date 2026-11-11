# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""P5 -> P6: backfill channel journal + ensure VND companies/channels.

Idempotent (find-or-create by name/code): safe on -u and on DBs that
already have Wibu/OnlineMarket/Airline companies from earlier setups.
"""


def _ensure_company(cr, name):
    # Never raw-INSERT res.company (needs partner/chart). Reuse existing
    # or fall back to main company; real companies are created in UI/seed.
    cr.execute("SELECT id FROM res_company WHERE name = %s LIMIT 1", (name,))
    row = cr.fetchone()
    if row:
        return row[0]
    cr.execute("SELECT id FROM res_company ORDER BY id LIMIT 1")
    main = cr.fetchone()
    return main[0] if main else None


def _ensure_channel(cr, code, name, company_id, scope_ai=False, scope_stock=True):
    cr.execute("SELECT id FROM sale_channel WHERE code = %s LIMIT 1", (code,))
    row = cr.fetchone()
    if row:
        cr.execute(
            "UPDATE sale_channel SET name=%s, company_id=%s,"
            " scope_ai=%s, scope_stock=%s WHERE id=%s",
            (name, company_id, scope_ai, scope_stock, row[0]),
        )
        return row[0]
    cr.execute(
        "INSERT INTO sale_channel"
        " (code, name, company_id, api_key, active, scope_catalog, scope_stock,"
        "  scope_order_read, scope_order_write, scope_ai)"
        " VALUES (%s, %s, %s, md5(random()::text), true, true, %s, true, true, %s)"
        " RETURNING id",
        (code, name, company_id, scope_stock, scope_ai),
    )
    return cr.fetchone()[0]


def migrate(cr, version):
    wibu = _ensure_company(cr, "WibuStore")
    om = _ensure_company(cr, "OnlineMarket")
    air = _ensure_company(cr, "Airline")
    # Tolerate legacy "Wibu Store" (with space) from earlier seeds.
    cr.execute("SELECT id FROM res_company WHERE name = 'Wibu Store' LIMIT 1")
    legacy = cr.fetchone()
    legacy_id = legacy[0] if legacy else None
    _ensure_channel(cr, "wibu", "WibuStore", wibu, scope_ai=True)
    _ensure_channel(cr, "onlinemarket", "OnlineMarket", om, scope_ai=True)
    _ensure_channel(cr, "airline", "Airline", air, scope_stock=False)
    if legacy_id and legacy_id != wibu:
        cr.execute(
            "UPDATE sale_channel SET company_id=%s WHERE company_id=%s",
            (wibu, legacy_id),
        )
    cr.execute("""
        UPDATE sale_channel sc
        SET journal_id = j.id
        FROM account_journal j
        WHERE sc.journal_id IS NULL
          AND j.company_id = sc.company_id
          AND j.type IN ('bank', 'cash')
          AND j.id = (
              SELECT j2.id FROM account_journal j2
              WHERE j2.company_id = sc.company_id
                AND j2.type IN ('bank', 'cash')
              ORDER BY j2.id LIMIT 1
          )
    """)
