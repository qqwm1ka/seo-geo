"""Shared helpers for growth.py and changes.py: search tables from API or CSV, statistics, Google ranking updates."""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import re
import urllib.parse

import _net
import dashboard

UPDATES_URL = "https://status.search.google.com/incidents.json"
ALLOW_LOCAL = False  # tests only
MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september",
                                      "october", "november", "december"), 1)}


# ---------- statistics ----------
def poisson_cdf(k: int, lam: float) -> float:
    """P(X <= k) for Poisson(lam)."""
    if lam <= 0:
        return 1.0
    if lam > 700:
        return 0.5 * math.erfc((lam - k - 0.5) / math.sqrt(2 * lam))
    term = total = math.exp(-lam)
    for i in range(1, int(k) + 1):
        term *= lam / i
        total += term
    return min(1.0, total)


def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) for Binomial(n, p)."""
    if n <= 0 or k >= n:
        return 1.0
    if k < 0:
        return 0.0
    p = min(max(p, 1e-9), 1 - 1e-9)
    if n > 1000:
        return 0.5 * math.erfc((n * p - k - 0.5) / math.sqrt(2 * n * p * (1 - p)))
    return min(1.0, sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(int(k) + 1)))


# ---------- dates ----------
def parse_range(text: str) -> tuple[dt.date, dt.date]:
    a, b = text.split("..", 1)
    r = dt.date.fromisoformat(a.strip()), dt.date.fromisoformat(b.strip())
    if r[0] > r[1]:
        raise ValueError(f"дата начала позже конца: {text}")
    return r


def show_range(r) -> str:
    return f"{r[0].isoformat()}..{r[1].isoformat()}" if r else "период не указан"


# ---------- tables ----------
FIELDS = (("impressions", r"impressions|показы|shows"), ("clicks", r"clicks|клики"), ("ctr", r"\bctr\b"),
          ("position", r"position|позици"), ("query", r"quer(y|ies)|запрос|keyword"), ("page", r"\bpages?\b|страниц|\burl\b|адрес"))
PREV_RX = re.compile(r"prev|предыдущ|прошл|\bдо\b", re.I)


def number(text: str, whole: bool = False):
    t = re.sub(r"[\s\u00a0\u202f%]", "", str(text or ""))
    if t in ("", "-", "—", "–"):
        return None
    if whole and re.fullmatch(r"\d{1,3}([.,]\d{3})+", t):
        t = re.sub(r"[.,]", "", t)
    try:
        return float(t.replace(",", "."))
    except ValueError:
        return None


def map_header(header: list[str]) -> dict[int, str]:
    """Column index -> field. A second column of the same metric is the previous period (compare export)."""
    out, seen = {}, set()
    for i, h in enumerate(header):
        name = h.strip().lstrip("\ufeff").lower().replace("_", " ")
        if re.search(r"(click|клик)\w* (position|позици)|позици\w* клик", name):
            continue  # average click position from Вебмастер, not used
        for field, rx in FIELDS:
            if re.search(rx, name):
                if field in ("query", "page"):
                    key = field
                else:
                    key = "prev_" + field if PREV_RX.search(name) or field in seen else field
                if key not in out.values():
                    out[i] = key
                    seen.add(field)
                break
    return out


def read_table(path: str) -> list[dict]:
    """CSV from Search Console, Вебмастер, gsc.py or typed by hand. Understands Russian and English headers."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        text = fh.read()
    first = text.splitlines()[0] if text.strip() else ""
    delim = max(",;\t", key=first.count)
    rows = list(csv.reader(text.splitlines(), delimiter=delim))
    if not rows:
        return []
    cols = map_header(rows[0])
    names = set(cols.values())
    if not names & {"query", "page"} or not {"clicks", "impressions"} <= names:
        raise ValueError(f"{path}: в первой строке нужны колонки «запрос» или «страница», «клики» и «показы». Нашёл: {rows[0]}")
    out = []
    for r in rows[1:]:
        item = {}
        for i, key in cols.items():
            v = r[i] if i < len(r) else ""
            item[key] = v.strip() if key in ("query", "page") else number(v, key.endswith(("clicks", "impressions")))
        if not (item.get("query") or item.get("page")):
            continue
        for k in ("clicks", "impressions"):
            item[k] = item.get(k) or 0
        out.append(item)
    return out


def norm_url(u: str) -> str:
    p = urllib.parse.urlsplit(u.strip())
    return f"{p.netloc.lower().removeprefix('www.')}{p.path.rstrip('/') or '/'}" + (f"?{p.query}" if p.query else "")


# ---------- APIs ----------
def gsc_rows(site: str, token: str, period, dims: list[str]) -> list[dict]:
    url = f"{dashboard.GSC_BASE}/sites/{urllib.parse.quote(site, safe='')}/searchAnalytics/query"
    rows, start = [], 0
    while True:
        chunk = dashboard._req(url, headers={"Authorization": f"Bearer {token}"}, body={
            "startDate": period[0].isoformat(), "endDate": period[1].isoformat(), "dimensions": dims,
            "rowLimit": 25000, "startRow": start, "dataState": "final"}).get("rows", [])
        for r in chunk:
            rows.append({**dict(zip(dims, r["keys"])), "clicks": r["clicks"], "impressions": r["impressions"], "position": r["position"]})
        if len(chunk) < 25000 or start >= 100000:
            return rows
        start += 25000


def yandex_rows(host: str, token: str, period, limit: int = 1500) -> list[dict]:
    h = {"Authorization": f"OAuth {token}"}
    uid = dashboard._req(f"{dashboard.WM_BASE}/user", headers=h)["user_id"]
    want, hid = host.rstrip("/").lower(), None
    for x in dashboard._req(f"{dashboard.WM_BASE}/user/{uid}/hosts", headers=h).get("hosts", []):
        if want in (x.get("ascii_host_url", "").rstrip("/").lower(), x.get("unicode_host_url", "").rstrip("/").lower()):
            hid = x["host_id"]
    if not hid:
        raise dashboard.ApiError(f"сайт {host} не найден в Вебмастере этого аккаунта")
    rows, offset = [], 0
    while offset < limit:
        chunk = dashboard._req(f"{dashboard.WM_BASE}/user/{uid}/hosts/{urllib.parse.quote(hid, safe='')}/search-queries/popular?"
                               + urllib.parse.urlencode([("order_by", "TOTAL_SHOWS"), ("query_indicator", "TOTAL_SHOWS"),
                                                         ("query_indicator", "TOTAL_CLICKS"), ("query_indicator", "AVG_SHOW_POSITION"),
                                                         ("limit", 500), ("offset", offset), ("date_from", period[0].isoformat()),
                                                         ("date_to", period[1].isoformat())]), headers=h).get("queries", [])
        for q in chunk:
            ind = q.get("indicators", {})
            rows.append({"query": q.get("query_text"), "clicks": ind.get("TOTAL_CLICKS") or 0,
                         "impressions": ind.get("TOTAL_SHOWS") or 0, "position": ind.get("AVG_SHOW_POSITION")})
        if len(chunk) < 500:
            break
        offset += 500
    return rows


# ---------- Google ranking updates ----------
def google_updates() -> list[dict]:
    """Official list, newest first. Google often announces an update weeks before the rollout, so the dates come from the texts."""
    res = _net.fetch(UPDATES_URL, timeout=20, allow_local=ALLOW_LOCAL)
    if res.get("status") != 200:
        raise dashboard.ApiError(f"список апдейтов Google не открылся: {res.get('error') or res.get('status')}")
    out = []
    for i in json.loads(_net.decode(res)):
        if i.get("service_name") != "Ranking":
            continue
        start, note = None, ""
        for u in sorted(i.get("updates", []), key=lambda u: u.get("when", "")):
            text = u.get("text", "")
            note = note or text
            if start is None and re.match(r"\W*released\b", text, re.I):
                start = dt.date.fromisoformat(u["when"][:10])
                m = re.search(r"\bon ([A-Z][a-z]+) (\d{1,2}), (\d{4})", text.split(".")[0])
                if m and m[1].lower() in MONTHS:
                    start = dt.date(int(m[3]), MONTHS[m[1].lower()], int(m[2]))
        announced_only = start is None and any(re.match(r"\W*preannounced\b", u.get("text", ""), re.I) for u in i.get("updates", []))
        if start is None and not announced_only:
            start = dt.date.fromisoformat(i["begin"][:10])
        end = dt.date.fromisoformat(i["end"][:10]) if i.get("end") else None
        out.append({"name": i.get("external_desc", ""), "start": start, "end": end,
                    "status": "анонсирован" if announced_only else "идёт" if end is None else "завершён",
                    "note": re.sub(r"\s*<[^>]+>", "", note)[:300]})
    return out


def overlapping(updates: list[dict], period) -> list[dict]:
    today = dt.date.today()
    return [u for u in updates if u["start"] and period and u["start"] <= period[1] and (u["end"] or today) >= period[0]]


def show_update(u: dict) -> str:
    if u["start"] is None:
        return f"{u['name']} (анонсирован, ещё не начался)"
    end = u["end"].strftime("%d.%m.%Y") if u["end"] else "идёт"
    return f"{u['name']} ({u['start'].strftime('%d.%m.%Y')} – {end})"
