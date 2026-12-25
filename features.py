import csv
import difflib
import io
import os
import re
import sqlite3
import time
import zipfile
from contextlib import closing
from html import unescape

import dns.resolver
import openpyxl
from flask import jsonify, request

FREE = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "ymail.com",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "mail.com",
    "gmx.com",
    "proton.me",
    "protonmail.com",
    "zoho.com",
    "yandex.com",
}

TYPOS = {
    "gmial.com": "gmail.com",
    "gmai.com": "gmail.com",
    "gamil.com": "gmail.com",
    "gmail.co": "gmail.com",
    "gmail.con": "gmail.com",
    "yaho.com": "yahoo.com",
    "hotmial.com": "hotmail.com",
    "outlok.com": "outlook.com",
}

ALLOWED_MAP_FIELDS = {
    "name": "name",
    "company": "company",
    "phone": "phone",
}


def kind(domain: str) -> str:
    return "FREE" if domain in FREE else "COMPANY"


def suggest(email: str) -> str:
    local, _, d = email.partition("@")
    if not d or d in FREE:
        return ""
    best = TYPOS.get(d) or next(
        iter(
            difflib.get_close_matches(
                d,
                ["gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com"],
                1,
                0.85,
            )
        ),
        "",
    )
    return f"{local}@{best}" if best else ""


def document_text(name: str, f) -> str:
    """Extract readable text from a PDF or DOCX upload."""
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        return "\n".join(p.extract_text() or "" for p in PdfReader(f).pages)
    with zipfile.ZipFile(f) as z:
        parts = [
            n
            for n in z.namelist()
            if re.match(r"word/(document|header\d*|footer\d*|footnotes)\.xml$", n)
        ]
        if not parts or sum(z.getinfo(n).file_size for n in parts) > 30_000_000:
            raise ValueError("bad docx")
        return "\n".join(
            unescape(
                re.sub(
                    r"<[^>]+>",
                    "",
                    z.read(n)
                    .decode("utf-8", "replace")
                    .replace("</w:p>", "\n")
                    .replace("<w:tab/>", " "),
                )
            )
            for n in parts
        )


def backup_db(keep: int = 14) -> None:
    if not os.path.exists("data.db"):
        return
    os.makedirs("backups", exist_ok=True)
    target = os.path.join("backups", time.strftime("data-%Y-%m-%d.db"))
    with closing(sqlite3.connect("data.db")) as src, closing(
        sqlite3.connect(target)
    ) as dst:
        src.backup(dst)
    for old in sorted(n for n in os.listdir("backups") if n.startswith("data-"))[
        :-keep
    ]:
        os.remove(os.path.join("backups", old))


def backup_loop() -> None:
    while True:
        try:
            backup_db()
        except Exception as e:
            print("Auto backup fail:", e)
        time.sleep(3600)


def read_table(f):
    name = (f.filename or "").lower()
    if name.endswith(".xlsx"):
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
        try:
            ws = wb.worksheets[0]
            rows = [
                ["" if v is None else str(v).strip() for v in r]
                for r in ws.iter_rows(values_only=True)
            ]
        finally:
            wb.close()
        return rows
    if name.endswith(".csv"):
        raw = f.read().decode("utf-8-sig", "replace")
        return [
            ["" if v is None else str(v).strip() for v in r]
            for r in csv.reader(io.StringIO(raw))
        ]
    raise ValueError("type")


def register(app, q, log, rx):
    q("CREATE TABLE IF NOT EXISTS suppress(value TEXT PRIMARY KEY)")

    @app.route("/api/suppress", methods=["GET", "POST"])
    def suppress():
        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            text = str(body.get("text", "")).lower()
            values = {v for v in re.split(r"[\s,;]+", text) if v}
            q("DELETE FROM suppress")
            for v in values:
                q("INSERT INTO suppress VALUES(?)", (v,))
        return jsonify(
            text="\n".join(r["value"] for r in q("SELECT value FROM suppress ORDER BY value"))
        )

    @app.post("/api/bulk")
    def bulk():
        d = request.get_json(silent=True) or {}
        emails = d.get("emails", [])
        if not isinstance(emails, list):
            return jsonify(error="emails must be a list"), 400
        tag = str(d.get("tag", ""))[:100]
        for e in emails:
            q("UPDATE emails SET tag=? WHERE email=?", (tag, str(e).strip().lower()))
        return jsonify(count=len(emails))

    @app.post("/api/domaincheck")
    def domaincheck():
        body = request.get_json(silent=True) or {}
        d = str(body.get("domain", "")).strip().lower().split("@")[-1]
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", d):
            return jsonify(error="Thik domain din"), 400

        def record(name: str, prefix: str) -> str:
            try:
                for r in dns.resolver.resolve(name, "TXT", lifetime=5):
                    t = b"".join(r.strings).decode("utf-8", "replace")
                    if t.lower().startswith(prefix):
                        return t
                return "Nei"
            except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
                return "Nei"
            except Exception:
                return "Check fail (internet/DNS)"

        return jsonify(
            domain=d,
            spf=record(d, "v=spf1"),
            dmarc=record("_dmarc." + d, "v=dmarc1"),
        )

    @app.post("/api/columns")
    def columns():
        if "file" not in request.files:
            return jsonify(error="CSV ba XLSX file din"), 400
        try:
            rows = read_table(request.files["file"])
            if not rows:
                return jsonify(error="File ta khali"), 400
            return jsonify(headers=rows[0], count=max(0, len(rows) - 1))
        except Exception:
            return jsonify(error="CSV ba XLSX file din (prothom row-e column naam)"), 400

    @app.post("/api/import-map")
    def import_map():
        if "file" not in request.files:
            return jsonify(error="File select korun"), 400
        try:
            rows = read_table(request.files["file"])[1:]
            pick = {
                k: int(request.form[k])
                for k in ("email", "name", "company", "phone")
                if request.form.get(k, "") != ""
            }
            email_col = pick.pop("email")
        except Exception:
            return jsonify(error="File ar Email column select korun"), 400
        new = old = bad = 0
        for r in rows:
            m = rx.search(r[email_col]) if 0 <= email_col < len(r) else None
            if not m:
                bad += 1
                continue
            e = m.group().strip(".").lower()
            if q("SELECT 1 FROM emails WHERE email=?", (e,)):
                old += 1
            else:
                q(
                    "INSERT INTO emails(email,domain,source,collected) VALUES(?,?,?,?)",
                    (e, e.split("@", 1)[1], "column import", time.strftime("%Y-%m-%d %H:%M")),
                )
                new += 1
            for k, i in pick.items():
                col_name = ALLOWED_MAP_FIELDS.get(k)
                if col_name and 0 <= i < len(r) and r[i]:
                    q(f"UPDATE emails SET {col_name}=? WHERE email=?", (r[i][:200], e))
        log("import", f"column import: {new} notun")
        return jsonify(new=new, updated=old, skipped=bad)
