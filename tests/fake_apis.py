"""Local stand-in for Search Console, GA4, Metrika and Webmaster APIs (tests only). Deterministic data."""
from __future__ import annotations

import datetime as dt
import http.server
import json
import threading
import urllib.parse


def _days(n: int = 70):
    today = dt.date.today()
    return [today - dt.timedelta(days=i) for i in range(n, 0, -1)]


def _val(d: dt.date, base: int, k: int) -> int:
    grow = (d - (dt.date.today() - dt.timedelta(days=70))).days // 6
    return base + (d.toordinal() * k) % 7 + grow


def incidents():
    """Shape of status.search.google.com/incidents.json: one update announced early and released later, one only announced."""
    d = lambda n: (dt.date.today() - dt.timedelta(days=n)).isoformat()
    rel = dt.date.today() - dt.timedelta(days=20)
    return [
        {"service_name": "Ranking", "external_desc": "Next core update", "begin": d(2) + "T10:00:00+00:00",
         "updates": [{"when": d(2) + "T10:00:00+00:00", "text": "Preannounced the next core update, which focuses on freshness."}]},
        {"service_name": "Ranking", "external_desc": "Test core update", "begin": d(40) + "T10:00:00+00:00", "end": d(3) + "T10:00:00+00:00",
         "updates": [{"when": d(5) + "T10:00:00+00:00", "text": f"Released the test core update on {rel.strftime('%B')} {rel.day}, {rel.year}. More text."},
                     {"when": d(40) + "T10:00:00+00:00", "text": "Preannounced the test core update."}]},
        {"service_name": "Serving", "external_desc": "Outage", "begin": d(9) + "T10:00:00+00:00", "updates": []}]


class H(http.server.BaseHTTPRequestHandler):
    def _send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode()
        path = urllib.parse.urlsplit(self.path).path
        if path == "/token":
            return self._send({"access_token": "test-access", "expires_in": 3600})
        body = json.loads(raw or "{}")
        if path.startswith("/webmasters/v3/sites/") and path.endswith("/searchAnalytics/query"):
            dims = body["dimensions"]
            if dims == ["date"]:
                rows = [{"keys": [d.isoformat()], "clicks": _val(d, 3, 3), "impressions": _val(d, 60, 5), "position": 8.0}
                        for d in _days() if body["startDate"] <= d.isoformat() <= body["endDate"]]
            elif dims == ["query", "page"]:
                rows = [{"keys": [f"запрос {i}", f"https://site.test/page-{i}/"], "clicks": 40, "impressions": 500, "position": 3.2} for i in range(6)]
                rows.append({"keys": ["плохой сниппет", "https://site.test/bad/"], "clicks": 5, "impressions": 900, "position": 3.1})
            elif dims == ["page"] and body.get("rowLimit") == 25000:
                late = body["endDate"] >= (dt.date.today() - dt.timedelta(days=20)).isoformat()
                rows = [{"keys": ["https://site.test/lost/"], "clicks": 10 if late else 90, "impressions": 900, "position": 9.0 if late else 4.0},
                        {"keys": ["https://site.test/ok/"], "clicks": 200, "impressions": 3000, "position": 5.0}]
            elif dims == ["query"]:
                rows = [{"keys": [f"запрос {i}"], "clicks": 20 - i, "impressions": 300 - i * 10, "position": 3.0 + i} for i in range(5)]
            else:
                rows = [{"keys": [f"https://site.test/page-{i}/"], "clicks": 15 - i, "impressions": 200 - i * 9, "position": 4.0 + i} for i in range(4)]
            return self._send({"rows": rows})
        if path.startswith("/v1beta/properties/") and path.endswith(":runReport"):
            if body["dimensions"][0]["name"] == "sessionSource":
                return self._send({"rows": [{"dimensionValues": [{"value": "chatgpt.com"}], "metricValues": [{"value": "4"}]}]})
            rng = body["dateRanges"][0]
            rows = []
            for d in _days():
                if rng["startDate"] <= d.isoformat() <= rng["endDate"]:
                    ds = d.strftime("%Y%m%d")
                    rows.append({"dimensionValues": [{"value": ds}, {"value": "Organic Search"}], "metricValues": [{"value": str(_val(d, 10, 2))}, {"value": "1"}]})
                    rows.append({"dimensionValues": [{"value": ds}, {"value": "Direct"}], "metricValues": [{"value": "5"}, {"value": "0"}]})
            return self._send({"rows": rows})
        self._send({"error": "unknown " + path}, 404)

    def do_GET(self):
        sp = urllib.parse.urlsplit(self.path)
        if sp.path == "/incidents.json":
            return self._send(incidents())
        q = urllib.parse.parse_qs(sp.query)
        if self.headers.get("Authorization", "").split(" ")[-1] in ("", "bad"):
            return self._send({"message": "no token"}, 403)
        if sp.path == "/stat/v1/data":
            d1, d2 = q["date1"][0], q["date2"][0]
            data = []
            for d in _days():
                if d1 <= d.isoformat() <= d2:
                    data.append({"dimensions": [{"name": d.isoformat()}, {"id": "organic", "name": "Переходы из поисковых систем"}], "metrics": [float(_val(d, 12, 4)), 10.0]})
                    data.append({"dimensions": [{"name": d.isoformat()}, {"id": "direct", "name": "Прямые заходы"}], "metrics": [6.0, 0.0]})
            return self._send({"data": data, "totals": []})
        if sp.path == "/v4/user":
            return self._send({"user_id": 77})
        if sp.path == "/v4/user/77/hosts":
            return self._send({"hosts": [{"host_id": "https:site.test:443", "ascii_host_url": "https://site.test/", "unicode_host_url": "https://site.test/"}]})
        base = "/v4/user/77/hosts/https:site.test:443"
        p = urllib.parse.unquote(sp.path)
        if p == base + "/summary":
            return self._send({"sqi": 30, "searchable_pages_count": 14, "excluded_pages_count": 2})
        if p == base + "/search-queries/all/history":
            d1, d2 = q["date_from"][0], q["date_to"][0]
            days = [d for d in _days() if d1 <= d.isoformat() <= d2]
            return self._send({"indicators": {
                "TOTAL_CLICKS": [{"date": d.isoformat() + "T00:00:00.000+03:00", "value": _val(d, 2, 5)} for d in days],
                "TOTAL_SHOWS": [{"date": d.isoformat() + "T00:00:00.000+03:00", "value": _val(d, 40, 2)} for d in days]}})
        if p == base + "/search-queries/popular":
            return self._send({"queries": [{"query_text": f"яндекс запрос {i}", "indicators": {"TOTAL_CLICKS": 9 - i, "TOTAL_SHOWS": 120 - i * 7, "AVG_SHOW_POSITION": 6.5 + i}} for i in range(3)]})
        self._send({"error": "unknown " + p}, 404)


def start() -> tuple[http.server.ThreadingHTTPServer, str]:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def patch(dashboard, base: str) -> None:
    dashboard.GSC_BASE = base + "/webmasters/v3"
    dashboard.GA4_BASE = base + "/v1beta"
    dashboard.MET_BASE = base
    dashboard.WM_BASE = base + "/v4"
    dashboard.TOKEN_URL = base + "/token"
    dashboard.ALLOW_LOCAL = True
