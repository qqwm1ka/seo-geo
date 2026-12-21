#!/usr/bin/env python3
"""Score audit-data.json (+ optional psi.json) -> three 0-100 readiness scores, P0-P3 findings, Markdown report.

Usage: python3 -I score.py --audit audit-data.json [--psi psi.json] [--market auto|intl|cis|mix] [--type auto|commercial|info]
                          [--out report.md] [--json scores.json]
Weights and priorities: references/scoring.md
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402


def is_local(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".test")):
        return True
    try:
        import ipaddress
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return False


def ratio(items, pred):
    items = list(items)
    if not items:
        return None
    return sum(1 for i in items if pred(i)) / len(items)


class Scorer:
    def __init__(self, audit: dict, psi: dict | None, site_type: str, market: str = "mix"):
        self.market = market
        self.a = audit
        self.psi = psi or {}
        self.pages = audit.get("pages", [])
        self.ok = [p for p in self.pages if p.get("status") == 200 and "html" in (p.get("content_type") or "").lower()]
        self.idx = [p for p in self.ok if not p.get("noindex")]
        self.home = self._home()
        self.findings: list[dict] = []
        self.robots = audit.get("robots", {})
        self.matrix = self.robots.get("matrix", {})
        self.inner = [p for p in self.ok if p is not self.home]
        commercial = any(p.get("commerce", {}).get("prices", 0) >= 2
                         or (p.get("commerce", {}).get("cart") and p.get("commerce", {}).get("prices", 0) >= 1) for p in self.ok)
        self.site_type = site_type if site_type != "auto" else ("commercial" if commercial else "info")

    def _home(self):
        site = _net.normalize(self.a.get("site", ""))
        for p in self.pages:
            if p.get("url") == site:
                return p
        return self.pages[0] if self.pages else None

    def find(self, prio, area, engines, title, fix, urls=None, detail=None):
        key = (prio, title)
        if any((f["priority"], f["title"]) == key for f in self.findings):
            return
        self.findings.append({"priority": prio, "area": area, "engines": engines, "title": title, "detail": detail,
                              "urls": (urls or [])[:5], "fix": fix})

    # ---------- shared checks ----------
    def robots_ok(self):
        m = self.robots.get("mode")
        return {"parsed": 1.0, "allow-all": 0.7}.get(m, 0.0)

    def bot_ok(self, bot):
        row = self.matrix.get(bot)
        return None if row is None else (1.0 if row.get("allowed") else 0.0)

    def sitemap(self):
        sm = self.a.get("sitemap", {})
        if sm.get("url_count", 0) > 0:
            return 1.0
        self.find("P1", "техничка", ["google", "yandex", "geo"], "Нет рабочего sitemap.xml",
                  "Сгенерировать sitemap.xml только с каноническими URL (код 200) и lastmod, указать в robots.txt и в GSC/Вебмастере.",
                  detail=json.dumps(sm.get("files", []), ensure_ascii=False)[:300])
        return 0.0

    def status_200(self):
        bad = [p for p in self.pages if not p.get("status") or p["status"] >= 400]
        if bad:
            prio = "P0" if self.home in bad else "P1"
            self.find(prio, "техничка", ["google", "yandex", "geo"], f"Страницы с ошибками ({len(bad)})",
                      "Починить или вернуть 301 на актуальные адреса; убрать ссылки на них.",
                      [f"{p['url']} → {p.get('status') or p.get('error')}" for p in bad])
        return ratio(self.pages, lambda p: p.get("status") == 200)

    def indexable(self, bot):
        pool = [p for p in self.ok if p.get("in_sitemap")] or self.ok
        if self.home and self.home.get("noindex"):
            self.find("P0", "техничка", ["google", "yandex", "geo"], "Главная закрыта noindex",
                      "Убрать noindex (meta robots / X-Robots-Tag) с главной.", [self.home["url"]])
        sb = [x for x in self.a.get("sitemap_blocked", []) if x["bot"] == bot]
        if sb:
            self.find("P1", "техничка", ["google" if bot == "Googlebot" else "yandex"],
                      f"В sitemap есть URL, закрытые для {bot} в robots.txt",
                      "Убрать такие URL из sitemap или открыть их. Для удаления из индекса — noindex без Disallow.",
                      [f"{x['url']} ({x['rule']})" for x in sb])
        conflict = [p for p in pool if p.get("in_sitemap") and p.get("noindex")]
        if conflict:
            self.find("P1", "техничка", ["google", "yandex"], "В sitemap есть страницы с noindex",
                      "Либо убрать noindex, либо убрать URL из sitemap.", [p["url"] for p in conflict])
        blocked = [p for p in pool if bot in p.get("blocked_for", [])]
        if blocked:
            self.find("P1", "техничка", ["google" if bot == "Googlebot" else "yandex"],
                      f"Страницы из обхода закрыты для {bot} в robots.txt",
                      "Проверить правила Disallow. Для удаления из индекса нужен noindex, а не Disallow.",
                      [p["url"] for p in blocked])
        return ratio(pool, lambda p: not p.get("noindex") and bot not in p.get("blocked_for", []))

    def canonical(self):
        host = urllib.parse.urlsplit(self.a.get("site", "")).netloc.lower()
        missing = [p for p in self.idx if not p.get("canonical")]
        foreign = [p for p in self.idx if p.get("canonical") and urllib.parse.urlsplit(p["canonical"]).netloc.lower() not in (host, "")]
        if foreign:
            self.find("P1", "техничка", ["google", "yandex"], "canonical указывает на другой домен",
                      "canonical должен вести на свою каноническую версию страницы.", [f"{p['url']} → {p['canonical']}" for p in foreign])
        if missing:
            self.find("P2", "техничка", ["google", "yandex"], f"Нет rel=canonical ({len(missing)} стр.)",
                      'Добавить <link rel="canonical" href="абсолютный URL страницы"> на каждую индексируемую страницу.',
                      [p["url"] for p in missing])
        return ratio(self.idx, lambda p: p.get("canonical") and p not in foreign)

    def https(self):
        site = self.a.get("site", "")
        if not site.startswith("https://") and is_local(site):
            self.find("P3", "техничка", ["google", "yandex", "geo"], "Локальный адрес без HTTPS",
                      "Проверить HTTPS и 301 с http на https после выкладки на боевой домен.")
            return None
        if not site.startswith("https://"):
            self.find("P1", "техничка", ["google", "yandex", "geo"], "Сайт работает без HTTPS", "Включить TLS и 301 с http на https.")
            return 0.0
        variants = self.a.get("host_variants", {})
        http_v = [v for k, v in variants.items() if k.startswith("http://")]
        www_v = [(k, v) for k, v in variants.items() if k.startswith("https://")]
        score = 1.0
        if http_v and not http_v[0].get("consolidated"):
            score -= 0.5
            self.find("P1", "техничка", ["google", "yandex"], "http-версия не редиректит на https",
                      "Настроить 301 с http:// на https:// для всех URL.")
        for k, v in www_v:
            if v.get("status") and not v.get("consolidated") and not v.get("error"):
                score -= 0.3
                self.find("P2", "техничка", ["google", "yandex"], f"Зеркало {k} не склеено с основным",
                          "301 со второстепенного зеркала (www/без www) на основное; главное зеркало указать в Вебмастере.",
                          detail=json.dumps(v, ensure_ascii=False))
        return max(score, 0.0)

    def redirects(self):
        chains = [p for p in self.pages if len(p.get("redirects", [])) > 1]
        if chains:
            self.find("P2", "техничка", ["google", "yandex"], "Цепочки редиректов",
                      "Ссылаться сразу на конечный URL, редирект делать в один шаг.", [p["url"] for p in chains])
        return ratio(self.pages, lambda p: len(p.get("redirects", [])) <= 1)

    def lang_viewport(self):
        bad = [p for p in self.ok if not p.get("lang") or not p.get("viewport")]
        if bad:
            what = [n for n, k in (("lang у html", "lang"), ("meta viewport", "viewport")) if any(not p.get(k) for p in bad)]
            self.find("P2", "техничка", ["google", "yandex"], f"Нет {' и '.join(what)} ({len(bad)} стр.)",
                      'Добавить <html lang="ru"> (или нужный язык) и <meta name="viewport" content="width=device-width, initial-scale=1">.',
                      [p["url"] for p in bad])
        return ratio(self.ok, lambda p: p.get("lang") and p.get("viewport"))

    def mixed(self):
        bad = [p for p in self.ok if p.get("mixed_content")]
        if bad:
            self.find("P2", "техничка", ["google", "yandex"], "Mixed content (http-ресурсы на https-странице)",
                      "Перевести ресурсы на https.", [f"{p['url']}: {p['mixed_content'][0]}" for p in bad])
        return ratio(self.ok, lambda p: not p.get("mixed_content"))

    def hreflang(self):
        if not any(p.get("hreflang") for p in self.ok):
            return None
        issues = self.a.get("hreflang_issues", [])
        if issues:
            prio = "P3" if all(i["issue"] == "нет x-default" for i in issues) else "P2"
            self.find(prio, "техничка", ["google", "yandex"], "Ошибки hreflang",
                      "Взаимные ссылки между всеми языковыми версиями и x-default.", [f"{i['url']}: {i['issue']}" for i in issues])
        return 1.0 if not issues else 0.5

    def lang_negotiation(self):
        ln = self.a.get("lang_negotiation")
        if not ln:
            return None
        neg = ln["by_accept_language"]
        if ln.get("redirect_differs"):
            prio = "P1" if self.market == "mix" else "P2"
            self.find(prio, "техничка", ["google", "yandex", "geo"], "Автоматический редирект по языку браузера",
                      "Googlebot ходит без русского Accept-Language и увидит только одну версию. Убрать редирект, "
                      "оставить баннер выбора языка и hreflang (markets.md, «Микс»).",
                      [f"Accept-Language {k}: {v['final']}" for k, v in neg.items()])
            return 0.0
        if ln.get("content_differs"):
            self.find("P2", "техничка", ["google", "yandex", "geo"], "Язык страницы меняется по Accept-Language на одном URL",
                      "Каждой языковой версии свой URL и hreflang. Подмена контента на одном адресе — одна версия выпадет из индекса.",
                      [f"Accept-Language {k}: lang={v['lang']}" for k, v in neg.items()])
            return 0.3
        return 1.0

    def title_ok(self):
        tw = lambda p: p.get("title_width", p.get("title_len", 0))
        missing = [p for p in self.idx if not p.get("title")]
        bad = [p for p in self.idx if p.get("title") and not 10 <= tw(p) <= 70]
        if missing:
            self.find("P1", "on-page", ["google", "yandex"], f"Нет title ({len(missing)} стр.)",
                      "Уникальный title 50–65 символов: главный запрос ближе к началу, бренд в конце.", [p["url"] for p in missing])
        if bad:
            self.find("P3", "on-page", ["google", "yandex"], f"Длина title вне 10–70 символов ({len(bad)} стр.)",
                      "Сократить или дополнить title до 50–65 символов. Китайский и японский знак считается за два.",
                      [f"{p['url']} ({tw(p)})" for p in bad])
        return ratio(self.idx, lambda p: p.get("title") and 10 <= tw(p) <= 70)

    def title_unique(self):
        d = self.a.get("duplicates", {}).get("titles", {})
        n = sum(len(v) for v in d.values())
        if d:
            self.find("P1" if n > max(3, len(self.idx) // 4) else "P2", "on-page", ["google", "yandex"],
                      f"Дубли title ({n} стр.)", "Сделать title уникальным для каждой страницы.",
                      [f"«{k[:60]}»: {len(v)} стр." for k, v in d.items()])
        return None if not self.idx else 1 - n / len(self.idx)

    def desc_ok(self):
        dw = lambda p: p.get("description_width", p.get("description_len", 0))
        bad = [p for p in self.idx if not 50 <= dw(p) <= 170]
        if bad:
            self.find("P2", "on-page", ["google", "yandex"], f"description отсутствует или вне 50–170 символов ({len(bad)} стр.)",
                      "Написать description 120–160 символов: польза, конкретика, призыв. Китайский и японский знак считается за два.",
                      [f"{p['url']} ({dw(p)})" for p in bad])
        return ratio(self.idx, lambda p: 50 <= dw(p) <= 170)

    def h1_one(self):
        bad = [p for p in self.idx if len(p.get("h1", [])) != 1]
        if bad:
            self.find("P2", "on-page", ["google", "yandex"], f"Не ровно один H1 ({len(bad)} стр.)",
                      "Один H1 на страницу, близкий к title.", [f"{p['url']} (H1: {len(p.get('h1', []))})" for p in bad])
        return ratio(self.idx, lambda p: len(p.get("h1", [])) == 1)

    def alt(self):
        total = sum(p.get("images", {}).get("total", 0) for p in self.ok)
        miss = sum(p.get("images", {}).get("missing_alt", 0) for p in self.ok)
        if not total:
            return None
        if miss:
            ex = [f"{p['url']}: {p['images']['missing_alt']} шт." for p in self.ok if p.get("images", {}).get("missing_alt")]
            self.find("P2", "on-page", ["google", "yandex", "geo"], f"Картинки без alt ({miss} из {total})",
                      'Описательный alt у контентных картинок, alt="" у декоративных.', ex)
        return 1 - miss / total

    def images_extra(self):
        """Findings only: weight, format, dimensions, lazy first image. Not part of the scores."""
        heavy = [w for w in self.a.get("image_weights", []) if w.get("bytes", 0) > 300 * 1024]
        if heavy:
            self.find("P2", "скорость", ["google", "yandex"], f"Тяжёлые картинки больше 300 КБ ({len(heavy)})",
                      "Сжать и отдавать в WebP или AVIF нужного размера (srcset); 100–200 КБ для большой картинки обычно хватает.",
                      [f"{w['url']}: {w['bytes'] // 1024} КБ" for w in sorted(heavy, key=lambda w: -w["bytes"])])
        total = sum(p.get("images", {}).get("total", 0) for p in self.ok)
        legacy = sum(p.get("images", {}).get("legacy_format", 0) for p in self.ok)
        if total >= 3 and legacy / total > 0.5:
            self.find("P3", "скорость", ["google", "yandex"], f"Картинки в JPEG и PNG без WebP или AVIF ({legacy} из {total})",
                      "Добавить WebP или AVIF через <picture> или srcset: файлы обычно легче на 25–50%.")
        no_dims = [p for p in self.ok if p.get("images", {}).get("no_dimensions", 0) >= 3]
        if no_dims:
            self.find("P3", "скорость", ["google"], "Картинки без width и height",
                      "Указать width и height (или aspect-ratio), чтобы вёрстка не прыгала при загрузке (CLS).",
                      [f"{p['url']}: {p['images']['no_dimensions']} шт." for p in no_dims])
        lazy = [p["url"] for p in self.ok if p.get("images", {}).get("first_lazy")]
        if lazy:
            self.find("P3", "скорость", ["google"], "Первая картинка страницы с loading=\"lazy\"",
                      "Если это главная картинка первого экрана, убрать lazy и добавить fetchpriority=\"high\": так быстрее LCP.", lazy)

    def linking(self):
        """Findings only: internal links as a graph. Not part of the scores."""
        g = self.a.get("link_graph") or {}
        rows = g.get("pages", [])
        if len(rows) < 2:
            return
        lv = g.get("lang_versions", {})
        lang_gap = lv.get("pages_with_alternates", 0) >= 2 and lv.get("pages_linking_them", 0) == 0
        home_lang = next((r["lang"] for r in rows if r["url"] == g.get("start")), "")
        lost = [r for r in rows if r["depth"] is None]
        if lang_gap:
            other = [r for r in lost if r["lang"] and r["lang"] != home_lang]
            tail = f": до {len(other)} стр. не дойти по ссылкам" if other and g.get("complete") else ""
            self.find("P2", "перелинковка", ["google", "yandex", "geo"], f"Языковые версии не связаны обычными ссылками{tail}",
                      "Сделать переключатель языка ссылками <a href> на ту же страницу в другом языке. Список <select>, кнопка или onclick "
                      "роботу не ссылка: страницы находятся через sitemap и hreflang, но веса от других версий не получают.",
                      [r["url"] for r in other] or lv.get("examples"))
            lost = [r for r in lost if r not in other]
        zero = [r for r in rows if r["inlinks"] == 0 and r["url"] != g.get("start")]
        if len(rows) >= 10 and len(zero) >= len(rows) / 2:
            self.find("P2", "перелинковка", ["google", "yandex", "geo"], f"В исходном HTML нет ссылок на большинство страниц ({len(zero)} из {len(rows)} обойдённых)",
                      "Похоже, каталог или меню рисует JavaScript. Отдавать ссылки <a href> сразу в HTML: иначе товары и статьи находятся только через "
                      "sitemap, а роботы нейросетей их не увидят." + ("" if g.get("complete") else " Обход неполный: подтвердить с большим --max-pages."),
                      [r["url"] for r in zero])
            lost = [r for r in lost if r["inlinks"] > 0]
        if not g.get("complete"):
            self.find("P3", "перелинковка", ["google", "yandex"], "Перелинковка проверена не полностью",
                      "Обход упёрся в лимит страниц. Запустить crawl_audit с большим --max-pages, тогда будут видны страницы без ссылок.")
            return
        orphans = [r for r in lost if r["inlinks"] == 0]
        if orphans:
            self.find("P2", "перелинковка", ["google", "yandex", "geo"], f"На страницы нет ни одной внутренней ссылки ({len(orphans)})",
                      "Сослаться из меню, раздела или близких по теме статей. Если страница не нужна — убрать её из sitemap.",
                      [r["url"] for r in orphans])
        island = [r for r in lost if r["inlinks"] > 0]
        if island:
            self.find("P2", "перелинковка", ["google", "yandex", "geo"], f"До страниц нельзя дойти с главной ({len(island)})",
                      "Страницы ссылаются только друг на друга. Поставить ссылку на раздел с главной или из меню.", [r["url"] for r in island])
        deep = [r for r in rows if (r["depth"] or 0) > 3]
        if deep:
            self.find("P3", "перелинковка", ["google", "yandex"], f"Страницы дальше трёх кликов от главной ({len(deep)})",
                      "Важные поднять ближе: ссылка с главной, из раздела или блока «похожие».",
                      [f"{r['url']} (кликов: {r['depth']})" for r in sorted(deep, key=lambda r: -r["depth"])])
        generic = [r for r in rows if r["generic_only"]]
        if generic:
            self.find("P3", "перелинковка", ["google", "yandex"], f"На страницу ссылаются только словами «подробнее» и подобными ({len(generic)})",
                      "Писать в тексте ссылки, что на странице: «Цены на лендинги», а не «Подробнее».",
                      [f"{r['url']} («{'», «'.join(r['anchors'][:2])}»)" for r in generic])

    def video(self):
        """Finding only: a page with a real video but without VideoObject."""
        bad = [p for p in self.idx if p.get("video", {}).get("embeds") and not p["video"].get("schema")]
        if bad:
            self.find("P3", "schema", ["google"], f"Видео на странице без разметки VideoObject ({len(bad)})",
                      "Добавить JSON-LD из assets/schema/videoobject.json (название, превью, дата). Подробнее: references/video.md.",
                      [p["url"] for p in bad])

    def og(self):
        bad = [p for p in self.idx if not (p.get("og", {}).get("title") and p.get("og", {}).get("image"))]
        if bad:
            self.find("P2", "on-page", ["google", "yandex", "geo"], f"Нет og:title / og:image ({len(bad)} стр.)",
                      "OG-теги нужны для превью в соцсетях и мессенджерах (Telegram, VK).", [p["url"] for p in bad])
        rel = [p for p in self.idx if (p.get("og", {}).get("image") or "").startswith("/")]
        if rel:
            self.find("P2", "on-page", ["google", "yandex", "geo"], "og:image задан относительным путём",
                      "og:image должен быть абсолютным URL (https://домен/путь), иначе превью в Telegram, VK и соцсетях может не появиться.",
                      [f"{p['url']}: {p['og']['image']}" for p in rel])
        return ratio(self.idx, lambda p: p.get("og", {}).get("title") and p.get("og", {}).get("image"))

    def not_thin(self):
        thin = [p for p in self.idx if p.get("word_count", 0) < 250 and not p.get("js_shell")]
        if thin:
            self.find("P2", "контент", ["google", "yandex", "geo"], f"Мало текста (<250 слов) на {len(thin)} стр.",
                      "Проверить, закрывает ли страница задачу пользователя; дополнить фактами, примерами, ответами на вопросы. "
                      "Для служебных страниц это норма.", [f"{p['url']} ({p.get('word_count')} сл.)" for p in thin])
        return ratio(self.idx, lambda p: p.get("word_count", 0) >= 250)

    def templates(self):
        bad = [p for p in self.ok if p.get("template_words", 0) >= 150 and p["template_words"] > 0.3 * max(p.get("word_count", 0), 1)]
        if bad:
            self.find("P2", "контент", ["google", "yandex", "geo"], "Важный текст спрятан в <template> и показывается только скриптом",
                      "Поисковики и AI-краулеры не видят содержимое <template>. Вынести этот текст в HTML страницы "
                      "(или сделать отдельные страницы, например под каждый кейс).",
                      [f"{p['url']}: {p['template_words']} слов в template против {p.get('word_count')} видимых" for p in bad])

    def html_content(self):
        shells = [p for p in self.ok if p.get("js_shell")]
        if shells:
            prio = "P0" if self.home in shells else "P1"
            self.find(prio, "контент", ["google", "yandex", "geo"], "Контент рендерится только JavaScript",
                      "Отдавать текст и ссылки в исходном HTML (SSR/SSG/пререндер). AI-краулеры JS почти не выполняют.",
                      [p["url"] for p in shells])
        return ratio(self.ok, lambda p: not p.get("js_shell"))

    def stuffing(self):
        bad = [p for p in self.idx if p.get("stuffing", {}).get("share", 0) > 0.04]
        if bad:
            self.find("P2", "контент", ["yandex", "geo"], "Возможный переспам одного слова",
                      "Разбавить повторы синонимами и местоимениями, писать для человека.",
                      [f"{p['url']}: «{p['stuffing']['top_word']}» {p['stuffing']['share']:.1%}" for p in bad])
        return ratio(self.idx, lambda p: p.get("stuffing", {}).get("share", 0) <= 0.04)

    def schema_home(self):
        if not self.home:
            return None
        types = [t for e in self.home.get("jsonld", []) if e.get("valid") for t in e.get("types", [])]
        if not types:
            self.find("P2", "schema", ["google", "yandex", "geo"], "На главной нет JSON-LD",
                      "Добавить Organization или Person (+ WebSite), с sameAs на официальные профили. Шаблоны: assets/schema/.",
                      [self.home["url"]])
            return 0.0
        return 1.0

    def schema_valid(self):
        all_e = [(p, e) for p in self.ok for e in p.get("jsonld", [])]
        if not all_e:
            return None
        bad = [(p, e) for p, e in all_e if not e.get("valid")]
        if bad:
            self.find("P1", "schema", ["google", "yandex"], "JSON-LD с ошибкой синтаксиса",
                      "Исправить JSON (запятые, кавычки), проверить в Rich Results Test.", [f"{p['url']}: {e['error']}" for p, e in bad])
        return 1 - len(bad) / len(all_e)

    def breadcrumbs(self):
        inner = [p for p in self.inner if not p.get("noindex")]
        if len(inner) < 2:
            return None
        return ratio(inner, lambda p: any("BreadcrumbList" in e.get("types", []) for e in p.get("jsonld", [])))

    # ---------- psi ----------
    def _psi_items(self):
        out = []
        for url, d in (self.psi.get("results") or {}).items():
            m = d.get("mobile") or {}
            if m and not m.get("error"):
                out.append((url, m))
        return out

    def psi_lab(self):
        items = self._psi_items()
        if not items:
            return None
        scores = [m["lab"]["performance"] for _, m in items if m.get("lab", {}).get("performance") is not None]
        if not scores:
            return None
        worst = min(scores)
        if worst < 0.5:
            self.find("P1", "скорость", ["google", "yandex"], f"Низкий Performance на мобильных ({int(worst * 100)}/100)",
                      "Разобрать LCP-элемент, тяжёлый JS, шрифты и сторонние скрипты (google.md → CWV).",
                      [f"{u}: {int(m['lab']['performance'] * 100)}" for u, m in items])
        elif worst < 0.9:
            self.find("P2", "скорость", ["google", "yandex"], f"Performance на мобильных {int(worst * 100)}/100",
                      "Довести до 90+: картинки, шрифты, отложенный JS.", [f"{u}: {int(m['lab']['performance'] * 100)}" for u, m in items])
        return sum(scores) / len(scores)

    def psi_field(self):
        items = self._psi_items()
        cats = []
        for u, m in items:
            f = m.get("field") or {}
            for k in ("lcp", "inp", "cls"):
                c = (f.get(k) or {}).get("category")
                if c:
                    cats.append((u, k, c))
        if not cats:
            return None
        bad = [c for c in cats if c[2] == "SLOW"]
        if bad:
            self.find("P1", "скорость", ["google", "yandex"], "Полевые Core Web Vitals в красной зоне",
                      "Чинить метрики из списка: LCP ≤2.5 с, INP ≤200 мс, CLS ≤0.1.", [f"{u}: {k.upper()}" for u, k, _ in bad])
        return ratio(cats, lambda c: c[2] == "FAST")

    # ---------- yandex ----------
    def clean_param(self):
        params = self.a.get("param_urls", [])
        if not params:
            return None
        if self.robots.get("clean_params"):
            return 1.0
        self.find("P2", "техничка", ["yandex"], "URL с GET-параметрами без Clean-param",
                  "Добавить Clean-param для меток и служебных параметров или настроить «Параметры GET» в Вебмастере.", params)
        return 0.0

    def any_page(self, pred):
        return 1.0 if any(pred(p) for p in self.ok) else 0.0

    def trust(self):
        phone = self.any_page(lambda p: p.get("contacts", {}).get("phone"))
        addr = self.any_page(lambda p: p.get("contacts", {}).get("address"))
        legal = self.any_page(lambda p: p.get("contacts", {}).get("legal_links"))
        email = self.any_page(lambda p: p.get("contacts", {}).get("email") or p.get("contacts", {}).get("messenger"))
        entity = self.any_page(lambda p: p.get("author") or any(
            t in ("Organization", "Person", "LocalBusiness") for e in p.get("jsonld", []) for t in e.get("types", [])))
        if not legal:
            self.find("P2", "доверие", ["yandex", "google"], "Не найдена ссылка на политику обработки ПДн / cookies",
                      "Политика конфиденциальности и cookies в подвале: 152-ФЗ для РФ, GDPR/CCPA для зарубежья (markets.md).")
        if not phone and not email:
            self.find("P2", "доверие", ["yandex", "geo"], "Нет контактов (телефон, e-mail или мессенджер)",
                      "Контакты текстом в подвале и на странице «Контакты».")
        elif not phone and not self.any_page(lambda p: p.get("contacts", {}).get("email")):
            self.find("P3", "доверие", ["yandex", "geo"], "Контакт только через мессенджер",
                      "Добавить e-mail текстом: его понимают и поисковики, и AI-ответы, и люди без Telegram.")
        return {"phone": phone, "address": addr, "legal": legal, "email": email, "entity": entity}

    def commerce(self):
        if self.site_type != "commercial":
            return None, None
        prices = ratio(self.idx, lambda p: p.get("commerce", {}).get("prices", 0) > 0)
        action = self.any_page(lambda p: p.get("commerce", {}).get("cart") or p.get("commerce", {}).get("forms"))
        if not action:
            self.find("P3", "коммерция", ["yandex"], "Не найдены корзина или форма заявки",
                      "Для коммерческого сайта: форма заявки или корзина на коммерческих страницах, а не только телефон.")
        if prices is not None and prices < 0.3:
            self.find("P2", "коммерция", ["yandex"], "Мало страниц с ценами",
                      "Цены или «от …» на коммерческих страницах — сильный коммерческий фактор Яндекса.")
        return prices, action

    # ---------- geo ----------
    def ai_access(self):
        bots = ["Googlebot", "Bingbot", "OAI-SearchBot", "ChatGPT-User", "PerplexityBot", "Claude-SearchBot"]
        if self.market != "intl":
            bots.append("YandexAdditional")
        vals = [self.bot_ok(b) for b in bots]
        vals = [v for v in vals if v is not None]
        return sum(vals) / len(vals) if vals else None

    def citability(self):
        pool = [p for p in self.idx if p.get("word_count", 0) >= 150]
        if not pool:
            return None, None, None, None
        af = ratio(pool, lambda p: p.get("geo", {}).get("answer_first"))
        st = ratio(pool, lambda p: p["geo"].get("question_headings") or p["geo"].get("lists") or p["geo"].get("tables"))
        long_ = [p for p in pool if p.get("word_count", 0) >= 300]
        ev = ratio(long_, lambda p: p["geo"].get("numbers", 0) >= 3 and p["geo"].get("outbound_citations", 0) >= 1)
        dates = ratio(pool, lambda p: p.get("dates", {}).get("visible") or p.get("dates", {}).get("jsonld_published")
                      or p.get("dates", {}).get("jsonld_modified"))
        if af is not None and af < 0.7:
            self.find("P2", "geo", ["geo", "google", "yandex"], "Нет короткого ответа в начале страниц",
                      "Первый абзац под заголовком — ответ на главный вопрос в 1–3 предложениях (geo.md).",
                      [p["url"] for p in pool if not p["geo"].get("answer_first")])
        if st is not None and st < 0.7:
            self.find("P2", "geo", ["geo"], "Мало структуры: нет заголовков-вопросов, списков или таблиц",
                      "Добавить H2 в форме вопросов, списки и таблицы сравнения.",
                      [p["url"] for p in pool if not (p["geo"].get("question_headings") or p["geo"].get("lists") or p["geo"].get("tables"))])
        if ev is not None and ev < 0.5:
            self.find("P2", "geo", ["geo"], "Мало фактов и ссылок на источники в длинных текстах",
                      "Цифры с источником и датой, цитаты экспертов, ссылки на первоисточники (Princeton GEO: +28–43%).",
                      [p["url"] for p in long_ if not (p["geo"].get("numbers", 0) >= 3 and p["geo"].get("outbound_citations", 0) >= 1)])
        if dates is not None and dates < 0.5:
            self.find("P2", "geo", ["geo", "google"], "Нет видимых дат публикации/обновления",
                      "«Опубликовано / Обновлено» текстом + datePublished/dateModified в JSON-LD.")
        return af, st, ev, dates

    def entity(self):
        best = 0.0
        for p in self.ok:
            for e in p.get("jsonld", []):
                if any(t in ("Organization", "Person", "LocalBusiness", "ProfilePage") for t in e.get("types", [])):
                    best = max(best, 1.0 if e.get("sameAs", 0) > 0 else 0.5)
        if best == 0:
            self.find("P2", "geo", ["geo", "google", "yandex"], "Сущность не описана: нет Organization/Person в JSON-LD",
                      "Добавить Organization или Person с sameAs на официальные профили (assets/schema/).")
        elif best < 1:
            self.find("P3", "geo", ["geo"], "В Organization/Person нет sameAs",
                      "Перечислить в sameAs официальные профили: соцсети, GitHub, Википедия/Wikidata, Карты.")
        return best

    def injection(self):
        hits = [(p, i) for p in self.ok for i in p.get("injection", [])]
        if hits:
            self.find("P1", "geo", ["geo", "google", "yandex"], "На страницах текст-инструкция для нейросетей",
                      "Убрать: это манипуляция, поисковики и AI-движки расценивают её как спам, а для аудита — как риск.",
                      [f"{p['url']} [{i['where']}]: {i['snippet'][:120]}" for p, i in hits])
        return bool(hits)

    # ---------- assemble ----------
    @staticmethod
    def combine(blocks):
        """blocks: {name: (weight, [(subweight, value), ...])} -> score, coverage, per-block"""
        total_w, got, measured = 0.0, 0.0, 0.0
        per = {}
        for name, (w, items) in blocks.items():
            sw = sum(s for s, v in items)
            mw = sum(s for s, v in items if v is not None)
            if mw == 0:
                per[name] = None
                continue
            val = sum(s * v for s, v in items if v is not None) / mw
            per[name] = round(val * 100)
            total_w += w
            got += w * val
            measured += w * (mw / sw)
        all_w = sum(w for w, _ in blocks.values())
        score = round(100 * got / total_w) if total_w else None
        return score, round(100 * measured / all_w) if all_w else 0, per

    def run(self):
        r = self
        robots_ok = r.robots_ok()
        sitemap = r.sitemap()
        st200 = r.status_200()
        canon = r.canonical()
        https = r.https()
        redir = r.redirects()
        lv = r.lang_viewport()
        mixed = r.mixed()
        hl = r.hreflang()
        t_ok, t_uni, d_ok, h1, alt, og = r.title_ok(), r.title_unique(), r.desc_ok(), r.h1_one(), r.alt(), r.og()
        r.templates()
        r.images_extra()
        r.linking()
        r.video()
        thin, htmlc, stuff = r.not_thin(), r.html_content(), r.stuffing()
        sh, sv, bc = r.schema_home(), r.schema_valid(), r.breadcrumbs()
        lab, field = r.psi_lab(), r.psi_field()
        google = self.combine({
            "Техничка": (30, [(3, robots_ok), (6, r.bot_ok("Googlebot")), (3, sitemap), (4, st200), (4, r.indexable("Googlebot")),
                              (3, canon), (3, https), (1, redir), (2, lv), (1, mixed), (1, hl), (1, r.lang_negotiation())]),
            "On-page": (25, [(8, t_ok), (4, t_uni), (5, d_ok), (4, h1), (2, alt), (2, og)]),
            "Контент": (15, [(8, thin), (7, htmlc)]),
            "Schema": (10, [(5, sh), (3, sv), (2, bc)]),
            "Скорость": (20, [(10, lab), (10, field)]),
        })
        tr = r.trust()
        pr, act = r.commerce()
        yandex = self.combine({
            "Техничка": (25, [(3, robots_ok), (6, r.bot_ok("YandexBot")), (3, sitemap), (4, st200), (4, r.indexable("YandexBot")),
                              (2, canon), (2, https), (1, r.clean_param())]),
            "On-page и сниппет": (20, [(8, t_ok), (5, d_ok), (4, h1), (3, alt)]),
            "Контент": (20, [(8, thin), (7, htmlc), (5, stuff)]),
            "Доверие и регион": (20, [(6, tr["phone"]), (5, tr["address"]), (5, tr["legal"]), (2, tr["email"]), (2, tr["entity"])]),
            "Коммерция": (15, [(8, pr), (7, act)]),
        })
        af, stc, ev, dates = r.citability()
        sm = self.a.get("sitemap", {})
        lastmod = (sm.get("with_lastmod", 0) / sm["url_count"]) if sm.get("url_count") else 0.0
        llms = 1.0 if self.robots.get("llms_txt", {}).get("present") else 0.0
        contacts = self.any_page(lambda p: any(p.get("contacts", {}).get(k) for k in ("email", "phone", "messenger")))
        author = self.any_page(lambda p: p.get("author"))
        geo = self.combine({
            "Доступ AI-ботов": (25, [(25, r.ai_access())]),
            "Контент в HTML": (15, [(15, htmlc)]),
            "Удобство цитирования": (25, [(8, af), (6, stc), (6, ev), (5, dates)]),
            "Сущность": (20, [(12, r.entity()), (4, author), (4, contacts)]),
            "Обнаружение": (15, [(7, lastmod), (5, r.indexable("Googlebot")), (3, llms)]),
        })
        if r.injection() and geo[0] is not None:
            geo = (max(0, geo[0] - 10), geo[1], geo[2])
        if not llms:
            self.find("P3", "geo", ["geo"], "Нет llms.txt",
                      "Необязательно: эффект слабый (geo.md). Черновик: scripts/llmstxt_gen.py.")
        if sm.get("url_count") and lastmod < 0.5:
            self.find("P3", "техничка", ["google", "yandex", "geo"], "В sitemap мало lastmod",
                      "Указывать lastmod по фактической дате изменения страницы.")
        for i in self.robots.get("issues", []):
            self.find(i["level"], "robots.txt", i.get("engines", ["google", "yandex", "geo"]), i["text"],
                      "См. robots_check и assets/robots-template.txt.")
        if self.market == "intl":
            for f in self.findings:
                if set(f["engines"]) <= {"yandex"} and f["priority"] != "P3":
                    f["priority"] = "P3"
                    f["title"] += " (важно только для Яндекса)"
        return {"google": google, "yandex": yandex, "geo": geo, "site_type": self.site_type, "market": self.market}


PRIO_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


MARKETS = {"intl": "международка (Google, AI)", "cis": "СНГ (Яндекс + Google, AI)", "mix": "микс (СНГ + зарубежье)"}


CONF = {"high": "высокая", "medium": "средняя", "low": "низкая"}


def market_note(res):
    h = res.get("market_hint")
    if not h:
        return ""
    if h.get("profile") is None:
        return " (угадать не из чего, взят микс — уточни у пользователя)"
    return f" (угадан по сайту: {'; '.join(h['evidence']) or 'нет сигналов'}; уверенность {CONF[h['confidence']]} — подтверди у пользователя)"


def score_keys(market):
    if market == "intl":
        return (("google", "Google SEO"), ("geo", "GEO-готовность"))
    if market == "cis":
        return (("yandex", "Яндекс SEO"), ("google", "Google SEO"), ("geo", "GEO-готовность"))
    return (("google", "Google SEO"), ("yandex", "Яндекс SEO"), ("geo", "GEO-готовность"))


def weakest(per):
    items = [(v, k) for k, v in per.items() if v is not None]
    return ", ".join(f"{k} {v}" for v, k in sorted(items)[:2]) if items else "—"


def read_history(path: str | None, host: str, market: str) -> dict | None:
    if not path or not os.path.exists(path):
        return None
    prev = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("host") == host and row.get("market") == market:
                prev = row
    return prev


def append_history(path: str, row: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def render(audit, psi, res, findings, prev=None) -> str:
    site = audit.get("site")
    host = urllib.parse.urlsplit(site).netloc
    pages = audit.get("pages", [])
    L = [f"# SEO + GEO аудит: {host}", "",
         f"Дата: {audit.get('fetched_at', '')[:10]} · Обойдено страниц: {len(pages)} (лимит {audit.get('max_pages')}) · "
         f"Тип сайта: {res['site_type']} · Рынок: {MARKETS[res['market']]}{market_note(res)}", "",
         "## Оценки (готовность, не прогноз)", ""]
    if prev:
        L += [f"| Оценка | Балл | Изменение с {prev.get('date', '?')} | Покрытие | Слабые блоки |", "|---|---|---|---|---|"]
    else:
        L += ["| Оценка | Балл | Покрытие | Слабые блоки |", "|---|---|---|---|"]
    for key, name in score_keys(res["market"]):
        s, cov, per = res[key]
        shown = s if s is not None else "unknown"
        if prev:
            p = (prev.get("scores") or {}).get(key)
            delta = f"{s - p:+d} (было {p})" if isinstance(s, int) and isinstance(p, int) else "нет данных"
            L.append(f"| {name} | {shown} | {delta} | {cov}% | {weakest(per)} |")
        else:
            L.append(f"| {name} | {shown} | {cov}% | {weakest(per)} |")
    L += ["", "Покрытие — доля веса, которую удалось измерить. Без PSI блок «Скорость» не считается.", ""]
    if res["market"] == "intl":
        L.append("Профиль «Международка»: оценка Яндекса не считается, находки только для Яндекса опущены в P3.")
        L.append("")
    for key, name in score_keys(res["market"]):
        per = res[key][2]
        L.append(f"- **{name}**: " + ", ".join(f"{k} {v if v is not None else 'unknown'}" for k, v in per.items()))
    L += ["", "## Находки", ""]
    for prio, title in (("P0", "P0 — блокирует индекс или AI-ответы"), ("P1", "P1 — сильно режет трафик"),
                        ("P2", "P2 — заметные улучшения"), ("P3", "P3 — полировка")):
        fs = [f for f in findings if f["priority"] == prio]
        L.append(f"### {title}")
        L.append("")
        if not fs:
            L.append("Нет.")
        for f in fs:
            L.append(f"- **{f['title']}** ({f['area']}; {', '.join(f['engines'])})")
            L.append(f"  - Как исправить: {f['fix']}")
            for u in f["urls"]:
                L.append(f"  - `{u}`")
            if f.get("detail"):
                L.append(f"  - Детали: {f['detail'][:300]}")
        L.append("")
    g = audit.get("link_graph") or {}
    if len(g.get("pages", [])) > 1 and g.get("complete"):
        L += ["## Перелинковка", "", "Слабые места сверху: сколько страниц ссылается и сколько кликов от стартовой.", "",
              "| Страница | Ссылаются страниц | Кликов от главной | Текст ссылок |", "|---|---|---|---|"]
        for r in [x for x in g["pages"] if x["url"] != g.get("start")][:10]:
            anchors = "; ".join(r["anchors"][:2]).replace("|", "/") or "нет"
            L.append(f"| {r['url']} | {r['inlinks']} | {r['depth'] if r['depth'] is not None else 'не дойти'} | {anchors} |")
        L.append("")
    rb = audit.get("robots", {})
    L += ["## Доступ ботов (robots.txt)", "", f"robots.txt: код {rb.get('status')}, режим {rb.get('mode')}, "
          f"{rb.get('size_bytes')} байт. llms.txt: {'есть' if rb.get('llms_txt', {}).get('present') else 'нет'}.", "",
          "| Бот | Назначение | Доступ | Правило |", "|---|---|---|---|"]
    for bot, row in rb.get("matrix", {}).items():
        rule = next(iter(row["paths"].values()))["rule"] or "—"
        L.append(f"| {bot} | {row['desc']} | {'открыт' if row['allowed'] else '**закрыт**'} | {rule} |")
    L += ["", "## Измерено", "", "| Что | Значение |", "|---|---|"]
    sm = audit.get("sitemap", {})
    L.append(f"| sitemap | {sm.get('url_count', 0)} URL, lastmod у {sm.get('with_lastmod', 0)} |")
    L.append(f"| Страниц 200 / всего обойдено | {sum(1 for p in pages if p.get('status') == 200)} / {len(pages)} |")
    L.append(f"| Закрыто robots для аудита | {len(audit.get('skipped_by_robots', []))} |")
    L.append(f"| Не обойдено (лимит) | {audit.get('uncrawled_queue', 0)} |")
    for url, d in (psi or {}).get("results", {}).items():
        for strat in ("mobile", "desktop"):
            m = d.get(strat) or {}
            if m.get("error"):
                L.append(f"| PSI {strat} {url} | ошибка: {str(m['error']).splitlines()[0][:100]} |")
                continue
            if not m:
                continue
            lab = m.get("lab", {})
            fld = m.get("field") or {}
            perf = lab.get("performance")
            fs = ", ".join(f"{k.upper()} {v.get('p75')} ({v.get('category')})" for k, v in fld.items() if isinstance(v, dict) and v.get("p75") is not None)
            L.append(f"| PSI {strat} {url} | Performance {int(perf * 100) if perf is not None else '—'}, "
                     f"LCP {lab.get('lcp_ms')} мс, CLS {lab.get('cls')}, TBT {lab.get('tbt_ms')} мс; поле: {fs or 'нет данных CrUX'} |")
    L += ["", "## Что скрипт не проверяет", "",
          "- Позиции, спрос и конкурентов (keywords.md: GSC, Вебмастер, Wordstat, ручной просмотр выдачи).",
          "- Качество и уникальность текста по существу, ЭПОС/E-E-A-T — нужна ручная оценка.",
          "- Ссылки и упоминания бренда, карточки в Картах, отзывы.",
          "- Фактическое цитирование в AI-ответах (geo.md → «Как измерять»).",
          "- Признаки GEO на страницах — эвристики (длина первого абзаца, вопросы в заголовках, цифры), а не смысловая проверка.", ""]
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--audit", required=True)
    ap.add_argument("--psi")
    ap.add_argument("--type", default="auto", choices=["auto", "commercial", "info"])
    ap.add_argument("--market", default="auto", choices=["auto", "intl", "cis", "mix"],
                    help="intl — Google/AI; cis — Яндекс+Google/AI; mix — всё; auto — угадать по audit market_hint "
                         "(references/markets.md)")
    ap.add_argument("--out", help="report.md")
    ap.add_argument("--json", help="scores.json")
    ap.add_argument("--history", help="seo-audit/history.jsonl: показать изменение с прошлого замера и дописать этот")
    a = ap.parse_args()
    audit = json.load(open(a.audit, encoding="utf-8"))
    if not any(p.get("status") for p in audit.get("pages", [])):
        sys.exit("В аудите нет ни одной открывшейся страницы: оценивать нечего, в историю ничего не записано")
    psi = json.load(open(a.psi, encoding="utf-8")) if a.psi else None
    hint = None
    if a.market == "auto":
        hint = audit.get("market_hint") or {"profile": None}
        a.market = hint["profile"] or "mix"
    s = Scorer(audit, psi, a.type, a.market)
    res = s.run()
    if hint:
        res["market_hint"] = hint
    findings = sorted(s.findings, key=lambda f: (PRIO_ORDER[f["priority"]], -len(f["urls"])))
    host = urllib.parse.urlsplit(audit.get("site") or "").netloc
    prev = read_history(a.history, host, a.market)
    report = render(audit, psi, res, findings, prev)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        open(a.out, "w", encoding="utf-8").write(report)
        print(f"сохранено: {a.out}", file=sys.stderr)
    else:
        print(report)
    if a.json:
        _net.dump({"scores": res, "findings": findings}, a.json)
    summary = {k: res[k][0] for k, _ in score_keys(a.market)}
    if a.history and is_local(audit.get("site") or ""):
        print("история: локальный адрес в историю не пишется, замерь после выкладки", file=sys.stderr)
    elif a.history:
        append_history(a.history, {"date": (audit.get("fetched_at") or "")[:10], "host": host, "market": a.market,
                                   "pages": len(audit.get("pages", [])), "scores": summary,
                                   "findings": {p: sum(1 for f in findings if f["priority"] == p) for p in PRIO_ORDER}})
    print(json.dumps({"scores": summary, "findings": {p: sum(1 for f in findings if f["priority"] == p) for p in PRIO_ORDER}},
                     ensure_ascii=False), file=sys.stderr)


if __name__ == "__main__":
    main()
