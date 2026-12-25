# -*- coding: utf-8 -*-
"""Memo Web Analyzer: bounded, read-only website audit engine."""
from __future__ import annotations

import html
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse, urldefrag
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "raporlar"
MAX_PAGES = 12
MAX_LINK_CHECKS = 40
MAX_IMAGE_CHECKS = 20
MAX_BYTES = 2_000_000
TIMEOUT = 12
JOBS = {}
JOBS_LOCK = threading.Lock()


class AuditError(ValueError):
    pass


def _public_host(host: str) -> None:
    if not host or host.lower() in {"localhost"} or host.endswith(".local"):
        raise AuditError("Yerel veya geçersiz adreslere izin verilmiyor.")
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addresses = {ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host, None)}
        except socket.gaierror as exc:
            raise AuditError("Alan adı çözümlenemedi.") from exc
    for address in addresses:
        if not address.is_global:
            raise AuditError("Özel ağ veya yerel IP adresleri analiz edilemez.")


def normalize_url(value: str) -> str:
    value = (value or "").strip()
    if not value:
        raise AuditError("Lütfen bir web adresi gir.")
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise AuditError("Geçerli bir HTTP veya HTTPS adresi gir.")
    _public_host(parsed.hostname)
    return value


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlparse(newurl)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise AuditError("Güvenli olmayan yönlendirme engellendi.")
        _public_host(parsed.hostname)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = build_opener(SafeRedirect())


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.in_title = False
        self.meta = {}
        self.h1 = []
        self.images = []
        self.links = []
        self.canonical = ""
        self.text_chars = 0
        self.forms = []
        self._h1 = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key:
                self.meta[key] = a.get("content", "")
        elif tag == "h1":
            self.h1.append("")
            self._h1 = True
        elif tag == "img":
            self.images.append({"src": a.get("src", ""), "alt": a.get("alt")})
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "link" and "canonical" in (a.get("rel") or "").lower():
            self.canonical = a.get("href", "")
        elif tag == "form":
            self.forms.append(a.get("action", ""))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "h1":
            self._h1 = False

    def handle_data(self, data):
        clean = data.strip()
        if self.in_title:
            self.title += clean + " "
        if self._h1 and self.h1:
            self.h1[-1] += clean + " "
        self.text_chars += len(clean)


def _fetch(url: str, method="GET", limit=MAX_BYTES):
    parsed = urlparse(url)
    _public_host(parsed.hostname or "")
    req = Request(url, method=method, headers={
        "User-Agent": "MemoWebAnalyzer/1.0 (+read-only website audit)",
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        "Accept-Encoding": "identity",
        "Range": f"bytes=0-{limit - 1}" if method == "GET" else "",
    })
    req.remove_header("Range") if not req.get_header("Range") else None
    start = time.perf_counter()
    try:
        with OPENER.open(req, timeout=TIMEOUT) as response:
            data = response.read(limit + 1) if method == "GET" else b""
            elapsed = round((time.perf_counter() - start) * 1000)
            headers = {k.lower(): v for k, v in response.headers.items()}
            return response.status, response.geturl(), headers, data[:limit], elapsed
    except HTTPError as exc:
        elapsed = round((time.perf_counter() - start) * 1000)
        return exc.code, exc.geturl(), {k.lower(): v for k, v in exc.headers.items()}, b"", elapsed
    except (URLError, TimeoutError, ssl.SSLError, OSError) as exc:
        raise AuditError(f"Siteye erişilemedi: {exc}") from exc


def _issue(items, severity, title, detail, category):
    items.append({"severity": severity, "title": title, "detail": detail, "category": category})


def _check_link(url):
    try:
        status, final, headers, _, ms = _fetch(url, "HEAD", 1024)
        if status in (405, 501):
            status, final, headers, _, ms = _fetch(url, "GET", 1024)
        return {"url": url, "status": status, "ok": 200 <= status < 400, "ms": ms}
    except Exception as exc:
        return {"url": url, "status": None, "ok": False, "error": str(exc)[:180]}


def run_audit(raw_url: str, job_id: str):
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    issues = []
    try:
        start_url = normalize_url(raw_url)
        root = urlparse(start_url)
        domain = root.netloc
        queue = deque([start_url])
        visited = set()
        pages = []
        all_links = []
        image_urls = set()
        total_html = 0
        response_times = []
        root_headers = {}
        root_final = start_url

        while queue and len(visited) < MAX_PAGES:
            url = queue.popleft()
            if url in visited:
                continue
            visited.add(url)
            status, final_url, headers, body, elapsed = _fetch(url)
            response_times.append(elapsed)
            total_html += len(body)
            if url == start_url:
                root_headers, root_final = headers, final_url
            content_type = headers.get("content-type", "")
            if status >= 400:
                _issue(issues, "high", f"Sayfa HTTP {status}", url, "links")
                continue
            if "html" not in content_type.lower() and body[:100].lstrip().lower().startswith(b"<!doctype html") is False and b"<html" not in body[:500].lower():
                continue
            charset = re.search(r"charset=([\w-]+)", content_type, re.I)
            encoding = charset.group(1) if charset else "utf-8"
            source = body.decode(encoding, errors="replace")
            parser = PageParser()
            parser.feed(source)
            mixed_content = len(re.findall(r"""(?:src|href)\s*=\s*["']http://""", source, re.I)) if final_url.startswith("https://") else 0
            page = {
                "url": final_url, "status": status, "title": parser.title.strip(),
                "description": parser.meta.get("description", "").strip(),
                "h1": [x.strip() for x in parser.h1 if x.strip()],
                "images": len(parser.images), "missing_alt": sum(1 for x in parser.images if x.get("alt") is None or not x.get("alt", "").strip()),
                "canonical": parser.canonical, "text_chars": parser.text_chars,
                "viewport": parser.meta.get("viewport", "").strip(),
                "mixed_content": mixed_content,
                "bytes": len(body), "response_ms": elapsed,
            }
            pages.append(page)
            for img in parser.images:
                if img.get("src"):
                    image_urls.add(urljoin(final_url, img["src"]))
            for href in parser.links:
                target = urldefrag(urljoin(final_url, html.unescape(href)))[0]
                p = urlparse(target)
                if p.scheme in ("http", "https"):
                    all_links.append(target)
                    if p.netloc.lower() == root.netloc.lower() and target not in visited and len(queue) < MAX_PAGES * 3:
                        queue.append(target)

            if not page["title"]:
                _issue(issues, "high", "Title etiketi eksik", final_url, "seo")
            elif len(page["title"]) < 15 or len(page["title"]) > 60:
                _issue(issues, "medium", "Title uzunluğu önerilen aralıkta değil", f"{final_url} — {len(page['title'])} karakter", "seo")
            if not page["description"]:
                _issue(issues, "high", "Meta description eksik", final_url, "seo")
            elif len(page["description"]) < 70 or len(page["description"]) > 160:
                _issue(issues, "low", "Meta description uzunluğu kontrol edilmeli", f"{final_url} — {len(page['description'])} karakter", "seo")
            if not page["h1"]:
                _issue(issues, "medium", "H1 başlığı bulunamadı", final_url, "seo")
            elif len(page["h1"]) > 1:
                _issue(issues, "low", "Birden fazla H1 bulundu", f"{final_url} — {len(page['h1'])} adet", "seo")
            if page["missing_alt"]:
                _issue(issues, "medium", "Görsellerde alt metni eksik", f"{final_url} — {page['missing_alt']} görsel", "seo")
            if not page["canonical"]:
                _issue(issues, "low", "Canonical etiketi bulunamadı", final_url, "seo")
            if not page["viewport"]:
                _issue(issues, "medium", "Mobil viewport etiketi eksik", final_url, "seo")
            if mixed_content:
                _issue(issues, "high", "HTTPS sayfasında HTTP kaynak bulundu", f"{final_url} — {mixed_content} olası karma içerik kaynağı.", "security")
            if len(body) >= MAX_BYTES:
                _issue(issues, "low", "HTML boyutu analiz sınırına ulaştı", final_url, "performance")

        # Site-wide technical endpoints
        robots_url = urljoin(start_url, "/robots.txt")
        sitemap_url = urljoin(start_url, "/sitemap.xml")
        try:
            robots_status = _fetch(robots_url, "GET", 100_000)[0]
        except Exception:
            robots_status = 0
        try:
            sitemap_status = _fetch(sitemap_url, "GET", 100_000)[0]
        except Exception:
            sitemap_status = 0
        if robots_status >= 400 or robots_status == 0:
            _issue(issues, "low", "robots.txt bulunamadı", robots_url, "seo")
        if sitemap_status >= 400 or sitemap_status == 0:
            _issue(issues, "low", "sitemap.xml bulunamadı veya okunamadı", sitemap_url, "seo")

        # Inspect a bounded sample of images for transfer size and modern formats.
        image_checks = []
        for image_url in list(image_urls)[:MAX_IMAGE_CHECKS]:
            try:
                status, final, headers, _, ms = _fetch(image_url, "HEAD", 1024)
                length = int(headers.get("content-length", "0") or 0)
                image_checks.append({"url": image_url, "status": status, "bytes": length, "content_type": headers.get("content-type", ""), "ms": ms})
                if length > 300_000:
                    _issue(issues, "medium", "Büyük görsel dosyası", f"{image_url} — yaklaşık {length // 1024} KB.", "performance")
            except Exception as exc:
                image_checks.append({"url": image_url, "status": None, "bytes": 0, "error": str(exc)[:120]})

        checked = []
        unique_links = list(dict.fromkeys(all_links))
        for link in unique_links[:MAX_LINK_CHECKS]:
            # Only check public HTTP(S) links; each request is bounded by timeout.
            checked.append(_check_link(link))
        broken = [x for x in checked if not x["ok"]]
        for item in broken[:15]:
            _issue(issues, "high" if item.get("status", 0) and item["status"] >= 400 else "medium",
                   "Bozuk veya erişilemeyen bağlantı", item["url"] + (f" — HTTP {item['status']}" if item.get("status") else ""), "links")
        if len(unique_links) > MAX_LINK_CHECKS:
            _issue(issues, "low", "Bağlantı kontrol sınırı", f"{len(unique_links)} bağlantının ilk {MAX_LINK_CHECKS} tanesi kontrol edildi.", "links")

        # Response headers and HTTPS/TLS observations
        security_headers = {
            "strict-transport-security": "HSTS",
            "content-security-policy": "Content-Security-Policy",
            "x-content-type-options": "X-Content-Type-Options",
            "x-frame-options": "X-Frame-Options",
            "referrer-policy": "Referrer-Policy",
        }
        missing_security = [label for key, label in security_headers.items() if not root_headers.get(key)]
        for label in missing_security:
            _issue(issues, "medium", f"Güvenlik başlığı eksik: {label}", "Sunucu yanıtında bu başlık görülmedi; uygulama yapınıza göre ekleyin.", "security")
        if root.scheme != "https":
            _issue(issues, "critical", "HTTPS kullanılmıyor", "Site HTTP üzerinden açılıyor; HTTPS ve geçerli TLS sertifikası kullanın.", "security")
        mixed = sum(1 for p in pages if p["url"].startswith("https://"))
        if mixed:
            # Check fetched HTML for HTTP references was not retained; flag is assessed per page below only when available.
            pass

        avg_ms = round(sum(response_times) / max(1, len(response_times)))
        if avg_ms > 2500:
            _issue(issues, "high", "Sunucu yanıtı yavaş", f"Ortalama ilk yanıt süresi {avg_ms} ms.", "performance")
        elif avg_ms > 1000:
            _issue(issues, "medium", "Sunucu yanıtı iyileştirilebilir", f"Ortalama ilk yanıt süresi {avg_ms} ms.", "performance")
        if total_html > 1_000_000:
            _issue(issues, "medium", "İndirilen HTML toplamı yüksek", f"İncelenen HTML toplamı yaklaşık {total_html // 1024} KB.", "performance")
        if len(image_urls) > 100:
            _issue(issues, "low", "Çok sayıda görsel adresi bulundu", f"{len(image_urls)} farklı görsel adresi tespit edildi; görsel optimizasyonunu kontrol edin.", "performance")

        weights = {"critical": 20, "high": 10, "medium": 5, "low": 2}
        score = max(0, 100 - sum(weights[x["severity"]] for x in issues))
        categories = {}
        for cat in ("seo", "performance", "security", "links"):
            subset = [x for x in issues if x["category"] == cat]
            categories[cat] = {"issues": len(subset), "high": sum(x["severity"] in ("critical", "high") for x in subset)}
        result = {
            "id": job_id, "url": start_url, "final_url": root_final, "domain": domain,
            "started_at": started, "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "score": score, "pages_scanned": len(pages), "pages_limit": MAX_PAGES,
            "average_response_ms": avg_ms, "html_bytes": total_html,
            "links_checked": len(checked), "broken_links": len(broken),
            "images_found": len(image_urls), "image_checks": image_checks,
            "robots_status": robots_status, "sitemap_status": sitemap_status,
            "security_headers_missing": missing_security,
            "categories": categories, "pages": pages, "issues": issues,
            "note": "Bu otomatik teknik tarama bir ön kontroldür; Google sıralaması, gerçek kullanıcı deneyimi veya tam güvenlik denetimi garantisi değildir."
        }
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        (REPORT_DIR / f"{job_id}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    except Exception as exc:
        raise AuditError(str(exc)) from exc


def start_audit(url: str) -> str:
    job_id = uuid.uuid4().hex[:12]
    with JOBS_LOCK:
        JOBS[job_id] = {"id": job_id, "status": "running", "progress": "Tarama hazırlanıyor...", "result": None, "error": None}

    def worker():
        try:
            with JOBS_LOCK:
                JOBS[job_id]["progress"] = "Sayfalar, SEO ve sunucu yanıtları inceleniyor..."
            result = run_audit(url, job_id)
            with JOBS_LOCK:
                JOBS[job_id].update(status="done", progress="Analiz tamamlandı.", result=result)
        except Exception as exc:
            with JOBS_LOCK:
                JOBS[job_id].update(status="error", progress="Analiz tamamlanamadı.", error=str(exc))

    threading.Thread(target=worker, daemon=True, name=f"memo-audit-{job_id}").start()
    return job_id


def get_job(job_id: str):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return None
        return dict(job)
