#!/usr/bin/env python3
"""Compare your page with the pages that rank for the same query: what the top has and yours lacks.

Usage:
  python3 -I compare_pages.py --mine https://site.ru/page --rival https://a.ru/x --rival https://b.ru/y [--query "запрос"] [--md cmp.md] [--out cmp.json]
  python3 -I compare_pages.py --mine https://site.ru/page --rivals rivals.txt --query "telegram bot development"

Rival URLs come from the real search results for the query (Google or Yandex, opened in a browser or web search),
3–5 organic results, not ads or marketplaces unless they are what ranks. One GET per page, robots.txt respected.
Output: side-by-side table (words, headings, questions, tables, lists, prices, FAQ, schema types, images, contacts,
answer-first, dates, author) and "gaps": what most rivals have and your page does not.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402
import crawl_audit  # noqa: E402

FAQ_RX = re.compile(r"(FAQ|частые вопросы|вопросы и ответы|frequently asked|常见问题)", re.I)


def fetch_page(url: str, allow_local: bool) -> dict:
    parts = urllib.parse.urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}"
    robots = _net.fetch(base + "/robots.txt", allow_local=allow_local, retries=0, timeout=10)
    if robots.get("status") == 200:
        parsed = _net.parse_robots(_net.decode(robots))
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        ok, rule, _ = _net.is_allowed(parsed, ["seo-geo-audit"], path)
        if not ok:
            return {"url": url, "error": f"закрыто в robots.txt ({rule})"}
    res = _net.fetch(url, allow_local=allow_local, max_bytes=8 * 1024 * 1024)
    page, _ = crawl_audit.analyze_page(url, res, parts.netloc.lower())
    if page.get("error") or page.get("status") != 200:
        return {"url": url, "error": page.get("error") or f"ответ {page.get('status')}"}
    text = _net.decode(res)
    types = sorted({t for e in page.get("jsonld", []) for t in e.get("types", [])})
    heads = page.get("headings", [])
    return {
        "url": url,
        "title": page.get("title"),
        "h1": (page.get("h1") or [""])[0] if page.get("h1") else "",
        "words": page.get("word_count", 0),
        "h2_h3": sum(1 for h in heads if h["level"] in (2, 3)),
        "questions": page["geo"]["question_headings"],
        "lists": page["geo"]["lists"],
        "tables": page["geo"]["tables"],
        "numbers": page["geo"]["numbers"],
        "answer_first": page["geo"]["answer_first"],
        "citations": page["geo"]["outbound_citations"],
        "prices": page["commerce"]["prices"],
        "forms": page["commerce"]["forms"],
        "faq": bool(FAQ_RX.search(text)) or "FAQPage" in types,
        "schema": types,
        "images": page["images"]["total"],
        "phone": page["contacts"]["phone"],
        "messenger": page["contacts"]["messenger"],
        "date": bool(page["dates"]["visible"] or page["dates"]["jsonld_modified"] or page["dates"]["jsonld_published"]),
        "author": bool(page.get("author")),
        "headings": [h["text"] for h in heads if h["level"] in (2, 3)][:25],
    }


ROWS = [
    ("words", "Слов в основном тексте", "num"),
    ("h2_h3", "Подзаголовков H2–H3", "num"),
    ("questions", "Подзаголовков-вопросов", "num"),
    ("answer_first", "Короткий ответ в начале", "bool"),
    ("lists", "Списков", "num"),
    ("tables", "Таблиц", "num"),
    ("numbers", "Цифр и фактов", "num"),
    ("prices", "Упоминаний цен", "num"),
    ("faq", "Блок FAQ", "bool"),
    ("forms", "Форм", "num"),
    ("images", "Картинок", "num"),
    ("citations", "Ссылок на источники", "num"),
    ("phone", "Телефон", "bool"),
    ("messenger", "Мессенджер", "bool"),
    ("date", "Дата публикации или обновления", "bool"),
    ("author", "Автор", "bool"),
]

GAP_TEXT = {
    "tables": "таблица (цены, сравнение, характеристики)",
    "prices": "цены или вилка цен прямо на странице",
    "faq": "блок частых вопросов",
    "questions": "подзаголовки в виде вопросов, как их задают в поиске",
    "answer_first": "короткий ответ на запрос в первом абзаце",
    "lists": "списки (этапы, что входит, преимущества)",
    "numbers": "конкретные цифры: сроки, цены, опыт, результаты",
    "forms": "форма заявки",
    "phone": "телефон",
    "messenger": "кнопка мессенджера",
    "date": "дата обновления",
    "author": "автор или эксперт",
    "citations": "ссылки на источники",
    "images": "картинки или скриншоты",
}


def median(xs: list[float]) -> float:
    xs = sorted(xs)
    n = len(xs)
    return 0 if not n else (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2)


def gaps(mine: dict, rivals: list[dict]) -> list[str]:
    out = []
    n = len(rivals)
    if not n:
        return out
    need = max(2, (n + 1) // 2)  # most rivals
    for key, _, kind in ROWS:
        if key == "words":
            continue
        have = sum(1 for r in rivals if (r[key] > 0 if kind == "num" else r[key]))
        mine_has = mine[key] > 0 if kind == "num" else mine[key]
        if have >= need and not mine_has and key in GAP_TEXT:
            out.append(f"{GAP_TEXT[key]} — есть у {have} из {n}, у тебя нет")
    med = median([r["words"] for r in rivals])
    if med and mine["words"] < med * 0.6:
        out.append(f"текста заметно меньше: {mine['words']} слов против медианы {int(med)}. Добирай ответами на вопросы, а не водой")
    sch = {}
    for r in rivals:
        for t in r["schema"]:
            sch[t] = sch.get(t, 0) + 1
    for t, c in sorted(sch.items(), key=lambda x: -x[1]):
        if c >= need and t not in mine["schema"] and t not in ("WebSite", "WebPage", "SiteNavigationElement"):
            out.append(f"разметка {t} — есть у {c} из {n}, у тебя нет")
    return out


def cell(v, kind: str) -> str:
    if kind == "bool":
        return "да" if v else "нет"
    return str(v)


def render(query: str | None, mine: dict, rivals: list[dict], failed: list[dict]) -> str:
    L = [f"# Сравнение с конкурентами{': «' + query + '»' if query else ''}", ""]
    names = ["Твоя"] + [urllib.parse.urlsplit(r["url"]).netloc for r in rivals]
    L += ["| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for key, label, kind in ROWS:
        L.append(f"| {label} | " + " | ".join(cell(p[key], kind) for p in [mine] + rivals) + " |")
    L.append("| Разметка | " + " | ".join(", ".join(p["schema"]) or "нет" for p in [mine] + rivals) + " |")
    g = gaps(mine, rivals)
    L += ["", "## Чего не хватает твоей странице", ""]
    if len(rivals) < 2:
        L += ["Открылось меньше двух конкурентов: выводов нет. Возьми 3–5 адресов из выдачи."]
    else:
        L += [f"- {x}" for x in g] if g else ["По этим признакам страница не отстаёт. Ищи разницу в смысле: опыт, кейсы, цены, ответ на запрос."]
    L += ["", "## Подзаголовки конкурентов", "", "Темы, которые раскрывают в топе. Бери как список вопросов, а не как текст для копирования.", ""]
    for r in rivals:
        L.append(f"**{urllib.parse.urlsplit(r['url']).netloc}**: " + "; ".join(r["headings"][:12]))
        L.append("")
    if failed:
        L += ["Не проверены: " + "; ".join(f"{f['url']} ({f['error']})" for f in failed), ""]
    L += ["Это признаки структуры, а не причина позиций: в топе решают ещё ссылки, возраст, бренд и поведение. "
          "Копировать чужой текст нельзя, нужен свой ответ лучше."]
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mine", required=True)
    ap.add_argument("--rival", action="append", default=[])
    ap.add_argument("--rivals", help="файл с адресами конкурентов, по одному в строке")
    ap.add_argument("--query")
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--allow-local", action="store_true")
    ap.add_argument("--md")
    ap.add_argument("--out")
    a = ap.parse_args()
    urls = list(a.rival)
    if a.rivals:
        with open(a.rivals, encoding="utf-8") as f:
            urls += [ln.strip() for ln in f if ln.strip().startswith("http")]
    urls = [u for u in dict.fromkeys(urls) if u != a.mine][:8]
    if not urls:
        sys.exit("нужен хотя бы один --rival")
    print(f"моя: {a.mine}", file=sys.stderr)
    mine = fetch_page(a.mine, a.allow_local)
    if mine.get("error"):
        sys.exit(f"твоя страница не открылась: {mine['error']}")
    rivals, failed = [], []
    for u in urls:
        time.sleep(a.delay)
        print(f"конкурент: {u}", file=sys.stderr)
        r = fetch_page(u, a.allow_local)
        (failed if r.get("error") else rivals).append(r)
    md = render(a.query, mine, rivals, failed)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(md)
        print(f"отчёт: {a.md}", file=sys.stderr)
    _net.dump({"query": a.query, "mine": mine, "rivals": rivals, "failed": failed, "gaps": gaps(mine, rivals)}, a.out)


if __name__ == "__main__":
    main()
