import ipaddress
import json
import os
import secrets
import smtplib
import socket
import time

import dns.resolver
import requests
from cryptography.fernet import Fernet
from flask import Response, jsonify, request

PROVIDERS = ["abstract", "hunter", "zerobounce", "neverbounce"]


def cipher() -> Fernet:
    if not os.path.exists("secret.key"):
        with open("secret.key", "wb") as f:
            f.write(Fernet.generate_key())
    with open("secret.key", "rb") as f:
        return Fernet(f.read())


def config() -> dict:
    try:
        with open("keys.bin", "rb") as f:
            data = json.loads(cipher().decrypt(f.read()))
            if isinstance(data, dict):
                data.setdefault("provider", "")
                data.setdefault("keys", {})
                return data
    except Exception:
        pass
    return {"provider": "", "keys": {}}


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


def api_verify(p: str, key: str, email: str):
    """Returns (status, reason, confidence). Never expose exception text containing keys."""
    def get_json(url: str, **kwargs):
        res = requests.get(url, timeout=20, allow_redirects=False, **kwargs)
        res.raise_for_status()
        return res.json()

    if p == "abstract":
        v = get_json(
            "https://emailreputation.abstractapi.com/v1/",
            params={"email": email},
            headers={"Authorization": "Bearer " + key},
        )["email_deliverability"]["status"]
    elif p == "hunter":
        v = get_json(
            "https://api.hunter.io/v2/email-verifier",
            params={"email": email, "api_key": key},
        )["data"]["status"]
    elif p == "zerobounce":
        v = get_json(
            "https://api.zerobounce.net/v2/validate",
            params={"email": email, "api_key": key, "ip_address": ""},
        )["status"]
    else:
        v = get_json(
            "https://api.neverbounce.com/v4/single/check",
            params={"email": email, "key": key},
        )["result"]

    status = {
        "deliverable": "VALID",
        "valid": "VALID",
        "undeliverable": "INVALID",
        "invalid": "INVALID",
        "accept_all": "CATCH-ALL",
        "catch-all": "CATCH-ALL",
        "catchall": "CATCH-ALL",
        "disposable": "DISPOSABLE",
        "spamtrap": "RISKY",
        "abuse": "RISKY",
        "do_not_mail": "RISKY",
    }.get(str(v).lower(), "UNKNOWN")
    return status, f"{p} API: {v}", 90 if status in ("VALID", "INVALID") else 50


def smtp_verify(email: str):
    """RCPT check only. DATA is never sent, so no email is transmitted."""
    if "@" not in email:
        return "INVALID", "Format thik nei", 99
    domain = email.split("@", 1)[1]
    try:
        mx = sorted(
            dns.resolver.resolve(domain, "MX", lifetime=5), key=lambda m: m.preference
        )
        ip = socket.gethostbyname(str(mx[0].exchange).rstrip("."))
        if not is_public_ip(ip):
            return "UNKNOWN", "SMTP: internal address blocked", 0
        time.sleep(2)
        with smtplib.SMTP(timeout=8) as s:
            s.connect(ip, 25)
            s.ehlo_or_helo_if_needed()
            s.mail("")
            code, msg = s.rcpt(email)
            if code == 250:
                if s.rcpt(f"{secrets.token_hex(10)}@{domain}")[0] == 250:
                    return "CATCH-ALL", "Server sob address ney", 40
                return "VALID", "SMTP: address accept, random address reject", 85
            if code in (550, 551, 553) and b"5.1.1" in msg:
                return "INVALID", "SMTP: mailbox nei (5.1.1)", 90
            return "UNKNOWN", f"SMTP inconclusive ({code})", 30
    except Exception:
        return "UNKNOWN", "SMTP inconclusive (port 25 blocked hote pare)", 0


def register(app, q, log, check, now):
    def deep(email: str, body: dict):
        result = check(email)
        if result[0] not in ("DOMAIN-OK", "ROLE-BASED"):
            return result
        c = config()
        p = c["provider"]
        if body.get("api") and p and p in c["keys"]:
            try:
                log("api", p)
                return api_verify(p, c["keys"][p], email)
            except Exception:
                log("api-error", p + ": request fail (key/credit/network dekhun)")
                return "UNKNOWN", "API request fail", 0
        return smtp_verify(email) if body.get("smtp") else result

    @app.route("/api/config", methods=["GET", "POST"])
    def settings():
        c = config()
        if request.method == "POST":
            d = request.get_json(silent=True) or {}
            p = str(d.get("provider", "")).strip().lower()
            if p and p not in PROVIDERS:
                return jsonify(error="Unknown provider"), 400
            c["provider"] = p
            key = str(d.get("key", "")).strip()
            if p and key:
                c["keys"][p] = key
            with open("keys.bin", "wb") as f:
                f.write(cipher().encrypt(json.dumps(c).encode()))
        return jsonify(
            provider=c["provider"],
            saved=list(c["keys"]),
            usage=q("SELECT COUNT(*) n FROM log WHERE kind='api'")[0]["n"],
            errors=q(
                "SELECT at, info FROM log WHERE kind='api-error' ORDER BY rowid DESC LIMIT 5"
            ),
        )

    @app.post("/api/test")
    def test_key():
        c = config()
        p = c["provider"]
        if not p or p not in c["keys"]:
            return jsonify(error="Age provider select kore API key Save korun"), 400
        try:
            log("api", p + " test")
            s, why, _ = api_verify(p, c["keys"][p], "test@gmail.com")
        except Exception:
            log("api-error", p + ": test fail")
            return jsonify(error="API test fail: key/credit/internet check korun"), 400
        return jsonify(status=s, reason=why)

    @app.post("/api/business")
    def business():
        key = config()["keys"].get("hunter")
        if not key:
            return jsonify(error="Settings-e Hunter.io API key save korun"), 400
        body = request.get_json(silent=True) or {}
        name = str(body.get("name", "")).strip()[:100]
        if not name:
            return jsonify(error="Company name ba domain din"), 400
        try:
            log("api", "hunter search")
            res = requests.get(
                "https://api.hunter.io/v2/domain-search",
                params={
                    ("domain" if "." in name and " " not in name else "company"): name,
                    "type": "generic",
                    "api_key": key,
                },
                timeout=20,
                allow_redirects=False,
            )
            res.raise_for_status()
            d = res.json().get("data") or {}
            found = [
                str(e["value"]).strip().lower()
                for e in d.get("emails", [])
                if e.get("value") and "@" in str(e["value"])
            ]
        except Exception:
            log("api-error", "hunter search fail")
            return jsonify(error="Search fail: key, credit ba naam check korun"), 400
        for e in found:
            q(
                "INSERT OR IGNORE INTO emails(email,domain,source,collected) VALUES(?,?,?,?)",
                (e, e.split("@", 1)[1], "hunter.io: " + name, now()),
            )
        return jsonify(domain=d.get("domain"), emails=found)

    @app.get("/api/backup")
    def backup():
        data = json.dumps(
            {
                "emails": q("SELECT * FROM emails"),
                "log": q("SELECT * FROM log"),
                "suppress": q("SELECT value FROM suppress"),
            },
            indent=2,
        )
        return Response(
            data,
            mimetype="application/json",
            headers={"Content-Disposition": "attachment; filename=backup.json"},
        )

    @app.post("/api/restore")
    def restore():
        if "file" not in request.files:
            return jsonify(error="Backup JSON file select korun"), 400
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
        try:
            saved = json.load(request.files["file"])
            rows = [
                [r.get(c) if r.get(c) is not None else {"status": "NEW", "confidence": 0}.get(c, "") for c in cols]
                for r in saved["emails"]
            ]
            total = lambda: q("SELECT COUNT(*) n FROM emails")[0]["n"]
            before = total()
            placeholders = ",".join("?" * len(cols))
            col_sql = ",".join(cols)
            for r in rows:
                q(f"INSERT OR IGNORE INTO emails({col_sql}) VALUES({placeholders})", r)
            for r in saved.get("suppress", []):
                val = str(r.get("value", "")).strip().lower()
                if val:
                    q("INSERT OR IGNORE INTO suppress VALUES(?)", (val,))
        except Exception:
            return jsonify(error="Backup file thik nei"), 400
        return jsonify(count=total() - before)

    return deep
