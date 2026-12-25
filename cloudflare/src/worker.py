# -*- coding: utf-8 -*-
"""Memo Cloud: Flask app hosted by Cloudflare Python Workers.

This is the cloud-safe replacement for the old desktop-only Flask entrypoint.
Computer-control features are intentionally not imported or executed here.
"""
import ast
import datetime
import operator
import random
import re
from urllib.parse import quote, urlparse

from flask import Flask, jsonify, request, Response
from pyodide.ffi import run_sync
from workers import wsgi

app = Flask(__name__)
MAX_MESSAGE = 2000


def _db():
    env = request.environ.get("workers.env")
    if env is None or not hasattr(env, "DB"):
        raise RuntimeError("Cloudflare D1 binding 'DB' is missing.")
    return env.DB


def _run(sql, *values):
    statement = _db().prepare(sql)
    if values:
        statement = statement.bind(*values)
    return run_sync(statement.run())


def _rows(sql, *values):
    statement = _db().prepare(sql)
    if values:
        statement = statement.bind(*values)
    result = run_sync(statement.all())
    return getattr(result, "results", []) or []


def _setting(key, default=""):
    rows = _rows("SELECT value FROM settings WHERE key = ? LIMIT 1", key)
    return rows[0]["value"] if rows else default


def _save_message(role, message):
    _run("INSERT INTO messages (role, message) VALUES (?, ?)", role, str(message)[:MAX_MESSAGE])


def _safe_calculate(expression):
    allowed = {
        ast.Add: operator.add, ast.Sub: operator.sub,
        ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
        ast.Pow: operator.pow, ast.USub: operator.neg,
        ast.UAdd: operator.pos,
    }

    def visit(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in allowed:
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 8:
                raise ValueError("Üs çok büyük.")
            value = allowed[type(node.op)](left, right)
            if abs(value) > 10**15:
                raise ValueError("Sonuç çok büyük.")
            return value
        if isinstance(node, ast.UnaryOp) and type(node.op) in allowed:
            return allowed[type(node.op)](visit(node.operand))
        raise ValueError("Desteklenmeyen işlem.")
    return visit(ast.parse(expression, mode="eval").body)


def _normalise(text):
    text = (text or "").strip().lower().translate(str.maketrans({
        "ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u"
    }))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+*/().% -]", " ", text)).strip()


def _reply(message):
    raw = message.strip()
    command = _normalise(raw)
    assistant_name = _setting("assistant_name", "Memo") or "Memo"

    if any(word in command for word in ("merhaba", "selam", "gunaydin", "iyi aksamlar")):
        return {"text": f"Merhaba kanka, ben {assistant_name}. Ne yapalım?", "action": None}
    if "nasilsin" in command:
        return {"text": "İyiyim kanka, görev başındayım. Sen nasılsın?", "action": None}
    if "saat" in command:
        return {"text": "Şu an saat " + datetime.datetime.now().strftime("%H:%M"), "action": None}
    if "tarih" in command or "bugun hangi gun" in command:
        return {"text": "Bugün " + datetime.datetime.now().strftime("%d.%m.%Y"), "action": None}
    if "saka" in command or "fikra" in command:
        return {"text": random.choice([
            "Bilgisayar neden doktora gitmiş? Çünkü virüs kapmış!",
            "Yazılımcı neden denize girmiş? Hata ayıklamak istemiş!"
        ]), "action": None}
    if "yazi tura" in command:
        return {"text": random.choice(["Yazı geldi kanka.", "Tura geldi kanka."]), "action": None}
    if "zar at" in command:
        return {"text": f"Zar attım, {random.randint(1, 6)} geldi.", "action": None}

    calc = re.search(r"([0-9().+*/% -]+)\s*(?:hesapla|kac eder)$", command)
    if calc:
        try:
            return {"text": "Sonuç: " + str(_safe_calculate(calc.group(1))), "action": None}
        except Exception:
            return {"text": "İşlemi anlayamadım. Örnek: 25 + 8 hesapla.", "action": None}

    if command.startswith("ara "):
        query = raw[4:].strip()
        if query:
            return {
                "text": f"{query} için arama sayfasını açıyorum.",
                "action": {"type": "open_url", "url": "https://www.google.com/search?q=" + quote(query)}
            }
    if "web analiz" in command or "siteyi analiz et" in command or "site analizi" in command:
        return {
            "text": "Web Analiz panelini açıyorum. Tarama motorunun Cloudflare uyarlaması sonraki aşamada bağlanacak.",
            "action": {"type": "navigate", "url": "/analiz.html"}
        }

    sites = _rows("SELECT name, url FROM sites ORDER BY name")
    for site in sites:
        if site["name"].lower() in command:
            return {
                "text": f"{site['name']} açılıyor kanka.",
                "action": {"type": "open_url", "url": site["url"]}
            }

    if command in ("yardim", "yardim et", "komutlar", "ne yapabilirsin"):
        return {
            "text": "Şimdilik sohbet, saat/tarih, güvenli hesaplama, şaka, zar-yazı tura, Google araması ve kayıtlı siteleri açma komutlarını destekliyorum. Mikrofon ve ses tarayıcı üzerinden çalışır.",
            "action": None
        }
    return {
        "text": "Bu komutu henüz bulut sürümüne taşımadık kanka. Özellikleri adım adım ekliyoruz.",
        "action": None
    }


@app.get("/api/health")
def health():
    try:
        _rows("SELECT 1 AS ok")
        return jsonify({"ok": True, "service": "memo-cloud", "database": "connected"})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 503


@app.get("/api/durum")
def status():
    rows = _rows(
        "SELECT role, message FROM messages ORDER BY id DESC LIMIT 100"
    )
    rows.reverse()
    return jsonify({
        "sohbet": [{"rol": row["role"], "mesaj": row["message"]} for row in rows],
        "durum": "Cloudflare üzerinde çalışıyor",
        "aktif": True,
        "isim": _setting("assistant_name", "Memo")
    })


@app.post("/api/mesaj")
def send_message():
    data = request.get_json(silent=True) or {}
    message = (data.get("mesaj") or "").strip()
    if not message:
        return jsonify({"success": False, "mesaj": "Boş mesaj gönderilemez."}), 400
    if len(message) > MAX_MESSAGE:
        return jsonify({"success": False, "mesaj": "Mesaj çok uzun."}), 413

    _save_message("Sen", message)
    reply = _reply(message)
    _save_message("Memo", reply["text"])
    return jsonify({"success": True, "cevap": reply["text"], "action": reply["action"]})


@app.get("/api/siteler")
def list_sites():
    return jsonify({row["name"]: row["url"] for row in _rows(
        "SELECT name, url FROM sites ORDER BY name"
    )})


@app.post("/api/siteler")
def add_site():
    data = request.get_json(silent=True) or {}
    name = (data.get("isim") or "").strip().lower()[:50]
    url = (data.get("url") or "").strip()
    if not name or not url:
        return jsonify({"success": False, "mesaj": "Site adı ve adresi gerekli."}), 400
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        return jsonify({"success": False, "mesaj": "Geçerli bir HTTP/HTTPS adresi gir."}), 400
    _run(
        "INSERT INTO sites (name, url) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET url = excluded.url",
        name, url
    )
    return jsonify({"success": True, "mesaj": f"{name} kaydedildi."})


@app.delete("/api/siteler/<path:name>")
def delete_site(name):
    _run("DELETE FROM sites WHERE name = ?", name.lower().strip())
    return jsonify({"success": True, "mesaj": "Site silindi."})


@app.get("/api/ses")
def get_voice_setting():
    return jsonify({"success": True, "sesli": _setting("voice_enabled", "true") == "true"})


@app.post("/api/ses")
def set_voice_setting():
    data = request.get_json(silent=True) or {}
    enabled = "true" if data.get("acik", True) else "false"
    _run(
        "INSERT INTO settings (key, value) VALUES ('voice_enabled', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        enabled
    )
    return jsonify({"success": True, "sesli": enabled == "true"})


@app.get("/analiz")
def analyzer_page():
    return _asset("/analiz.html")


@app.get("/")
@app.get("/<path:path>")
def static_assets(path="index.html"):
    return _asset("/" + (path or "index.html"))


def _asset(path):
    env = request.environ.get("workers.env")
    if env is None or not hasattr(env, "ASSETS"):
        return Response("Static asset binding 'ASSETS' is missing.", status=503)
    response = run_sync(env.ASSETS.fetch("https://assets.local" + path))
    body = run_sync(response.bytes())
    return Response(body, status=response.status, headers=response.headers)


Default = wsgi.entrypoint(app)
