"""End-to-end tests for the skill scripts. Stdlib only, no network: every server is local.

Run from the skill folder:  python3 -m unittest discover -s tests -v
Fixture sites are served on 127.0.0.1:18765 (good) and :18766 (bad); their sitemaps point there.
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
FIX = os.path.join(ROOT, "evals", "fixtures")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dashboard  # noqa: E402
import fake_apis  # noqa: E402


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve(directory: str, port: int = 0) -> tuple[http.server.ThreadingHTTPServer, str]:
    handler = functools.partial(Quiet, directory=directory)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def run(script: str, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, script), *args], capture_output=True,
                          text=True, timeout=180, env={**os.environ, **(env or {})})


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


class Fixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for p in (18765, 18766):
            if not port_free(p):
                raise unittest.SkipTest(f"порт {p} занят, фикстуры не поднять")
        cls.good_srv, cls.good = serve(os.path.join(FIX, "good"), 18765)
        cls.bad_srv, cls.bad = serve(os.path.join(FIX, "bad"), 18766)
        cls.tmp = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.good_srv, cls.bad_srv):
            s.shutdown()
            s.server_close()

    def audit(self, base: str, name: str) -> tuple[dict, str]:
        out, js = os.path.join(self.tmp, name + ".json"), os.path.join(self.tmp, name + "-scores.json")
        r = run("crawl_audit.py", base + "/", "--allow-local", "--delay", "0", "--out", out)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        r = run("score.py", "--audit", out, "--market", "cis", "--json", js)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        with open(js, encoding="utf-8") as f:
            data = json.load(f)
        counts = {p: sum(1 for x in data["findings"] if x["priority"] == p) for p in ("P0", "P1", "P2", "P3")}
        return {"findings": counts, "scores": data["scores"]}, r.stdout

    def test_good_has_no_critical_findings(self):
        scores, report = self.audit(self.good, "good")
        self.assertEqual(scores["findings"]["P0"], 0, report)
        self.assertEqual(scores["findings"]["P1"], 0, report)
        self.assertIn("Локальный адрес без HTTPS", report)
        self.assertNotIn("Сайт работает без HTTPS", report)

    def test_bad_finds_planted_defects(self):
        scores, report = self.audit(self.bad, "bad")
        self.assertGreater(scores["findings"]["P0"] + scores["findings"]["P1"], 0)
        for needle in ("OAI-SearchBot закрыт", "Нет rel=canonical", "Не ровно один H1", "JSON-LD с ошибкой",
                       "Контент рендерится только JavaScript", "текст-инструкция для нейросетей",
                       "закрытые для Googlebot"):
            self.assertIn(needle, report)

    def test_robots_matrix(self):
        r = run("robots_check.py", self.bad + "/", "--allow-local")
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        data = json.loads(r.stdout)
        self.assertIn("OAI-SearchBot", json.dumps(data, ensure_ascii=False))

    def test_launch_check_by_market(self):
        r = run("launch_check.py", self.good + "/", "--allow-local", "--market", "intl", "--site", "client")
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        self.assertNotIn("Bing", r.stdout)
        self.assertNotIn("Вебмастер", r.stdout)
        self.assertIn("Search Console", r.stdout)
        r = run("launch_check.py", self.good + "/", "--allow-local", "--market", "cis", "--site", "client")
        self.assertIn("Вебмастер", r.stdout)
        self.assertNotIn("Bing", r.stdout)

    def test_compare_pages(self):
        md = os.path.join(self.tmp, "cmp.md")
        r = run("compare_pages.py", "--mine", self.bad + "/", "--rival", self.good + "/", "--rival", self.good + "/guide.html",
                "--allow-local", "--delay", "0", "--md", md, "--query", "тест")
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        with open(md, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Чего не хватает", text)
        self.assertIn("| Слов в основном тексте |", text)

    def test_psi_skips_local(self):
        r = run("psi.py", self.good + "/")
        self.assertIn("локальный адрес", r.stderr + r.stdout)


class Images(unittest.TestCase):
    def test_heavy_lazy_image_without_size(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "big.png"), "wb") as f:
            f.write(os.urandom(400 * 1024))
        words = " ".join(["текст"] * 300)
        with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as f:
            f.write(f'<!doctype html><html lang="ru"><head><title>Тест картинок на странице</title></head><body><h1>Тест</h1>'
                    f'<img src="big.png" alt="большая" loading="lazy"><img src="big.png?2" alt="a"><img src="big.png?3" alt="b">'
                    f'<p>{words}</p></body></html>')
        srv, base = serve(d)
        try:
            out, js = os.path.join(d, "a.json"), os.path.join(d, "s.json")
            r = run("crawl_audit.py", base + "/", "--allow-local", "--delay", "0", "--no-sitemap", "--out", out)
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            r = run("score.py", "--audit", out, "--market", "intl", "--json", js)
            for needle in ("Тяжёлые картинки", "loading=\"lazy\"", "без width и height", "без WebP или AVIF"):
                self.assertIn(needle, r.stdout)
        finally:
            srv.shutdown()
            srv.server_close()


class Redirects(unittest.TestCase):
    def test_migrate_check(self):
        routes = {"/old-a": (301, "/new-a"), "/old-b": (302, "/new-b"), "/old-c": (301, "/mid-c"), "/mid-c": (301, "/new-c"),
                  "/old-d": (301, "/"), "/old-wrong": (301, "/new-x")}
        live = {"/", "/new-a", "/new-b", "/new-c", "/new-x"}

        class H(http.server.BaseHTTPRequestHandler):
            def _go(self):
                if self.path in routes:
                    self.send_response(routes[self.path][0])
                    self.send_header("Location", routes[self.path][1])
                elif self.path in live:
                    self.send_response(200)
                else:
                    self.send_response(404)
                self.end_headers()
            do_HEAD = do_GET = _go

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_port}"
        d = tempfile.mkdtemp()
        old = os.path.join(d, "old.xml")
        with open(old, "w", encoding="utf-8") as f:
            f.write('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(
                f"<url><loc>https://old.example/{p}</loc></url>" for p in ("old-a", "old-b", "old-c", "old-d", "old-gone", "old-wrong")) + "</urlset>")
        mp = os.path.join(d, "map.csv")
        with open(mp, "w", encoding="utf-8") as f:
            f.write("old,new\nhttps://old.example/old-wrong,https://old.example/new-wrong\n")
        try:
            out = os.path.join(d, "r.json")
            r = run("migrate_check.py", "--old", old, "--map", mp, "--base", base, "--allow-local", "--delay", "0", "--out", out)
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            with open(out, encoding="utf-8") as f:
                res = {x["old"].rsplit("/", 1)[-1]: [p["text"] for p in x["problems"]] for x in json.load(f)["results"]}
            self.assertEqual(res["old-a"], [])
            self.assertTrue(any("пропала" in t for t in res["old-gone"]))
            self.assertTrue(any("временный" in t for t in res["old-b"]))
            self.assertTrue(any("цепочка" in t for t in res["old-c"]))
            self.assertTrue(any("главную" in t for t in res["old-d"]))
            self.assertTrue(any("не туда" in t for t in res["old-wrong"]))
            draft = os.path.join(d, "draft.csv")
            new = os.path.join(d, "new.xml")
            with open(new, "w", encoding="utf-8") as f:
                f.write("<urlset><url><loc>https://new.example/blog/old-a</loc></url></urlset>")
            r = run("migrate_check.py", "--old", old, "--new", new, "--draft-map", draft)
            with open(draft, encoding="utf-8") as f:
                self.assertIn("https://new.example/blog/old-a", f.read())
        finally:
            srv.shutdown()
            srv.server_close()


class Dashboard(unittest.TestCase):
    def setUp(self):
        self.srv, base = fake_apis.start()
        self.saved = {k: getattr(dashboard, k) for k in ("GSC_BASE", "GA4_BASE", "MET_BASE", "WM_BASE", "TOKEN_URL", "ALLOW_LOCAL")}
        fake_apis.patch(dashboard, base)
        self.env = {k: os.environ.get(k) for k in ("GOOGLE_CLIENT_ID", "GOOGLE_REFRESH_TOKEN", "YANDEX_OAUTH_TOKEN",
                                                   "GOOGLE_ACCESS_TOKEN", "GSC_ACCESS_TOKEN", "METRIKA_TOKEN", "YANDEX_WEBMASTER_TOKEN")}
        for k in self.env:
            os.environ.pop(k, None)
        self.audit = tempfile.mkdtemp()
        with open(os.path.join(self.audit, "history.jsonl"), "w", encoding="utf-8") as f:
            f.write('{"date": "2026-12-07", "scores": {"google": 79, "yandex": 72, "geo": 63}}\n'
                    '{"date": "2026-12-21", "scores": {"google": 100, "yandex": 84, "geo": 93}}\n')
        self.cfg = {"site": "https://site.test", "gsc_site": "https://site.test/", "ga4": "1", "metrika": "2",
                    "webmaster": "https://site.test", "audit_dir": self.audit}

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for k, v in self.saved.items():
            setattr(dashboard, k, v)
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_all_sources(self):
        os.environ.update(GOOGLE_CLIENT_ID="c", GOOGLE_REFRESH_TOKEN="r", YANDEX_OAUTH_TOKEN="y")
        m = dashboard.collect(self.cfg)
        self.assertEqual(m["errors"], [])
        self.assertEqual(set(m["sources"]), {"Search Console", "GA4", "Метрика", "Вебмастер"})
        ids = {k["id"] for k in m["kpi"]}
        self.assertTrue({"leads", "search_visits", "g_clicks", "g_pos", "y_clicks", "y_index", "sqi"} <= ids)
        self.assertEqual(len(m["series"]["dates"]), 28)
        self.assertEqual(len(m["series"]["lines"]), 2)
        self.assertEqual(m["ai_sessions"][0]["source"], "chatgpt.com")
        self.assertEqual(m["scores"][-1]["google"], 100)
        html = dashboard.render_html(m)
        self.assertNotIn("/*METRICS*/null", html)
        self.assertIn("noindex", html)
        self.assertNotIn("test-access", html)  # токен не попадает в страницу

    def test_missing_tokens_do_not_crash(self):
        m = dashboard.collect(self.cfg)
        self.assertEqual(m["sources"], [])
        self.assertTrue(any(e.startswith("Google") for e in m["errors"]))
        self.assertTrue(any(e.startswith("Метрика") for e in m["errors"]))
        self.assertEqual(len(m["scores"]), 2)

    def test_bad_yandex_token_is_reported(self):
        os.environ.update(YANDEX_OAUTH_TOKEN="bad")
        m = dashboard.collect({**self.cfg, "gsc_site": None, "ga4": None})
        self.assertTrue(any(e.startswith("Метрика: 403") for e in m["errors"]), m["errors"])

    def test_snapshot_mode(self):
        with open(os.path.join(self.audit, "cabinets.jsonl"), "w", encoding="utf-8") as f:
            f.write('{"date": "2026-11-20", "google": {"clicks": 10, "impressions": 300}, "leads": 1}\n'
                    '{"date": "2026-12-20", "google": {"clicks": 25, "impressions": 500}, "yandex": {"clicks": 7}, "leads": 3}\n')
        m = dashboard.collect({"site": "https://site.test", "audit_dir": self.audit})
        self.assertTrue(m.get("snapshot_mode"))
        k = {x["id"]: x for x in m["kpi"]}
        self.assertEqual((k["g_clicks"]["value"], k["g_clicks"]["prev"]), (25, 10))
        self.assertEqual(k["y_clicks"]["prev"], None)


class Units(unittest.TestCase):
    def test_score_is_local(self):
        import score
        for u in ("http://127.0.0.1:8000/", "http://localhost/", "http://site.test/", "http://192.168.1.2/"):
            self.assertTrue(score.is_local(u), u)
        self.assertFalse(score.is_local("https://qqwm1ka.dev/"))

    def test_score_history_roundtrip(self):
        import score
        h = os.path.join(tempfile.mkdtemp(), "h.jsonl")
        score.append_history(h, {"date": "2026-12-01", "host": "example.com", "market": "mix", "pages": 3,
                                 "scores": {"google": 70, "yandex": 60, "geo": 50}, "findings": {"P0": 1}})
        prev = score.read_history(h, "example.com", "mix")
        self.assertEqual(prev["scores"]["google"], 70)
        self.assertIsNone(score.read_history(h, "other.com", "mix"))

    def test_update_check_versions(self):
        import update_check
        self.assertEqual(update_check.parse_version("---\nmetadata:\n  version: 1.6.0\n---"), "1.6.0")
        self.assertGreater(update_check.as_tuple("1.10.0"), update_check.as_tuple("1.9.3"))


if __name__ == "__main__":
    unittest.main()
