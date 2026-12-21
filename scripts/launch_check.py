#!/usr/bin/env python3
"""Site launch checklist: what is already in the code, what the developer registers, what the owner needs.

Looks at the home page, robots.txt, sitemap and same-origin scripts, then prints a checklist in
three blocks (code / developer / site owner) with items already done marked. Read-only.

Usage: python3 -I launch_check.py https://site.ru [--site client|self] [--market auto|intl|cis|mix]
       [--out launch.json] [--md launch.md] [--allow-local]
Details for every step: references/launch.md.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.parse
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402

METRIKA_RX = [re.compile(r"\bym\(\s*(\d{5,12})"), re.compile(r"mc\.yandex\.(?:ru|com|by|kz)/watch/(\d{5,12})"),
              re.compile(r"(?i)metri[ck]a\w*\W{1,6}(\d{6,12})\b")]
METRIKA_TAG = re.compile(r"mc\.yandex\.(?:ru|com|by|kz)/(?:metrika|watch)|\bym\(\s*\d")
GA_RX = re.compile(r"\b(G-[A-Z0-9]{8,12})\b")
GTAG_RX = re.compile(r"\b((?:GTM|GT)-[A-Z0-9]{5,12})\b")
CONSENT_RX = re.compile(r"(?i)cookie|куки|consent|согласи")
CIS_LANGS = {"ru", "be", "kk", "uk", "uz", "ky", "tg", "hy", "az", "ka", "tk"}
CIS_TLDS = {"ru", "xn--p1ai", "su", "by", "kz", "uz", "kg", "tj", "am", "az", "ua", "md"}


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang = None
        self.title = ""
        self._in_title = False
        self.meta: dict[str, str] = {}
        self.links: list[dict] = []
        self.scripts: list[str] = []
        self.inline: list[str] = []
        self.jsonld: list[str] = []
        self._script = None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang")
        elif tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key and key not in self.meta:
                self.meta[key] = a.get("content", "")
        elif tag == "link":
            self.links.append(a)
        elif tag == "script":
            if a.get("src"):
                self.scripts.append(a["src"])
            self._script = {"type": a.get("type", "").lower(), "text": ""}

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "script" and self._script is not None:
            (self.jsonld if "ld+json" in self._script["type"] else self.inline).append(self._script["text"])
            self._script = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._script is not None:
            self._script["text"] += data


def _json_ok(text: str) -> bool:
    try:
        json.loads(text)
        return True
    except ValueError:
        return False


def guess_market(url: str, page: Page) -> tuple[str, str]:
    host = urllib.parse.urlsplit(url).hostname or ""
    local = host == "localhost" or re.fullmatch(r"[\d.:\[\]]+", host) is not None
    tld = "" if local else host.rsplit(".", 1)[-1]
    langs = {(l.get("hreflang") or "").lower().split("-")[0] for l in page.links
             if "alternate" in l.get("rel", "").lower() and l.get("hreflang")} - {"x"}
    lang = (page.lang or "").lower().split("-")[0]
    if langs & CIS_LANGS and langs - CIS_LANGS:
        return "mix", "hreflang: " + ", ".join(sorted(langs))
    if lang in CIS_LANGS or tld in CIS_TLDS:
        return "cis", f"lang={lang or '?'}, " + (f"домен .{tld}" if tld else "локальный адрес")
    return "intl", f"lang={lang or '?'}, " + (f"домен .{tld}" if tld else "локальный адрес")


def check(url: str, allow_local: bool) -> dict:
    res = _net.fetch(url, allow_local=allow_local)
    if res.get("error") or res.get("status") != 200:
        return {"url": url, "error": res.get("error") or f"HTTP {res.get('status')}"}
    final = res.get("final_url") or url
    text = _net.decode(res)
    page = Page()
    try:
        page.feed(text)
        page.close()
    except Exception:
        pass
    origin = _net.origin(final)
    host = urllib.parse.urlsplit(final).hostname

    # same-origin scripts: counters often live in a separate file behind a consent banner
    code = [text] + page.inline
    seen = []
    for src in page.scripts[:12]:
        absu = urllib.parse.urljoin(final, src)
        if urllib.parse.urlsplit(absu).hostname != host:
            code.append(absu)  # third-party URL itself can reveal the tag (googletagmanager.com/gtag/js?id=G-…)
            continue
        r = _net.fetch(absu, allow_local=allow_local, max_bytes=600 * 1024, retries=0)
        if r.get("status") == 200:
            code.append(_net.decode(r))
            seen.append(absu)
    blob = "\n".join(code)

    metrika_ids = sorted({m.group(1) for rx in METRIKA_RX for m in rx.finditer(blob)}) if METRIKA_TAG.search(blob) else []
    ga_ids = sorted(set(GA_RX.findall(blob)))
    gtag_ids = sorted(set(GTAG_RX.findall(blob)))

    robots = _net.fetch(origin + "/robots.txt", allow_local=allow_local, max_bytes=600 * 1024, retries=0)
    robots_text = _net.decode(robots) if robots.get("status") == 200 else ""
    sitemaps = [l.split(":", 1)[1].strip() for l in robots_text.splitlines() if l.lower().startswith("sitemap:")]
    sm_url = sitemaps[0] if sitemaps else origin + "/sitemap.xml"
    sm = _net.fetch(sm_url, allow_local=allow_local, retries=0)
    sm_count = len(re.findall(r"<loc>", _net.decode(sm))) if sm.get("status") == 200 else 0

    hreflang = [l for l in page.links if "alternate" in l.get("rel", "").lower() and l.get("hreflang")]
    og_image = page.meta.get("og:image", "")
    return {
        "url": final,
        "title": html.unescape(" ".join(page.title.split())),
        "description": page.meta.get("description", ""),
        "canonical": next((l.get("href") for l in page.links if "canonical" in l.get("rel", "").lower()), None),
        "lang": page.lang,
        "viewport": "viewport" in page.meta,
        "hreflang": [l.get("hreflang") for l in hreflang],
        "og": bool(page.meta.get("og:title")) and og_image.startswith("http"),
        "og_image_relative": bool(og_image) and not og_image.startswith("http"),
        "jsonld": len(page.jsonld),
        "jsonld_broken": sum(1 for b in page.jsonld if not _json_ok(b)),
        "robots_status": robots.get("status"),
        "sitemap_in_robots": bool(sitemaps),
        "sitemap_url": sm_url,
        "sitemap_status": sm.get("status"),
        "sitemap_urls": sm_count,
        "verify": {"google": page.meta.get("google-site-verification"), "yandex": page.meta.get("yandex-verification"),
                   "bing": page.meta.get("msvalidate.01")},
        "metrika": metrika_ids,
        "ga4": ga_ids,
        "google_tag": gtag_ids,
        "consent_hint": bool(CONSENT_RX.search(blob)),
        "scripts_checked": seen,
        "_page": page,
    }


def box(ok) -> str:
    return "[x]" if ok is True else "[пропусти]" if ok == "skip" else "[ ]"


def ga_label(d: dict, missing: str) -> str:
    if d["ga4"]:
        return f"Google Analytics 4 ({', '.join(d['ga4'])})"
    if d["google_tag"]:
        return (f"Google Tag Manager или тег Google ({', '.join(d['google_tag'])}): "
                "GA4 настраивается внутри него, проверь там")
    return "Google Analytics 4: " + missing


def checklist(d: dict, market: str, why: str, site: str) -> str:
    want_ya = market in ("cis", "mix")
    want_ga = market in ("intl", "mix")
    want_bing = market in ("intl", "mix")
    multi = len(d["hreflang"]) > 0
    counters = bool(d["metrika"] or d["ga4"] or d["google_tag"])
    L = [f"## Подключение сайта {d['url']}", "",
         f"Рынок: **{market}** ({why}). Сайт: **{'свой' if site == 'self' else 'клиента'}**. "
         "Подробные шаги: `references/launch.md`.", "", "### 1. Делаю сам в коде", ""]
    items = [
        (bool(d["title"]) and bool(d["description"]), "title и description на главной"),
        (bool(d["canonical"]), "canonical"),
        (bool(d["lang"]) and d["viewport"], "lang и viewport"),
        (True if multi else "skip", "hreflang и x-default" + ("" if multi else ": один язык, не нужен")),
        (d["og"], "Open Graph для превью ссылок" + (": og:image относительный, нужен абсолютный" if d["og_image_relative"] else "")),
        (d["jsonld"] > 0 and not d["jsonld_broken"], "разметка JSON-LD" +
         (f": блоков не читается: {d['jsonld_broken']}" if d["jsonld_broken"] else "")),
        (d["robots_status"] == 200 and d["sitemap_in_robots"], "robots.txt со строкой Sitemap"),
        (d["sitemap_status"] == 200 and d["sitemap_urls"] > 0,
         f"sitemap.xml, адресов: {d['sitemap_urls']}" if d["sitemap_status"] == 200 else "sitemap.xml"),
        (bool(d["verify"]["google"]), "мета-тег подтверждения Google" + ("" if d["verify"]["google"] else ": вставлю, когда пришлёшь код")),
    ]
    if want_ya or d["verify"]["yandex"]:
        items.append((bool(d["verify"]["yandex"]), "мета-тег подтверждения Яндекса" + ("" if d["verify"]["yandex"] else ": вставлю, когда пришлёшь код")))
    if want_bing:
        items.append((True if d["verify"]["bing"] else "skip" if d["verify"]["google"] else False,
                      "подтверждение Bing" + ("" if d["verify"]["bing"] else ": можно не ставить, если импортируешь сайт из Search Console")))
    if want_ya or d["metrika"]:
        items.append((bool(d["metrika"]), "счётчик Метрики" + (f" ({', '.join(d['metrika'])})" if d["metrika"] else ": поставлю, когда пришлёшь номер")))
    if want_ga or d["ga4"] or d["google_tag"]:
        items.append((bool(d["ga4"] or d["google_tag"]), ga_label(d, "поставлю, когда пришлёшь ID")))
    if counters:
        items.append((d["consent_hint"], "cookie-баннер: счётчики грузятся после согласия" +
                      ("" if d["consent_hint"] else ": не нашёл, нужен (analytics.md)")))
    L += [f"- {box(ok)} {text}" for ok, text in items]

    L += ["", "### 2. Регистрируешь ты (разработчик)", "",
          "Свой сайт или уже регистрировал — пропусти сделанное. «Уже есть на сайте» значит: проверь, что сайт есть в **твоём** кабинете, тогда пропускай.", ""]
    steps = [("skip", "Google-аккаунт и Яндекс ID: пропусти, если есть. Один на все сайты.")]
    g = d["verify"]["google"]
    steps.append(("skip" if g else False, "Search Console: " + ("тег подтверждения уже есть на сайте" if g else
                  "https://search.google.com/search-console → «Добавить ресурс» → «Ресурс с префиксом в URL» → «Тег HTML» → пришли content")))
    if want_ya:
        y = d["verify"]["yandex"]
        steps.append(("skip" if y else False, "Яндекс Вебмастер: " + ("тег подтверждения уже есть на сайте" if y else
                      "https://webmaster.yandex.ru → «Добавить сайт» → «Мета-тег» → пришли content")))
    if want_bing:
        steps.append(("skip" if d["verify"]["bing"] else False, "Bing Webmaster: https://www.bing.com/webmasters → добавить сайт или импортировать из Search Console"))
    if want_ya:
        steps.append(("skip" if d["metrika"] else False, "Яндекс Метрика: " + (f"счётчик {', '.join(d['metrika'])} уже стоит" if d["metrika"] else
                      "https://metrika.yandex.ru → «Добавить счётчик» → пришли номер")))
    if want_ga:
        steps.append(("skip" if d["ga4"] or d["google_tag"] else False, ga_label(d,
                      "https://analytics.google.com → «Администратор» → «Создать» → «Ресурс» → веб-поток → пришли G-…")))
    steps.append((False, "Sitemap в Search Console: «Файлы Sitemap» → sitemap.xml → «Отправить» (пропусти, если уже отправлен)"))
    if want_ya:
        steps.append((False, "Вебмастер: «Настройки» → «Привязка к Яндекс Метрике», затем «Обход по счётчикам» (пропусти, если уже)"))
    if want_ga:
        steps.append((False, "GA4: «Администратор» → «Связь с Search Console» → «Связать» (пропусти, если уже)"))
    L += [f"{i}. {box(ok)} {text}" for i, (ok, text) in enumerate(steps, 1)]

    L += ["", "### 3. Владельцу сайта, чтобы смотреть статистику", ""]
    if site == "self":
        L.append("Сайт свой: пропусти. Статистика уже в твоих кабинетах.")
    else:
        L += ["Владельцу нужны только Google-аккаунт и Яндекс ID. Пусть пришлёт почту Google и логин Яндекса, "
              "регистрировать сайт ему не надо. Ты выдаёшь доступ на просмотр:", "",
              "| Сервис | Где | Роль |", "|---|---|---|",
              "| Search Console | «Настройки» → «Пользователи и разрешения» → «Добавить пользователя» | «Пользователь с правом ограниченного доступа» |"]
        if want_ya:
            L += ["| Яндекс Вебмастер | «Настройки» → «Права доступа» | «Просмотр» (владелец добавляет сайт у себя, права подтвердятся сами) |",
                  "| Яндекс Метрика | «Настройки» → «Доступ» → «Добавить пользователя» | «Только просмотр» |"]
        if want_ga:
            L.append("| Google Analytics 4 | «Администратор» → «Управление доступом к ресурсу» → «+» | Viewer (только просмотр) |")
        if want_bing:
            L.append("| Bing Webmaster | управление пользователями | только чтение (проверь в интерфейсе) |")
        L += ["", "Хочет полный контроль или сдаёшь проект — передай владение (`references/launch.md`, «Кому принадлежат кабинеты»)."]
    L += ["", "### 4. Проверка", "", "Когда вставлю коды и задеплою, запусти этот скрипт ещё раз: все пункты блока 1 должны стать [x]."]
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="Чек-лист подключения сайта к поисковикам и аналитике")
    ap.add_argument("url")
    ap.add_argument("--site", choices=["client", "self"], default="client", help="сайт клиента или свой")
    ap.add_argument("--market", choices=["auto", "intl", "cis", "mix"], default="auto")
    ap.add_argument("--allow-local", action="store_true")
    ap.add_argument("--out", help="JSON с найденным")
    ap.add_argument("--md", help="сохранить чек-лист в Markdown")
    a = ap.parse_args()
    url = a.url if re.match(r"https?://", a.url) else "https://" + a.url
    try:
        d = check(url, a.allow_local)
    except _net.BlockedHost as exc:
        sys.exit(f"адрес заблокирован: {exc} (для localhost добавь --allow-local)")
    if d.get("error"):
        sys.exit(f"не удалось открыть {url}: {d['error']}")
    page = d.pop("_page")
    market, why = (a.market, "указан") if a.market != "auto" else guess_market(d["url"], page)
    d["market"] = market
    md = checklist(d, market, why, a.site)
    if a.out:
        _net.dump(d, a.out)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(md)
    print(md)


if __name__ == "__main__":
    main()
