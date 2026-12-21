#!/usr/bin/env python3
"""Owner dashboard: one page with search, visits, leads, SEO scores and AI mentions instead of four cabinets.

Usage:
  python3 -I dashboard.py --config seo-audit/dashboard.json --html seo-audit/dashboard.html [--json metrics.json]
  python3 -I dashboard.py --site https://site.ru --gsc-site sc-domain:site.ru --metrika 12345678 --webmaster https://site.ru \
      --ga4 123456789 --days 28 --html admin/index.html
  python3 -I dashboard.py auth-google --client-id ID --client-secret SECRET --out ~/.config/seo-geo/google.json

Sources (each optional, missing ones are skipped and listed on the page):
  Search Console  GOOGLE_REFRESH_TOKEN + GOOGLE_CLIENT_ID (+ GOOGLE_CLIENT_SECRET), or GOOGLE_ACCESS_TOKEN / GSC_ACCESS_TOKEN
  GA4             same Google token (scope analytics.readonly)
  Яндекс Метрика  YANDEX_OAUTH_TOKEN (or METRIKA_TOKEN)
  Вебмастер       YANDEX_OAUTH_TOKEN (or YANDEX_WEBMASTER_TOKEN)
  Local files     <audit-dir>/history.jsonl (scores), ai-mentions.jsonl, cabinets.jsonl (numbers taken by hand or browser)
Read-only. Tokens are read from the environment or --google-creds file and never written into the output.
"""
from __future__ import annotations

import argparse
import datetime as dt
import http.server
import json
import os
import secrets
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402

GSC_BASE = "https://www.googleapis.com/webmasters/v3"
GA4_BASE = "https://analyticsdata.googleapis.com/v1beta"
MET_BASE = "https://api-metrika.yandex.net"
WM_BASE = "https://api.webmaster.yandex.net/v4"
TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
ALLOW_LOCAL = False  # tests only
SCOPES = "https://www.googleapis.com/auth/webmasters.readonly https://www.googleapis.com/auth/analytics.readonly"
AI_SOURCES = r"chatgpt|openai|perplexity|claude\.ai|gemini|copilot|deepseek|alice\.yandex|ya\.ru/alice"
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "dashboard.html")


class ApiError(Exception):
    pass


def _req(url: str, *, headers: dict, body: dict | None = None, form: dict | None = None) -> dict:
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers = {**headers, "Content-Type": "application/json"}
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers = {**headers, "Content-Type": "application/x-www-form-urlencoded"}
    res = _net.fetch(url, method="POST" if data is not None else "GET", headers=headers, data=data,
                     timeout=60, allow_local=ALLOW_LOCAL, max_bytes=50 * 1024 * 1024)
    if res.get("status") not in (200, 201):
        raise ApiError(f"{res.get('status') or ''} {res.get('error') or _net.decode(res)[:200]}".strip())
    return json.loads(_net.decode(res) or "{}")


# ---------- tokens ----------
def google_token(creds_file: str | None) -> str | None:
    tok = os.environ.get("GOOGLE_ACCESS_TOKEN") or os.environ.get("GSC_ACCESS_TOKEN")
    if tok:
        return tok
    c = {}
    if creds_file and os.path.exists(os.path.expanduser(creds_file)):
        with open(os.path.expanduser(creds_file), encoding="utf-8") as f:
            c = json.load(f)
    cid = os.environ.get("GOOGLE_CLIENT_ID") or c.get("client_id")
    secret = os.environ.get("GOOGLE_CLIENT_SECRET") or c.get("client_secret")
    refresh = os.environ.get("GOOGLE_REFRESH_TOKEN") or c.get("refresh_token")
    if not (cid and refresh):
        return None
    form = {"grant_type": "refresh_token", "client_id": cid, "refresh_token": refresh}
    if secret:
        form["client_secret"] = secret
    return _req(TOKEN_URL, headers={}, form=form)["access_token"]


def yandex_token(kind: str) -> str | None:
    extra = "METRIKA_TOKEN" if kind == "metrika" else "YANDEX_WEBMASTER_TOKEN"
    return os.environ.get("YANDEX_OAUTH_TOKEN") or os.environ.get(extra)


# ---------- periods ----------
def periods(days: int, lag: int) -> tuple[tuple[dt.date, dt.date], tuple[dt.date, dt.date]]:
    end = dt.date.today() - dt.timedelta(days=lag)
    cur = (end - dt.timedelta(days=days - 1), end)
    prev = (cur[0] - dt.timedelta(days=days), cur[0] - dt.timedelta(days=1))
    return cur, prev


def split(daily: dict[str, float], cur, prev) -> tuple[float, float]:
    c = sum(v for d, v in daily.items() if cur[0].isoformat() <= d <= cur[1].isoformat())
    p = sum(v for d, v in daily.items() if prev[0].isoformat() <= d <= prev[1].isoformat())
    return c, p


# ---------- sources ----------
def gsc(site: str, token: str, days: int) -> dict:
    cur, prev = periods(days, 3)
    url = f"{GSC_BASE}/sites/{urllib.parse.quote(site, safe='')}/searchAnalytics/query"
    h = {"Authorization": f"Bearer {token}"}

    def q(dims, start, end, limit):
        return _req(url, headers=h, body={"startDate": start.isoformat(), "endDate": end.isoformat(),
                                           "dimensions": dims, "rowLimit": limit}).get("rows", [])
    rows = q(["date"], prev[0], cur[1], 1000)
    clicks = {r["keys"][0]: r["clicks"] for r in rows}
    impr = {r["keys"][0]: r["impressions"] for r in rows}
    posw = {r["keys"][0]: r["position"] * r["impressions"] for r in rows}
    c_cl, p_cl = split(clicks, cur, prev)
    c_im, p_im = split(impr, cur, prev)
    c_pw, p_pw = split(posw, cur, prev)
    out = {"period": [cur[0].isoformat(), cur[1].isoformat()],
           "clicks": (c_cl, p_cl), "impressions": (c_im, p_im),
           "position": (round(c_pw / c_im, 1) if c_im else None, round(p_pw / p_im, 1) if p_im else None),
           "daily_clicks": clicks}
    out["queries"] = [{"engine": "Google", "query": r["keys"][0], "clicks": r["clicks"], "impressions": r["impressions"],
                       "position": round(r["position"], 1)} for r in q(["query"], cur[0], cur[1], 25)]
    out["pages"] = [{"url": r["keys"][0], "clicks": r["clicks"], "impressions": r["impressions"],
                     "position": round(r["position"], 1)} for r in q(["page"], cur[0], cur[1], 15)]
    return out


def ga4(prop: str, token: str, days: int) -> dict:
    cur, prev = periods(days, 1)
    url = f"{GA4_BASE}/properties/{prop}:runReport"
    h = {"Authorization": f"Bearer {token}"}
    body = {"dateRanges": [{"startDate": prev[0].isoformat(), "endDate": cur[1].isoformat()}],
            "dimensions": [{"name": "date"}, {"name": "sessionDefaultChannelGroup"}],
            "metrics": [{"name": "sessions"}, {"name": "keyEvents"}], "limit": 100000}
    organic, leads = {}, {}
    for r in _req(url, headers=h, body=body).get("rows", []):
        d = r["dimensionValues"][0]["value"]
        d = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        sessions, key = float(r["metricValues"][0]["value"]), float(r["metricValues"][1]["value"])
        leads[d] = leads.get(d, 0) + key
        if r["dimensionValues"][1]["value"] == "Organic Search":
            organic[d] = organic.get(d, 0) + sessions
    ai_body = {"dateRanges": [{"startDate": cur[0].isoformat(), "endDate": cur[1].isoformat()}],
               "dimensions": [{"name": "sessionSource"}], "metrics": [{"name": "sessions"}],
               "dimensionFilter": {"filter": {"fieldName": "sessionSource",
                                              "stringFilter": {"matchType": "PARTIAL_REGEXP", "value": AI_SOURCES,
                                                               "caseSensitive": False}}}}
    ai = [{"source": r["dimensionValues"][0]["value"], "sessions": int(float(r["metricValues"][0]["value"]))}
          for r in _req(url, headers=h, body=ai_body).get("rows", [])]
    return {"search_visits": split(organic, cur, prev), "leads": split(leads, cur, prev),
            "daily_search_visits": organic, "ai_sessions": ai}


def metrika(counter: str, token: str, days: int) -> dict:
    cur, prev = periods(days, 1)
    params = {"ids": counter, "metrics": "ym:s:visits,ym:s:anyGoalConversionRate",
              "dimensions": "ym:s:date,ym:s:lastTrafficSource", "date1": prev[0].isoformat(),
              "date2": cur[1].isoformat(), "limit": 100000, "accuracy": "full"}
    data = _req(f"{MET_BASE}/stat/v1/data?{urllib.parse.urlencode(params)}", headers={"Authorization": f"OAuth {token}"})
    organic, leads = {}, {}
    for r in data.get("data", []):
        d = r["dimensions"][0].get("name")
        src = r["dimensions"][1]
        visits, rate = r["metrics"][0] or 0, r["metrics"][1] or 0
        leads[d] = leads.get(d, 0) + visits * rate / 100
        if src.get("id") == "organic" or "поиск" in (src.get("name") or "").lower():
            organic[d] = organic.get(d, 0) + visits
    c_l, p_l = split(leads, cur, prev)
    return {"search_visits": split(organic, cur, prev), "leads": (round(c_l), round(p_l)), "daily_search_visits": organic}


def webmaster(host: str, token: str, days: int) -> dict:
    h = {"Authorization": f"OAuth {token}"}
    uid = _req(f"{WM_BASE}/user", headers=h)["user_id"]
    want = host.rstrip("/").lower()
    hid = None
    for x in _req(f"{WM_BASE}/user/{uid}/hosts", headers=h).get("hosts", []):
        if want in (x.get("ascii_host_url", "").rstrip("/").lower(), x.get("unicode_host_url", "").rstrip("/").lower()):
            hid = x["host_id"]
    if not hid:
        raise ApiError(f"сайт {host} не найден в Вебмастере этого аккаунта")
    base = f"{WM_BASE}/user/{uid}/hosts/{urllib.parse.quote(hid, safe='')}"
    summ = _req(base + "/summary", headers=h)
    cur, prev = periods(days, 3)
    hist = _req(base + "/search-queries/all/history?" + urllib.parse.urlencode(
        [("query_indicator", "TOTAL_SHOWS"), ("query_indicator", "TOTAL_CLICKS"),
         ("date_from", prev[0].isoformat()), ("date_to", cur[1].isoformat())]), headers=h)
    ind = hist.get("indicators", {})

    def series(name):
        return {p["date"][:10]: p.get("value") or 0 for p in ind.get(name, [])}
    clicks, shows = series("TOTAL_CLICKS"), series("TOTAL_SHOWS")
    pop = _req(base + "/search-queries/popular?" + urllib.parse.urlencode(
        [("order_by", "TOTAL_CLICKS"), ("query_indicator", "TOTAL_SHOWS"), ("query_indicator", "TOTAL_CLICKS"),
         ("query_indicator", "AVG_SHOW_POSITION"), ("limit", 25),
         ("date_from", cur[0].isoformat()), ("date_to", cur[1].isoformat())]), headers=h)
    queries = [{"engine": "Яндекс", "query": q.get("query_text"), "clicks": q["indicators"].get("TOTAL_CLICKS"),
                "impressions": q["indicators"].get("TOTAL_SHOWS"),
                "position": round(q["indicators"]["AVG_SHOW_POSITION"], 1) if q["indicators"].get("AVG_SHOW_POSITION") else None}
               for q in pop.get("queries", [])]
    return {"sqi": summ.get("sqi"), "indexed": summ.get("searchable_pages_count"),
            "clicks": split(clicks, cur, prev), "impressions": split(shows, cur, prev),
            "daily_clicks": clicks, "queries": queries}


# ---------- local files ----------
def read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if ln:
                try:
                    out.append(json.loads(ln))
                except json.JSONDecodeError:
                    pass
    return out


# ---------- assemble ----------
def kpi(items: list, id_: str, label: str, pair, source: str, better: str = "up", unit: str = "") -> None:
    if pair is None or pair[0] is None:
        return
    items.append({"id": id_, "label": label, "value": pair[0], "prev": pair[1], "better": better,
                  "unit": unit, "source": source})


def collect(cfg: dict) -> dict:
    days = int(cfg.get("days") or 28)
    audit = cfg.get("audit_dir") or "seo-audit"
    m = {"site": cfg.get("site"), "title": cfg.get("title") or cfg.get("site") or "Сайт", "days": days,
         "updated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "kpi": [], "series": {"lines": []},
         "queries": [], "pages": [], "ai_sessions": [], "sources": [], "errors": []}
    got = {}

    def run(name, fn, *args):
        try:
            got[name] = fn(*args)
            m["sources"].append(name)
        except (ApiError, KeyError, ValueError, TypeError) as exc:
            m["errors"].append(f"{name}: {exc}")

    gtok = None
    if cfg.get("gsc_site") or cfg.get("ga4"):
        try:
            gtok = google_token(cfg.get("google_creds"))
        except ApiError as exc:
            m["errors"].append(f"Google: не удалось обновить токен: {exc}")
        if not gtok and not any(e.startswith("Google") for e in m["errors"]):
            m["errors"].append("Google: нет токена (GOOGLE_REFRESH_TOKEN и GOOGLE_CLIENT_ID), Search Console и GA4 пропущены")
    if cfg.get("gsc_site") and gtok:
        run("Search Console", gsc, cfg["gsc_site"], gtok, days)
    if cfg.get("ga4") and gtok:
        run("GA4", ga4, str(cfg["ga4"]), gtok, days)
    if cfg.get("metrika"):
        t = yandex_token("metrika")
        run("Метрика", metrika, str(cfg["metrika"]), t, days) if t else m["errors"].append("Метрика: нет YANDEX_OAUTH_TOKEN")
    if cfg.get("webmaster"):
        t = yandex_token("webmaster")
        run("Вебмастер", webmaster, cfg["webmaster"], t, days) if t else m["errors"].append("Вебмастер: нет YANDEX_OAUTH_TOKEN")

    # visits and leads: Metrika first, then GA4
    web = got.get("Метрика") or got.get("GA4")
    wsrc = "Метрика" if got.get("Метрика") else "GA4"
    if web:
        kpi(m["kpi"], "leads", "Заявки", web["leads"], wsrc + (", визиты с целью" if wsrc == "Метрика" else ", ключевые события"))
        kpi(m["kpi"], "search_visits", "Визиты из поиска", web["search_visits"], wsrc)
    g, y = got.get("Search Console"), got.get("Вебмастер")
    if g:
        kpi(m["kpi"], "g_clicks", "Клики из Google", g["clicks"], "Search Console")
        kpi(m["kpi"], "g_impr", "Показы в Google", g["impressions"], "Search Console")
        kpi(m["kpi"], "g_pos", "Средняя позиция в Google", g["position"], "Search Console", better="down")
        m["queries"] += g["queries"]
        m["pages"] = g["pages"]
    if y:
        kpi(m["kpi"], "y_clicks", "Клики из Яндекса", y["clicks"], "Вебмастер")
        kpi(m["kpi"], "y_impr", "Показы в Яндексе", y["impressions"], "Вебмастер")
        if y.get("indexed") is not None:
            m["kpi"].append({"id": "y_index", "label": "Страниц в поиске Яндекса", "value": y["indexed"], "prev": None,
                             "better": "up", "unit": "", "source": "Вебмастер"})
        if y.get("sqi") is not None:
            m["kpi"].append({"id": "sqi", "label": "ИКС", "value": y["sqi"], "prev": None, "better": "up", "unit": "",
                             "source": "Вебмастер"})
        m["queries"] += y["queries"]
    if got.get("GA4"):
        m["ai_sessions"] = got["GA4"]["ai_sessions"]

    # daily series for the chart: current period
    cur, _ = periods(days, 3 if (g or y) else 1)
    dates = [(cur[0] + dt.timedelta(days=i)).isoformat() for i in range(days)]
    m["series"]["dates"] = dates
    if g:
        m["series"]["lines"].append({"id": "google", "label": "Клики Google", "values": [g["daily_clicks"].get(d, 0) for d in dates]})
    if y:
        m["series"]["lines"].append({"id": "yandex", "label": "Клики Яндекса", "values": [y["daily_clicks"].get(d, 0) for d in dates]})
    if web and not (g or y):
        m["series"]["lines"].append({"id": "visits", "label": "Визиты из поиска", "values": [web["daily_search_visits"].get(d, 0) for d in dates]})

    # local files
    m["scores"] = [{"date": r.get("date"), **(r.get("scores") or {})} for r in read_jsonl(os.path.join(audit, "history.jsonl"))]
    m["ai"] = read_jsonl(os.path.join(audit, "ai-mentions.jsonl"))
    snaps = read_jsonl(os.path.join(audit, "cabinets.jsonl"))
    m["snapshots"] = snaps
    if snaps and not (g or y or web):
        last, before = snaps[-1], (snaps[-2] if len(snaps) > 1 else {})

        def pair(path):
            def get(d):
                for k in path.split("."):
                    d = (d or {}).get(k) if isinstance(d, dict) else None
                return d
            return (get(last), get(before)) if get(last) is not None else None
        for id_, label, path, better in (("leads", "Заявки", "leads", "up"), ("search_visits", "Визиты из поиска", "visits_search", "up"),
                                         ("g_clicks", "Клики из Google", "google.clicks", "up"),
                                         ("g_impr", "Показы в Google", "google.impressions", "up"),
                                         ("g_pos", "Средняя позиция в Google", "google.position", "down"),
                                         ("y_clicks", "Клики из Яндекса", "yandex.clicks", "up"),
                                         ("y_impr", "Показы в Яндексе", "yandex.impressions", "up"),
                                         ("y_index", "Страниц в поиске Яндекса", "yandex.indexed", "up"),
                                         ("sqi", "ИКС", "yandex.sqi", "up")):
            kpi(m["kpi"], id_, label, pair(path), f"снимок кабинетов {last.get('date')}", better)
        m["days"] = last.get("period_days") or days
        m["snapshot_mode"] = True
    m["queries"].sort(key=lambda q: -(q.get("clicks") or 0))
    return m


def render_html(m: dict, template: str = TEMPLATE) -> str:
    with open(template, encoding="utf-8") as f:
        tpl = f.read()
    payload = json.dumps(m, ensure_ascii=False).replace("</", "<\\/")
    if "/*METRICS*/null" not in tpl:
        raise SystemExit("в шаблоне нет метки /*METRICS*/null")
    return tpl.replace("/*METRICS*/null", payload, 1)


# ---------- one-time Google consent ----------
def auth_google(client_id: str, client_secret: str | None, out: str) -> None:
    state = secrets.token_urlsafe(16)
    box = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            box.update({k: v[0] for k, v in qs.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("Готово, окно можно закрыть.".encode())

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    redirect = f"http://127.0.0.1:{srv.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
                                                   "scope": SCOPES, "access_type": "offline", "prompt": "consent", "state": state})
    print("Открой ссылку в браузере, войди в Google-аккаунт с доступом к Search Console и GA4 и разреши чтение:\n" + url, file=sys.stderr)
    while "code" not in box and "error" not in box:
        srv.handle_request()
    if box.get("state") != state or "code" not in box:
        sys.exit(f"вход не завершён: {box.get('error', 'неверный state')}")
    form = {"grant_type": "authorization_code", "code": box["code"], "client_id": client_id, "redirect_uri": redirect}
    if client_secret:
        form["client_secret"] = client_secret
    tok = _req(TOKEN_URL, headers={}, form=form)
    if "refresh_token" not in tok:
        sys.exit("Google не выдал refresh_token: удали доступ приложения в настройках аккаунта и повтори")
    out = os.path.expanduser(out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"client_id": client_id, "client_secret": client_secret, "refresh_token": tok["refresh_token"]}, f)
    print(f"сохранено: {out} (права 600). Значения из файла положи в секреты сервера или CI, в репозиторий не коммить.", file=sys.stderr)


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "auth-google":
        ap = argparse.ArgumentParser(prog="dashboard.py auth-google")
        ap.add_argument("--client-id", required=True)
        ap.add_argument("--client-secret")
        ap.add_argument("--out", default="~/.config/seo-geo/google.json")
        a = ap.parse_args(sys.argv[2:])
        auth_google(a.client_id, a.client_secret, a.out)
        return
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="JSON с site, title, gsc_site, ga4, metrika, webmaster, days, audit_dir, google_creds")
    for k in ("site", "title", "gsc-site", "ga4", "metrika", "webmaster", "audit-dir", "google-creds"):
        ap.add_argument(f"--{k}")
    ap.add_argument("--days", type=int)
    ap.add_argument("--html", help="куда записать страницу (данные внутри файла)")
    ap.add_argument("--json", help="куда записать metrics.json")
    ap.add_argument("--template", default=TEMPLATE)
    a = ap.parse_args()
    cfg = {}
    if a.config:
        with open(a.config, encoding="utf-8") as f:
            cfg = json.load(f)
    for k in ("site", "title", "gsc_site", "ga4", "metrika", "webmaster", "audit_dir", "google_creds", "days"):
        v = getattr(a, k)
        if v is not None:
            cfg[k] = v
    m = collect(cfg)
    for e in m["errors"]:
        print("пропущено: " + e, file=sys.stderr)
    if a.json:
        _net.dump(m, a.json)
    if a.html:
        with open(a.html, "w", encoding="utf-8") as f:
            f.write(render_html(m, a.template))
        print(f"страница: {a.html}", file=sys.stderr)
    if not a.json and not a.html:
        print(json.dumps(m, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
