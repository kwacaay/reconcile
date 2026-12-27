"""Logika ReconcileFlow: database, tools, agen, dan approval gate. Uang = integer rupiah."""
import csv, io, json, os, sqlite3, urllib.request, datetime as dt

DB = "reconcile.db"
TOLERANSI = 100  # selisih pembulatan yang boleh auto-resolve

SCHEMA = """
CREATE TABLE orders(order_id TEXT PRIMARY KEY, gross INTEGER, status TEXT DEFAULT 'UNPAID');
CREATE TABLE invoices(invoice_no TEXT, supplier TEXT, po_no TEXT, amount INTEGER, run_id INTEGER);
CREATE TABLE purchase_orders(po_no TEXT PRIMARY KEY, amount INTEGER);
CREATE TABLE settlement_lines(run_id INTEGER, order_id TEXT, gross INTEGER, fee INTEGER, paid INTEGER);
CREATE TABLE tax_rules(name TEXT PRIMARY KEY, rate REAL);
CREATE TABLE reconciliation_runs(id INTEGER PRIMARY KEY, created TEXT);
CREATE TABLE actions(id INTEGER PRIMARY KEY, run_id INTEGER, kind TEXT, ref TEXT,
  diff INTEGER, detail TEXT, status TEXT);
CREATE TABLE approval_audit_logs(ts TEXT, action_id INTEGER, event TEXT, reason TEXT);
CREATE TABLE tool_trace(run_id INTEGER, tool TEXT, args TEXT, result TEXT);
CREATE TABLE rows_in(run_id INTEGER, kind TEXT, no INTEGER, data TEXT, done INTEGER DEFAULT 0);
"""

SETTLEMENT = """order_id,gross,fee,paid
ORD-001,150000,7500,142500
ORD-002,200000,10000,189950
ORD-003,300000,30000,270000
ORD-999,80000,4000,76000
"""
INVOICES = """invoice_no,supplier,po_no,amount
INV-77,CV Kain Jaya,PO-10,500000
INV-77,CV Kain Jaya,PO-10,500000
"""

def now(): return dt.datetime.now().isoformat(timespec="seconds")

def connect():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row
    return c

def reset_demo():
    with connect() as c:
        for t in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            c.execute(f"DROP TABLE {t['name']}")
        c.executescript(SCHEMA)
        c.executemany("INSERT INTO orders(order_id,gross) VALUES(?,?)",
                      [("ORD-001",150000),("ORD-002",200000),("ORD-003",300000)])
        c.execute("INSERT INTO purchase_orders VALUES('PO-10',500000)")
        c.execute("INSERT INTO tax_rules VALUES('marketplace_fee',0.05)")

def parse_csv(text, columns, numeric):
    """Parser ketat: kolom hilang atau angka tidak valid = ditolak, tidak ditebak."""
    reader = csv.DictReader(io.StringIO(text.strip()))
    if not reader.fieldnames or not set(columns) <= set(reader.fieldnames):
        raise ValueError(f"Kolom wajib: {', '.join(columns)}")
    rows = []
    for i, r in enumerate(reader, 2):
        row = {k: (r[k] or "").strip() for k in columns}
        for k, v in row.items():
            if not v or (k in numeric and not (v.isascii() and v.isdigit())):
                raise ValueError(f"Baris {i}, kolom {k} tidak valid: '{v}'")
            if k in numeric: row[k] = int(v)
        rows.append(row)
    return rows

# ---------- tools ----------
def trace(c, run, tool, args, result):
    c.execute("INSERT INTO tool_trace VALUES(?,?,?,?)",
              (run, tool, json.dumps(args), json.dumps(result)))
    return result

def query_ledger_db(c, run, table, key, value):
    allowed = {("orders","order_id"), ("purchase_orders","po_no"), ("invoices","invoice_no")}
    assert (table, key) in allowed
    rows = [dict(r) for r in c.execute(f"SELECT * FROM {table} WHERE {key}=?", (value,))]
    return trace(c, run, "query_ledger_db", {"table":table, key:value}, rows)

def fetch_tax_rule_or_rate(c, run, name):
    rate = c.execute("SELECT rate FROM tax_rules WHERE name=?", (name,)).fetchone()["rate"]
    return trace(c, run, "fetch_tax_rule_or_rate", {"name":name}, rate)

def generate_reconciliation_report(c, run):
    out = io.StringIO(); w = csv.writer(out)
    w.writerow(["ref","jenis","selisih","status","keterangan"])
    for a in c.execute("SELECT * FROM actions WHERE run_id=?", (run,)):
        w.writerow([a["ref"], a["kind"], a["diff"], a["status"], a["detail"]])
    return out.getvalue()

def dispatch_webhook_draft(c, run, payload):
    # Simulasi: hanya dicatat, tidak ada request keluar.
    return trace(c, run, "dispatch_webhook_draft", payload, "DRAFT_TERCATAT")

# ---------- langkah kerja yang dipanggil agen ----------
def propose(c, run, kind, ref, diff, detail, status="PENDING_APPROVAL"):
    if c.execute("SELECT 1 FROM actions WHERE kind=? AND ref=? AND status='PENDING_APPROVAL'", (kind, ref)).fetchone():
        return "sudah ada di antrean"
    cur = c.execute("INSERT INTO actions(run_id,kind,ref,diff,detail,status) VALUES(?,?,?,?,?,?)",
                    (run, kind, ref, diff, detail, status))
    c.execute("INSERT INTO approval_audit_logs VALUES(?,?,?,?)", (now(), cur.lastrowid, status, detail))
    return f"{kind} {ref}: {status}"

def start_run(settlement_text, invoice_text):
    """Validasi SEMUA berkas dulu; kalau ada yang salah, tidak ada yang diproses."""
    lines = parse_csv(settlement_text, ["order_id","gross","fee","paid"], {"gross","fee","paid"})
    invs = parse_csv(invoice_text, ["invoice_no","supplier","po_no","amount"], {"amount"})
    with connect() as c:
        run = c.execute("INSERT INTO reconciliation_runs(created) VALUES(?)", (now(),)).lastrowid
        for kind, rows in (("settlement", lines), ("invoice", invs)):
            c.executemany("INSERT INTO rows_in(run_id,kind,no,data) VALUES(?,?,?,?)",
                          [(run, kind, i, json.dumps(r)) for i, r in enumerate(rows)])
    return run

def rows(c, run, kind):
    return [(r["no"], json.loads(r["data"]), r["done"]) for r in
            c.execute("SELECT * FROM rows_in WHERE run_id=? AND kind=? ORDER BY no", (run, kind))]

def check_settlement(run, no):
    with connect() as c:
        data = rows(c, run, "settlement")
        if not 0 <= no < len(data) or data[no][2]:
            return f"baris {no} tidak ada atau sudah diperiksa"
        x = data[no][1]; oid = x["order_id"]
        rate = fetch_tax_rule_or_rate(c, run, "marketplace_fee")
        order = query_ledger_db(c, run, "orders", "order_id", oid)
        expected = x["gross"] - round(x["gross"] * rate)
        diff = x["paid"] - expected
        c.execute("UPDATE rows_in SET done=1 WHERE run_id=? AND kind='settlement' AND no=?", (run, no))
        if any(d["order_id"] == oid for _, d, _ in data[:no]):
            return propose(c, run, "DUPLIKAT_PAYOUT", oid, x["paid"], "Order muncul dua kali di settlement")
        if not order:
            return propose(c, run, "ORDER_TIDAK_DIKENAL", oid, x["paid"], "Tidak ada di ledger")
        if order[0]["status"] == "PAID":
            return propose(c, run, "SUDAH_LUNAS", oid, x["paid"], "Order sudah lunas sebelumnya")
        if x["gross"] != order[0]["gross"]:
            return propose(c, run, "GROSS_BEDA", oid, x["gross"]-order[0]["gross"], "Nilai jual beda dari ledger")
        if abs(diff) > TOLERANSI or abs(x["gross"]-x["fee"]-x["paid"]) > TOLERANSI:
            return propose(c, run, "ANOMALI_POTONGAN", oid, diff,
                           f"Diterima {x['paid']}, seharusnya {expected}; fee tertulis {x['fee']}")
        if diff:
            propose(c, run, "PEMBULATAN", oid, diff, "Dalam toleransi", "AUTO_RESOLVED")
        return propose(c, run, "TANDAI_LUNAS", oid, diff, f"Payout {x['paid']} cocok")

def check_invoice(run, no):
    with connect() as c:
        data = rows(c, run, "invoice")
        if not 0 <= no < len(data) or data[no][2]:
            return f"invoice {no} tidak ada atau sudah diperiksa"
        v = data[no][1]; ref = v["invoice_no"]
        old = query_ledger_db(c, run, "invoices", "invoice_no", ref)
        po = query_ledger_db(c, run, "purchase_orders", "po_no", v["po_no"])
        c.execute("UPDATE rows_in SET done=1 WHERE run_id=? AND kind='invoice' AND no=?", (run, no))
        if any(o["supplier"] == v["supplier"] for o in old):
            return propose(c, run, "DUPLIKAT_INVOICE", ref, v["amount"], f"{v['supplier']}: sudah pernah masuk")
        c.execute("INSERT INTO invoices VALUES(?,?,?,?,?)", (*v.values(), run))
        if not po or po[0]["amount"] != v["amount"]:
            return propose(c, run, "INVOICE_TIDAK_COCOK", ref, v["amount"], f"Tidak cocok dengan {v['po_no']}")
        return f"invoice {ref} cocok dengan {v['po_no']}"

def unchecked(run):
    with connect() as c:
        return [(r["kind"], r["no"]) for r in c.execute("SELECT * FROM rows_in WHERE run_id=? AND done=0", (run,))]

# ---------- approval gate ----------
def send_webhook(payload):
    url = os.getenv("WEBHOOK_URL")
    if not url:
        return "SIMULASI (WEBHOOK_URL kosong)"
    try:
        req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type":"application/json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return f"TERKIRIM HTTP {r.status}"
    except Exception as e:
        return f"GAGAL: {type(e).__name__}"

def decide(action_id, approve, reason):
    if not reason.strip():
        raise ValueError("Alasan wajib diisi")
    status = "APPROVED" if approve else "REJECTED"
    with connect() as c:
        cur = c.execute("UPDATE actions SET status=? WHERE id=? AND status='PENDING_APPROVAL'", (status, action_id))
        if cur.rowcount != 1:
            raise ValueError("Aksi sudah diproses")
        c.execute("INSERT INTO approval_audit_logs VALUES(?,?,?,?)", (now(), action_id, status, reason))
        a = dict(c.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone())
        if approve and a["kind"] == "TANDAI_LUNAS":
            c.execute("UPDATE orders SET status='PAID' WHERE order_id=?", (a["ref"],))
    if approve and a["kind"] in ("TANDAI_LUNAS", "KIRIM_LAPORAN"):
        payload = {"jenis": a["kind"], "ref": a["ref"], "isi": a["detail"]}
        result = send_webhook(payload)
        with connect() as c:
            trace(c, a["run_id"], "dispatch_webhook", payload, result)
            if a["kind"] == "TANDAI_LUNAS" or not result.startswith("GAGAL"):
                c.execute("UPDATE actions SET status='APPLIED' WHERE id=?", (action_id,))
            c.execute("INSERT INTO approval_audit_logs VALUES(?,?,?,?)", (now(), action_id, "WEBHOOK", result))
