"""End-to-end tests for the skill scripts. Stdlib only, no network: every server is local.

Run from the skill folder:  python3 -m unittest discover -s tests -v
Fixture sites are served on 127.0.0.1:18765 (good) and :18766 (bad); their sitemaps point there.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import functools
import http.server
import io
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

import _net  # noqa: E402
import _search  # noqa: E402
import changes  # noqa: E402
import dashboard  # noqa: E402
import fake_apis  # noqa: E402
import growth  # noqa: E402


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

    def test_launch_check_owner_keeps_accounts(self):
        r = run("launch_check.py", self.bad + "/", "--allow-local", "--market", "mix", "--site", "client")
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        self.assertIn("Владелец заводит кабинеты на своих аккаунтах", r.stdout)
        self.assertIn("> Чтобы сайт был виден", r.stdout)
        self.assertIn("Пароли мне не нужны", r.stdout)
        self.assertIn("| Яндекс Метрика | «Редактирование» |", r.stdout)
        self.assertNotIn("Регистрируешь ты", r.stdout)
        r = run("launch_check.py", self.bad + "/", "--allow-local", "--market", "mix", "--site", "self")
        self.assertIn("Регистрируешь ты", r.stdout)
        self.assertNotIn("Владелец заводит", r.stdout)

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


def site_dir(pages: dict[str, str], lang: str = "ru") -> str:
    d = tempfile.mkdtemp()
    for name, body in pages.items():
        path = os.path.join(d, name, "index.html") if name else os.path.join(d, "index.html")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body if body.startswith("<!doctype") else
                    f'<!doctype html><html lang="{lang}"><head><title>Страница {name or "главная"}</title></head><body><h1>{name}</h1>{body}</body></html>')
    return d


class Links(unittest.TestCase):
    def crawl(self, d: str, sitemap: list[str], *extra: str) -> tuple[dict, str]:
        srv, base = serve(d)
        try:
            with open(os.path.join(d, "sitemap.xml"), "w", encoding="utf-8") as f:
                f.write('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                        + "".join(f"<url><loc>{base}/{u}</loc></url>" for u in sitemap) + "</urlset>")
            for root, _, files in os.walk(d):  # absolute hreflang needs the port
                for n in files:
                    if n.endswith(".html"):
                        p = os.path.join(root, n)
                        with open(p, encoding="utf-8") as f:
                            t = f.read()
                        with open(p, "w", encoding="utf-8") as f:
                            f.write(t.replace("BASE", base))
            out = os.path.join(d, "a.json")
            r = run("crawl_audit.py", base + "/", "--allow-local", "--delay", "0", "--out", out, *extra)
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            r = run("score.py", "--audit", out, "--market", "cis")
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            with open(out, encoding="utf-8") as f:
                return json.load(f), r.stdout
        finally:
            srv.shutdown()
            srv.server_close()

    def test_orphan_depth_island_and_anchors(self):
        d = site_dir({"": '<a href="/a/">Раздел А</a><a href="/nf/" rel="nofollow">Закрытая</a>', "a": '<a href="/b/">Подробнее</a>',
                      "b": '<a href="/c/">Страница В</a>', "c": '<a href="/d/"><img src="x.png" alt="Страница Г"></a>', "d": "конец",
                      "orphan": '<a href="/">На главную</a>', "is1": '<a href="/is2/">Остров два</a>', "is2": '<a href="/is1/">Остров один</a>',
                      "nf": "сюда только nofollow"})
        data, report = self.crawl(d, ["", "a/", "b/", "c/", "d/", "orphan/", "is1/", "is2/", "nf/"])
        rows = {r["url"].split("/", 3)[3]: r for r in data["link_graph"]["pages"]}
        self.assertTrue(data["link_graph"]["complete"])
        self.assertEqual([rows[k]["depth"] for k in ("", "a/", "b/", "c/", "d/")], [0, 1, 2, 3, 4])
        self.assertEqual((rows["orphan/"]["depth"], rows["orphan/"]["inlinks"]), (None, 0))
        self.assertEqual((rows["is1/"]["depth"], rows["is1/"]["inlinks"]), (None, 1))
        self.assertEqual(rows["nf/"]["inlinks"], 0)
        self.assertEqual(rows["d/"]["anchors"], ["Страница Г"])
        self.assertTrue(rows["b/"]["generic_only"])
        self.assertNotIn("_edges", data["pages"][0])
        for needle in ("нет ни одной внутренней ссылки (2)", "нельзя дойти с главной (2)", "дальше трёх кликов от главной (1)",
                       "только словами «подробнее»", "## Перелинковка"):
            self.assertIn(needle, report)

    def test_incomplete_crawl_does_not_claim_orphans(self):
        d = site_dir({"": '<a href="/a/">Раздел А</a>', "a": "a", "b": "b", "c": "c"})
        data, report = self.crawl(d, ["", "a/", "b/", "c/"], "--max-pages", "3")
        self.assertFalse(data["link_graph"]["complete"])
        self.assertNotIn("нет ни одной внутренней ссылки", report)
        self.assertIn("Перелинковка проверена не полностью", report)

    def test_site_down_gives_no_scores(self):
        d = tempfile.mkdtemp()
        out, hist = os.path.join(d, "a.json"), os.path.join(d, "h.jsonl")
        for script in ("crawl_audit.py", "robots_check.py"):
            r = run(script, "http://127.0.0.1:9/", "--allow-local", "--out", out)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("не открылся", r.stderr)
            self.assertFalse(os.path.exists(out))
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"site": "https://down.example/", "pages": [{"url": "https://down.example/", "status": None}]}, f)
        r = run("score.py", "--audit", out, "--market", "cis", "--history", hist)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(hist))

    def test_js_catalog_without_links(self):
        d = site_dir({"": '<div id="shop"></div>', **{f"p{i}": f"Товар {i}" for i in range(11)}})
        _, report = self.crawl(d, [""] + [f"p{i}/" for i in range(11)])
        self.assertIn("нет ссылок на большинство страниц (11 из 12 обойдённых)", report)
        self.assertNotIn("нет ни одной внутренней ссылки", report)

    def test_language_switcher(self):
        head = ('<!doctype html><html lang="{l}"><head><title>Тест {l} языка</title><link rel="alternate" hreflang="en" href="BASE/">'
                '<link rel="alternate" hreflang="ru" href="BASE/ru/"></head><body><h1>{l}</h1>{b}</body></html>')
        select = '<select><option value="/">EN</option><option value="/ru/">RU</option></select>'
        d = site_dir({"": head.format(l="en", b=select), "ru": head.format(l="ru", b=select)})
        _, report = self.crawl(d, ["", "ru/"])
        self.assertIn("Языковые версии не связаны обычными ссылками: до 1 стр.", report)
        self.assertNotIn("нет ни одной внутренней ссылки", report)
        d = site_dir({"": head.format(l="en", b='<a href="/ru/">RU</a>'), "ru": head.format(l="ru", b='<a href="/">EN</a>')})
        _, report = self.crawl(d, ["", "ru/"])
        self.assertNotIn("Языковые версии не связаны", report)

    def test_video_without_schema(self):
        d = site_dir({"": '<iframe src="https://www.youtube.com/embed/x"></iframe><a href="/bg/">Фон</a><a href="/ok/">С разметкой</a>',
                      "bg": '<video autoplay muted loop src="a.mp4"></video>',
                      "ok": '<iframe src="https://rutube.ru/play/embed/1"></iframe><script type="application/ld+json">{"@type":"VideoObject"}</script>'})
        data, report = self.crawl(d, ["", "bg/", "ok/"])
        self.assertIn("Видео на странице без разметки VideoObject (1)", report)
        self.assertEqual([p["video"]["embeds"] for p in data["pages"]], [1, 0, 1])


class WithApis(unittest.TestCase):
    """In-process runs of growth.py and changes.py against the local API stand-in."""

    def setUp(self):
        self.srv, base = fake_apis.start()
        self.saved = [(m, k, getattr(m, k)) for m, ks in ((dashboard, ("GSC_BASE", "GA4_BASE", "MET_BASE", "WM_BASE", "TOKEN_URL", "ALLOW_LOCAL")),
                                                          (_search, ("UPDATES_URL", "ALLOW_LOCAL"))) for k in ks]
        fake_apis.patch(dashboard, base)
        _search.UPDATES_URL, _search.ALLOW_LOCAL = base + "/incidents.json", True
        self.env = os.environ.get("GSC_ACCESS_TOKEN")
        os.environ["GSC_ACCESS_TOKEN"] = "t"
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for m, k, v in self.saved:
            setattr(m, k, v)
        os.environ.pop("GSC_ACCESS_TOKEN", None)
        if self.env:
            os.environ["GSC_ACCESS_TOKEN"] = self.env

    def call(self, module, *args) -> str:
        buf, argv = io.StringIO(), sys.argv
        sys.argv = [module.__name__, *args]
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                module.main()
        finally:
            sys.argv = argv
        return buf.getvalue()

    def file(self, name: str, text: str) -> str:
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_updates_use_rollout_dates(self):
        ups = {u["name"]: u for u in _search.google_updates()}
        self.assertEqual(set(ups), {"Next core update", "Test core update"})
        self.assertEqual((ups["Next core update"]["status"], ups["Next core update"]["start"]), ("анонсирован", None))
        self.assertEqual(ups["Test core update"]["start"], dt.date.today() - dt.timedelta(days=20))

    def test_ctr_from_api(self):
        text = self.call(growth, "ctr", "--site", "sc-domain:site.test")
        self.assertIn("плохой сниппет · https://site.test/bad/", text)
        self.assertNotIn("| запрос 1", text)

    def test_ctr_brand_and_little_data(self):
        rows = "\n".join(f"запрос {i};40;500;8%;3,2" for i in range(6))
        f = self.file("q.csv", f"Популярные запросы;Клики;Показы;CTR;Позиция\n{rows}\nмой бренд;5;900;0,5%;3,1\n")
        self.assertIn("мой бренд", self.call(growth, "ctr", "--csv", f))
        self.assertNotIn("| мой бренд", self.call(growth, "ctr", "--csv", f, "--brand", "мой бренд"))
        f = self.file("few.csv", "query,clicks,impressions,position\nодин,0,120,4\nдва,1,80,5\n")
        text = self.call(growth, "ctr", "--csv", f)
        self.assertIn("Данных мало", text)
        self.assertIn("| один | 4.0 | 120 |", text)

    def test_decay_from_api(self):
        text = self.call(growth, "decay", "--site", "sc-domain:site.test")
        self.assertIn("https://site.test/lost/", text)
        self.assertIn("потеряла позиции", text)
        self.assertNotIn("| https://site.test/ok/", text)
        self.assertIn("Test core update", text)
        self.assertIn("Выводы делать рано", text)
        self.assertIn("Впереди: Next core update", text)

    def test_decay_reasons(self):
        r = {"clicks": 1, "impressions": 100, "prev_impressions": 100, "position": 4, "prev_position": 4}
        self.assertEqual(growth.reason(r), "ctr")
        self.assertEqual(growth.reason({**r, "position": 9}), "position")
        self.assertEqual(growth.reason({**r, "impressions": 30}), "demand")
        self.assertEqual(growth.reason({**r, "impressions": 0, "position": None}), "gone")

    def test_table_headers(self):
        f = self.file("cmp.csv", 'Top pages,Last 28 days Clicks,Previous 28 days Clicks,Last 28 days Impressions,Previous 28 days Impressions\n'
                                 'https://s.ru/a,"1,205",90,"9,000",800\n')
        self.assertEqual(_search.read_table(f)[0], {"page": "https://s.ru/a", "clicks": 1205.0, "prev_clicks": 90.0,
                                                    "impressions": 9000.0, "prev_impressions": 800.0})
        f = self.file("wm.csv", "query,shows,clicks,avg_show_position,avg_click_position\nбот,100,5,7.5,3\n")
        self.assertEqual(_search.read_table(f)[0], {"query": "бот", "impressions": 100.0, "clicks": 5.0, "position": 7.5})
        with self.assertRaises(ValueError):
            _search.read_table(self.file("bad.csv", "a,b\n1,2\n"))

    def test_changes_flow(self):
        log = os.path.join(self.tmp, "changes.jsonl")
        old = (dt.date.today() - dt.timedelta(days=45)).isoformat()
        self.call(changes, "add", "--log", log, "--url", "https://www.site.test/lost", "--what", "новый title", "--date", old)
        self.call(changes, "add", "--log", log, "--url", "https://site.test/ok/", "--what", "свежая")
        self.assertIn("пора замерить", self.call(changes, "list", "--log", log))
        text = self.call(changes, "measure", "--log", log, "--site", "sc-domain:site.test")
        self.assertIn("похоже, стало хуже", text)
        self.assertIn("клики 90 стало 10", text)
        self.assertIn("Test core update", text)
        self.assertIn("«свежая»: рано", text)
        self.assertIn("[похоже, стало хуже]", self.call(changes, "list", "--log", log))

    def test_changes_judge(self):
        self.assertEqual(changes.judge(40, 90, 500, 510)["verdict"], "up")
        self.assertEqual(changes.judge(40, 80, 500, 1000)["verdict"], "same")  # the whole site doubled too
        self.assertEqual(changes.judge(40, 42, 500, 1000)["verdict"], "down")
        self.assertEqual(changes.judge(3, 6, None, None)["verdict"], "few")


class Mentions(unittest.TestCase):
    def test_verdicts_and_statuses(self):
        text = " ".join(["Обзор сервисов для бизнеса."] * 20)
        d = site_dir({"gap": f'{text} Сервис Ромашка. <a href="https://romashka.example/" rel="nofollow">сайт</a> <a href="/contacts/">Контакты</a>',
                      "unlinked": f"{text} Лидер и Моябренд рядом.", "here": f'{text} <a href="https://www.mybrand.example/x">Моябренд</a>',
                      "none": f"{text} Подромашка и Моябрендовый.", "closed": text})
        with open(os.path.join(d, "robots.txt"), "w", encoding="utf-8") as f:
            f.write("User-agent: *\nDisallow: /closed/\n")
        srv, base = serve(d)
        try:
            log = os.path.join(d, "m.json")
            args = ["--brand", "Моябренд", "--domain", "mybrand.example", "--rival", "Ромашка|romashka.example", "--log", log,
                    "--delay", "0", "--allow-local"] + [x for n in ("gap", "unlinked", "here", "none", "closed") for x in ("--url", f"{base}/{n}/")]
            self.assertEqual(run("mentions_check.py", *args).returncode, 0)
            self.assertEqual(run("mentions_check.py", "--log", log, "--set", f"{base}/gap/", "written", "--note", "форма").returncode, 0)
            r = run("mentions_check.py", *args)  # a repeated run keeps the status
            self.assertIn("написали: форма", r.stdout)
            with open(log, encoding="utf-8") as f:
                rows = {k.split("/")[-2]: v for k, v in json.load(f).items()}
            self.assertEqual({k: v["verdict"] for k, v in rows.items()},
                             {"gap": "gap", "unlinked": "unlinked", "here": "here", "none": "none", "closed": "error"})
            self.assertEqual(rows["gap"]["rivals"], [{"name": "Ромашка", "link": "nofollow"}])
            self.assertTrue(rows["gap"]["contact"].endswith("/contacts/"))
            self.assertIn("robots.txt", rows["closed"]["error"])
        finally:
            srv.shutdown()
            srv.server_close()


class Units(unittest.TestCase):
    def test_brief_reminder(self):
        d = os.path.join(tempfile.mkdtemp(), "seo-audit")
        os.makedirs(d)
        out = os.path.join(d, "audit-data.json")
        self.assertIn("вопросы брифа", _net.brief_missing(out))
        self.assertIsNone(_net.brief_missing(os.path.join(tempfile.mkdtemp(), "a.json")))
        self.assertIsNone(_net.brief_missing(None))
        with open(os.path.join(d, "brief.md"), "w", encoding="utf-8") as f:
            f.write("# Бриф")
        self.assertIsNone(_net.brief_missing(out))

    def test_address_without_scheme(self):
        self.assertEqual(_net.with_scheme("example.com/a"), "https://example.com/a")
        self.assertEqual(_net.with_scheme("http://example.com"), "http://example.com")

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
