"""Shared helpers: safe HTTP fetch, SSRF guard, robots.txt parsing (RFC 9309 + Yandex)."""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (compatible; seo-geo-audit/1.0)"
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = 20


class BlockedHost(Exception):
    pass


def _check_host(host: str, allow_local: bool) -> None:
    if allow_local:
        return
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise BlockedHost(f"DNS не разрешился: {host} ({exc})") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise BlockedHost(f"{host} -> {ip}: приватный адрес, нужен --allow-local")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


_opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))


def fetch(url: str, *, method: str = "GET", allow_local: bool = False, timeout: int = TIMEOUT,
          max_bytes: int = MAX_BYTES, headers: dict | None = None, data: bytes | None = None,
          max_redirects: int = 10, retries: int = 1) -> dict:
    """Fetch URL following redirects manually. Never raises; returns dict with 'error' on failure."""
    chain: list[dict] = []
    current = url
    start = time.time()
    for _ in range(max_redirects + 1):
        parts = urllib.parse.urlsplit(current)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return {"url": url, "final_url": current, "status": None, "redirects": chain,
                    "error": f"неподдерживаемый URL: {current}"}
        try:
            _check_host(parts.hostname, allow_local)
        except BlockedHost as exc:
            return {"url": url, "final_url": current, "status": None, "redirects": chain, "error": str(exc)}
        req_headers = {"User-Agent": UA, "Accept": "*/*", "Accept-Language": "ru,en;q=0.8"}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(current, method=method, headers=req_headers, data=data)
        resp = None
        last_exc = None
        for attempt in range(retries + 1):
            try:
                resp = _opener.open(req, timeout=timeout)
                break
            except urllib.error.HTTPError as exc:
                resp = exc
                break
            except Exception as exc:  # network errors
                last_exc = exc
                if attempt < retries:
                    time.sleep(1 + attempt)
        if resp is None:
            return {"url": url, "final_url": current, "status": None, "redirects": chain,
                    "error": f"{type(last_exc).__name__}: {last_exc}"}
        status = resp.status if hasattr(resp, "status") else resp.code
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        if status in (301, 302, 303, 307, 308) and "location" in hdrs:
            nxt = urllib.parse.urljoin(current, hdrs["location"])
            chain.append({"url": current, "status": status, "to": nxt})
            try:
                resp.close()
            except Exception:
                pass
            current = nxt
            if status == 303:
                method, data = "GET", None
            continue
        body = b""
        if method != "HEAD":
            try:
                body = resp.read(max_bytes + 1)
            except Exception as exc:
                return {"url": url, "final_url": current, "status": status, "redirects": chain,
                        "headers": hdrs, "error": f"read: {exc}"}
        try:
            resp.close()
        except Exception:
            pass
        return {"url": url, "final_url": current, "status": status, "redirects": chain, "headers": hdrs,
                "body": body[:max_bytes], "truncated": len(body) > max_bytes,
                "elapsed_ms": int((time.time() - start) * 1000)}
    return {"url": url, "final_url": current, "status": None, "redirects": chain, "error": "слишком много редиректов"}


def decode(res: dict) -> str:
    body = res.get("body") or b""
    ctype = (res.get("headers") or {}).get("content-type", "")
    m = re.search(r"charset=([\w-]+)", ctype, re.I)
    enc = m.group(1) if m else None
    if not enc:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", body[:4096], re.I)
        enc = m.group(1).decode("ascii", "ignore") if m else "utf-8"
    try:
        return body.decode(enc, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def origin(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


def with_scheme(url: str) -> str:
    """Address typed by a person: example.com means https://example.com."""
    return url if "://" in url else "https://" + url


def normalize(url: str) -> str:
    """Drop fragment, keep query. Lowercase scheme/host."""
    p = urllib.parse.urlsplit(url)
    path = p.path or "/"
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), path, p.query, ""))


# ---------------- robots.txt ----------------

# bot -> (product tokens to try in order, purpose)
BOTS = {
    "Googlebot": (["googlebot"], "search", "индекс Google и AI Overviews"),
    "Bingbot": (["bingbot", "msnbot"], "search", "индекс Bing → ChatGPT, Copilot"),
    "YandexBot": (["yandexbot", "yandex"], "search", "индекс Яндекса"),
    "YandexAdditional": (["yandexadditional", "yandexadditionalbot", "yandex"], "ai-answers", "ответы Алисы AI"),
    "OAI-SearchBot": (["oai-searchbot"], "ai-search", "индекс ChatGPT search"),
    "ChatGPT-User": (["chatgpt-user"], "ai-user", "заходы ChatGPT по запросу пользователя"),
    "PerplexityBot": (["perplexitybot"], "ai-search", "индекс Perplexity"),
    "Claude-SearchBot": (["claude-searchbot"], "ai-search", "индекс поиска Claude"),
    "GPTBot": (["gptbot"], "ai-training", "обучение OpenAI"),
    "ClaudeBot": (["claudebot"], "ai-training", "обучение Anthropic"),
    "Google-Extended": (["google-extended"], "ai-training", "обучение и grounding Gemini"),
    "Applebot-Extended": (["applebot-extended"], "ai-training", "обучение Apple"),
    "__usage_ai-training": (["__usage_ai-training"], "ai-training", "общий отказ от обучения (черновик)"),
}
SEARCH_CRITICAL = ["Googlebot", "YandexBot", "Bingbot"]
AI_SEARCH = ["OAI-SearchBot", "ChatGPT-User", "PerplexityBot", "Claude-SearchBot", "YandexAdditional"]


def parse_robots(text: str) -> dict:
    groups: list[dict] = []
    sitemaps, clean_params, hosts, crawl_delays, unknown = [], [], [], [], []
    current = None
    last_was_ua = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, val = line.split(":", 1)
        key, val = key.strip().lower(), val.strip()
        if key == "user-agent":
            token = val.split("/")[0].strip().lower()
            if current is None or not last_was_ua:
                current = {"agents": [], "rules": []}
                groups.append(current)
            current["agents"].append(token)
            last_was_ua = True
            continue
        last_was_ua = False
        if key in ("allow", "disallow"):
            if current is None:
                continue
            if key == "disallow" and val == "":
                continue
            current["rules"].append((key, val))
        elif key == "sitemap":
            sitemaps.append(val)
        elif key == "clean-param":
            clean_params.append(val)
        elif key == "host":
            hosts.append(val)
        elif key == "crawl-delay":
            crawl_delays.append(val)
        else:
            unknown.append(key)
    return {"groups": groups, "sitemaps": sitemaps, "clean_params": clean_params, "hosts": hosts,
            "crawl_delays": crawl_delays, "unknown_directives": sorted(set(unknown))}


def _pattern_to_re(pat: str):
    anchored = pat.endswith("$")
    if anchored:
        pat = pat[:-1]
    rx = "".join(".*" if ch == "*" else re.escape(ch) for ch in pat)
    return re.compile("^" + rx + ("$" if anchored else ""))


def rules_for(parsed: dict, tokens: list[str]) -> tuple[list, str]:
    for tok in tokens:
        rules = [r for g in parsed["groups"] if tok in g["agents"] for r in g["rules"]]
        if any(tok in g["agents"] for g in parsed["groups"]):
            return rules, tok
    rules = [r for g in parsed["groups"] if "*" in g["agents"] for r in g["rules"]]
    return rules, "*" if any("*" in g["agents"] for g in parsed["groups"]) else "(нет группы)"


def is_allowed(parsed: dict, tokens: list[str], path: str) -> tuple[bool, str, str]:
    """Return (allowed, matched_rule, group)."""
    rules, group = rules_for(parsed, tokens)
    best = None
    for kind, pat in rules:
        if _pattern_to_re(pat).match(path):
            score = (len(pat), kind == "allow")
            if best is None or score > best[0]:
                best = (score, kind, pat)
    if best is None:
        return True, "", group
    return best[1] == "allow", f"{best[1].capitalize()}: {best[2]}", group


def brief_missing(out: str | None) -> str | None:
    """Reminder for the agent: results go to seo-audit/, but nobody has answered the brief yet."""
    import os
    folder = os.path.dirname(os.path.abspath(out)) if out else ""
    if os.path.basename(folder) != "seo-audit" or os.path.exists(os.path.join(folder, "brief.md")):
        return None
    return ("СТОП: нет seo-audit/brief.md. Следующий шаг — задать пользователю вопросы брифа (references/brief.md) и дождаться ответов. "
            "До этого не менять файлы сайта. Узкая задача или прямое «без вопросов» — исключение.")


def dump(obj, out: str | None) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    if out:
        import os
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"сохранено: {out}", file=sys.stderr)
    else:
        print(text)
