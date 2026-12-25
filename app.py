import csv
import io
import ipaddress
import os
import re
import socket
import sqlite3
import sys
import time
import urllib.robotparser
from contextlib import closing
from datetime import datetime
from urllib.parse import urljoin, urlparse

import dns.resolver
import openpyxl
import requests
from flask import Flask, abort, jsonify, render_template, request, send_file

import features


def _resource_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


app = Flask(__name__, template_folder=_resource_path("templates"))
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
app.config["TEMPLATES_AUTO_RELOAD"] = False
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0

RX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ROLES = {"info", "support", "admin", "sales", "contact", "noreply", "no-reply"}
UA = "EmailIntel/1.0"
DEFAULT_DISPOSABLE = (
    "mailinator.com\nguerrillamail.com\n10minutemail.com\n"
    "tempmail.com\ntemp-mail.org\nyopmail.com\ntrashmail.com\n"
)


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def ensure_disposable_file() -> str:
    path = os.path.abspath("disposable.txt")
    if not os.path.exists(path):
        bundled = _resource_path("disposable.txt")
        content = DEFAULT_DISPOSABLE
        if os.path.exists(bundled) and os.path.abspath(bundled) != path:
            with open(bundled, encoding="utf-8", errors="replace") as src:
                content = src.read() or DEFAULT_DISPOSABLE
        with open(path, "w", encoding="utf-8") as dst:
            dst.write(content)
    return path


def q(sql: str, args=()):
    with closing(sqlite3.connect("data.db", timeout=15)) as c, c:
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute(sql, args)]


def init_db() -> None:
    q(
        "CREATE TABLE IF NOT EXISTS emails("
        "email TEXT PRIMARY KEY, domain TEXT, status TEXT DEFAULT 'NEW', "
        "reason TEXT DEFAULT '', confidence INT DEFAULT 0, source TEXT, "
        "collected TEXT, verified TEXT)"
    )
    q("CREATE TABLE IF NOT EXISTS log(at TEXT, kind TEXT, info TEXT)")
    existing_cols = {r["name"] for r in q("PRAGMA table_info(emails)")}
    for col in ("tag", "note", "fav", "name", "company", "phone"):
        if col not in existing_cols:
            q(f"ALTER TABLE emails ADD {col} TEXT DEFAULT ''")


init_db()
ensure_disposable_file()


def log(kind: str, info: str) -> None:
    q("INSERT INTO log VALUES(?,?,?)", (now(), kind, str(info)[:400]))


@app.before_request
def guard():
    host = (request.host or "").split(":")[0].lower()
    if host not in ("127.0.0.1", "localhost"):
        abort(403)
    if request.method != "GET" and request.headers.get("X-App") != "1":
        abort(403)


def get_json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@app.get("/api/health")
def health():
    return jsonify(ok=True)


@app.post("/api/meta")
def meta():
    d = get_json_body()
    email = str(d.get("email", "")).strip().lower()
    if not email:
        return jsonify(error="Email missing"), 400
    q(
        "UPDATE emails SET tag=?, note=?, fav=? WHERE email=?",
        (
            str(d.get("tag", ""))[:100],
            str(d.get("note", ""))[:500],
            "yes" if d.get("fav") else "",
            email,
        ),
    )
    return jsonify(ok=True)


@app.route("/api/dispo", methods=["GET", "POST"])
def dispo():
    path = ensure_disposable_file()
    if request.method == "POST":
        d = get_json_body()
        text = str(d.get("text", "")).lower()[:100000]
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    with open(path, encoding="utf-8", errors="replace") as f:
        return jsonify(text=f.read())


features.register(app, q, log, RX)


def save(emails, source: str):
    found = [e.strip(".").lower() for e in emails if "@" in e]
    found = [
        e
        for e in found
        if not e.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"))
    ]
    uniq = sorted(set(found))
    new = 0
    for e in uniq:
        if not q("SELECT 1 FROM emails WHERE email=?", (e,)):
            q(
                "INSERT OR IGNORE INTO emails(email,domain,source,collected) VALUES(?,?,?,?)",
                (e, e.split("@", 1)[1], source, now()),
            )
            new += 1
    return {"emails": uniq, "new": new, "duplicates": len(found) - new}


def is_public_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
        return addr.is_global and not (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        )
    except ValueError:
        return False


def fetch(url: str):
    s = requests.Session()
    s.trust_env = False
    for _ in range(4):
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("Shudhu http/https URL din")
        infos = socket.getaddrinfo(u.hostname, None)
        if not infos or not all(is_public_ip(a[4][0]) for a in infos):
            raise ValueError("Internal address blocked")
        r = s.get(
            url,
            headers={"User-Agent": UA},
            timeout=10,
            stream=True,
            allow_redirects=False,
        )
        try:
            sock = getattr(getattr(r.raw, "_connection", None), "sock", None) or getattr(
                getattr(r.raw, "connection", None), "sock", None
            )
            if sock and not is_public_ip(sock.getpeername()[0]):
                raise ValueError("Internal address blocked")
            if r.is_redirect and r.headers.get("Location"):
                url = urljoin(url, r.headers["Location"])
                continue
            body = b""
            for chunk in r.iter_content(65536):
                body += chunk
                if len(body) > 1_000_000:
                    break
            return r.status_code, body.decode(r.encoding or "utf-8", "replace"), url
        finally:
            r.close()
    raise ValueError("Onek beshi redirect")


def allowed(url: str) -> bool:
    u = urlparse(url)
    try:
        code, text, _ = fetch(f"{u.scheme}://{u.netloc}/robots.txt")
    except (ValueError, LookupError, OSError, requests.RequestException):
        return False
    if code in (401, 403) or code >= 500:
        return False
    p = urllib.robotparser.RobotFileParser()
    p.parse(text.splitlines() if code == 200 else [])
    return p.can_fetch(UA, url)


@app.post("/api/collect")
def collect():
    d = get_json_body()
    url = str(d.get("url", "")).strip()
    if not url:
        return jsonify(error="Website URL din"), 400
    if "://" not in url:
        url = "https://" + url
    try:
        depth = max(1, min(30, int(d.get("depth") or 4)))
    except (TypeError, ValueError):
        depth = 4
    try:
        pages, seen, found = [url], set(), 0
        result = {"emails": [], "new": 0, "duplicates": 0}
        while pages and len(seen) < depth:
            page = pages.pop(0)
            if page in seen:
                continue
            seen.add(page)
            try:
                if not allowed(page):
                    log("blocked", "robots.txt: " + page)
                    continue
                code, html, final = fetch(page)
            except (ValueError, LookupError, OSError, requests.RequestException):
                if len(seen) == 1:
                    raise
                continue
            time.sleep(1)
            if code != 200:
                continue
            found += 1
            r = save(
                RX.findall(html.replace("%40", "@").replace("&#64;", "@")), final
            )
            result["emails"] = sorted(set(result["emails"] + r["emails"]))
            result["new"] += r["new"]
            result["duplicates"] += r["duplicates"]
            for h in re.findall(r'<a\s[^>]*?href=["\']([^"\'#]+)', html, re.I):
                link = urljoin(final, h.replace("&amp;", "&"))
                lu = urlparse(link)
                if lu.scheme not in ("http", "https"):
                    continue
                if lu.netloc != urlparse(final).netloc or link in seen or link in pages:
                    continue
                if lu.path.lower().endswith(
                    (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".zip", ".mp4", ".webp", ".svg")
                ):
                    continue
                if re.search("contact|about", link, re.I):
                    pages.insert(0, link)
                elif len(pages) < 100:
                    pages.append(link)
        log("scan", f"{url}: {len(result['emails'])} email")
        if not found:
            return jsonify(error="Page pora jayni (robots.txt ba HTTP error)"), 400
        return jsonify(result)
    except (ValueError, OSError, requests.RequestException) as e:
        return jsonify(error=str(e)[:150]), 400


@app.post("/api/extract")
def extract():
    text = request.form.get("text", "")
    for f in [x for x in request.files.getlist("file") if x.filename]:
        ext = f.filename.lower().rsplit(".", 1)[-1]
        if ext in ("txt", "csv", "html"):
            text += "\n" + f.read().decode("utf-8", "replace")
        elif ext == "xlsx":
            wb = None
            try:
                wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
                text += "\n" + "\n".join(
                    str(v)
                    for ws in wb.worksheets
                    for row in ws.iter_rows(values_only=True)
                    for v in row
                    if v is not None
                )
            except Exception:
                return jsonify(error="Excel file ta pora jacche na"), 400
            finally:
                if wb is not None:
                    wb.close()
        elif ext in ("pdf", "docx"):
            try:
                text += "\n" + features.document_text("." + ext, f)
            except Exception:
                return (
                    jsonify(error="PDF/DOCX file ta pora jacche na (password ba noshto file?)"),
                    400,
                )
        else:
            return jsonify(error="Shudhu txt, csv, html, xlsx, pdf, docx"), 400
    r = save(RX.findall(text), "import")
    r["typos"] = [
        f"{e} -> {features.suggest(e)}" for e in r["emails"] if features.suggest(e)
    ]
    r["invalid"] = [
        t for t in re.split(r"[\s,;<>]+", text) if "@" in t and not RX.search(t)
    ][:100]
    log("import", f"{len(r['emails'])} email")
    return jsonify(r)


def check(e: str):
    local, sep, domain = e.partition("@")
    if (
        not sep
        or not RX.fullmatch(e)
        or ".." in e
        or local.startswith(".")
        or local.endswith(".")
    ):
        return "INVALID", "Format thik nei", 99
    with open(ensure_disposable_file(), encoding="utf-8", errors="replace") as f:
        dispo_set = set(f.read().split())
    if domain in dispo_set:
        return "DISPOSABLE", "Temporary mail domain", 95
    try:
        mx = dns.resolver.resolve(domain, "MX", lifetime=5)
        if all(str(m.exchange) == "." for m in mx):
            return "INVALID", "Domain mail ney na", 95
    except dns.resolver.NXDOMAIN:
        return "INVALID", "Domain nei", 95
    except dns.resolver.NoAnswer:
        try:
            dns.resolver.resolve(domain, "A", lifetime=5)
        except Exception:
            return "UNKNOWN", "MX/A record paoa jayni", 30
        return "RISKY", "MX record nei", 40
    except Exception:
        return "UNKNOWN", "DNS check fail", 0
    if local in ROLES:
        return "ROLE-BASED", "Role address, domain mail ney", 60
    return "DOMAIN-OK", "Domain mail ney; mailbox confirm kora hoyni", 60


import extras

deep = extras.register(app, q, log, check, now)


@app.post("/api/verify")
def verify():
    body = get_json_body()
    raw_list = body.get("emails", [])
    if not isinstance(raw_list, list):
        return jsonify(error="emails must be a list"), 400
    out = []
    for raw in raw_list[:20]:
        e = str(raw).strip().lower()[:254]
        if not e:
            continue
        s, why, c = deep(e, body)
        tip = features.suggest(e)
        if tip:
            why += f" | Typo? {tip}"
        domain = e.partition("@")[2]
        q(
            "INSERT INTO emails(email,domain,source,collected) VALUES(?,?,?,?) "
            "ON CONFLICT(email) DO NOTHING",
            (e, domain, "verify", now()),
        )
        q(
            "UPDATE emails SET status=?, reason=?, confidence=?, verified=? WHERE email=?",
            (s, why, c, now(), e),
        )
        out.append({"email": e, "status": s, "reason": why, "confidence": c})
    log("verify", f"{len(out)} email")
    return jsonify(out)


@app.get("/api/data")
def data():
    rows = q("SELECT * FROM emails ORDER BY collected DESC, email")
    block = {r["value"] for r in q("SELECT value FROM suppress")}
    for r in rows:
        r.update(
            type=features.kind(r["domain"]),
            blocked=r["email"] in block or r["domain"] in block,
        )
    scans = q("SELECT COUNT(*) n FROM log WHERE kind='scan'")[0]["n"]
    return jsonify(
        emails=rows,
        log=q("SELECT * FROM log ORDER BY rowid DESC LIMIT 12"),
        scans=scans,
    )


@app.post("/api/delete")
def delete():
    body = get_json_body()
    emails = body.get("emails", [])
    if not isinstance(emails, list):
        return jsonify(error="emails must be a list"), 400
    for e in emails:
        q("DELETE FROM emails WHERE email=?", (str(e).strip().lower(),))
    return jsonify(ok=True)


@app.post("/api/export")
def export():
    body = get_json_body()
    wanted = {str(x).strip().lower() for x in body.get("emails", [])}
    fmt = str(body.get("format", "csv")).lower()
    if fmt not in ("csv", "xlsx", "txt"):
        return jsonify(error="Unsupported format"), 400
    cols = [
        "email",
        "domain",
        "status",
        "reason",
        "confidence",
        "source",
        "collected",
        "verified",
        "tag",
        "note",
        "fav",
        "name",
        "company",
        "phone",
    ]

    def safe(v):
        if not isinstance(v, str) or fmt == "txt":
            return v
        v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v)
        return "'" + v if v and v[0] in "=+-@\t\r" else v

    block = {r["value"] for r in q("SELECT value FROM suppress")}
    rows = [
        [safe(r[c]) for c in cols]
        for r in q("SELECT * FROM emails")
        if r["email"] in wanted and r["email"] not in block and r["domain"] not in block
    ]
    out = io.BytesIO()
    if fmt == "xlsx":
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(cols + ["type"])
        for r in rows:
            ws.append(r + [features.kind(r[1])])
        wb.save(out)
        wb.close()
    else:
        s = io.StringIO()
        if fmt == "csv":
            csv.writer(s).writerows(
                [cols + ["type"]] + [r + [features.kind(r[1])] for r in rows]
            )
        else:
            s.write("\n".join(r[0] for r in rows))
        out.write(s.getvalue().encode("utf-8-sig" if fmt == "csv" else "utf-8"))
    out.seek(0)
    return send_file(out, as_attachment=True, download_name="emails." + fmt)


@app.get("/")
def home():
    return render_template("index.html")


if __name__ == "__main__":
    app.run("127.0.0.1", 5000, threaded=True, use_reloader=False)
