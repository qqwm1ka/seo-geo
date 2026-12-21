#!/usr/bin/env python3
"""Find pages that mention your competitors but not you: listings, ratings, catalogs, reviews, articles.

Usage:
  python3 -I mentions_check.py --urls places.txt --brand "qqwm1ka" --domain qqwm1ka.dev \
      --rival "BotHost|bothost.ru" --rival "Другая студия|studio.ru" [--log seo-audit/mentions.json] [--md seo-audit/mentions.md]
  python3 -I mentions_check.py --set https://site.ru/top-10 written|placed|refused|skip [--note "ответили 12.01"]

places.txt: one address per line, taken from real search results («лучшие X», «топ X», «альтернативы Y», "best X for Y")
and from the sources AI answers cite. One GET per page, robots.txt respected. Read-only: nobody is written to.
Repeated runs keep the statuses. E-mail addresses are not collected, only the link to a contact or submit page.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402
import crawl_audit  # noqa: E402

CONTACT_RX = [re.compile(x, re.I) for x in (  # best first
    r"add[-_ ](your|a |site|company|listing|product)|submit|suggest|добавить (компанию|сайт|сервис|себя|проект)|предложить|стать участником",
    r"contact|kontakt|контакт|связаться|написать нам|обратная связь", r"редакци|editorial|advertis|реклама на|рекламодател|/ads?/?$",
    r"/about(-us)?/?$|о проекте|о нас|о компании")]
STATUSES = {"new": "не писали", "written": "написали", "placed": "разместили", "refused": "отказ", "skip": "не нужно"}
VERDICTS = {"gap": "конкуренты есть, тебя нет", "unlinked": "ты есть, но без ссылки", "here": "ты есть, со ссылкой",
            "none": "нет ни тебя, ни конкурентов", "error": "не открылась"}
ORDER = ("gap", "unlinked", "here", "none", "error")


def word_rx(names: list[str]):
    return re.compile(r"(?<!\w)(" + "|".join(re.escape(n) for n in names if n) + r")(?!\w)", re.I)


def same_site(netloc: str, domain: str) -> bool:
    host = netloc.lower().split(":")[0]
    return bool(domain) and (host == domain or host.endswith("." + domain))


def look(url: str, brand: list[str], domain: str, rivals: list[tuple[str, str]], allow_local: bool) -> dict:
    parts = urllib.parse.urlsplit(url)
    robots = _net.fetch(f"{parts.scheme}://{parts.netloc}/robots.txt", allow_local=allow_local, retries=0, timeout=10)
    if robots.get("status") == 200:
        ok, rule, _ = _net.is_allowed(_net.parse_robots(_net.decode(robots)), ["seo-geo-audit"],
                                      (parts.path or "/") + ("?" + parts.query if parts.query else ""))
        if not ok:
            return {"verdict": "error", "error": f"закрыта в robots.txt ({rule}), посмотри в браузере"}
    res = _net.fetch(url, allow_local=allow_local)
    if res.get("status") != 200:
        return {"verdict": "error", "error": res.get("error") or f"ответ {res.get('status')}, посмотри в браузере"}
    p = crawl_audit.PageParser()
    try:
        p.feed(_net.decode(res))
        p.close()
    except Exception as exc:  # malformed HTML
        return {"verdict": "error", "error": f"не разобрать: {exc}"}
    text = " ".join(" ".join(p.text_parts).split())
    if len(text) < 200 and p.scripts:
        return {"verdict": "error", "error": "текст появляется только через JavaScript, посмотри в браузере"}
    base = res.get("final_url") or url
    links = [(urllib.parse.urlsplit(urllib.parse.urljoin(base, a["href"])), a) for a in p.anchors if a["href"].strip()]

    def link_to(dom):
        rels = [a["rel"].lower() for u, a in links if same_site(u.netloc, dom)]
        return None if not rels else "обычная" if any(not re.search("nofollow|sponsored|ugc", r) for r in rels) else "nofollow"
    mine_link = link_to(domain)
    named = bool(word_rx(brand).search(text)) if brand else False
    found = []
    for name, dom in rivals:
        lk = link_to(dom)
        if lk or word_rx([name]).search(text):
            found.append({"name": name, "link": lk})
    own = [(urllib.parse.urlunsplit(u), a) for u, a in links if u.scheme in ("http", "https")
           and same_site(u.netloc, urllib.parse.urlsplit(base).netloc.lower().split(":")[0]) and len(a["text"].strip()) <= 40]
    contact = next((full for rx in CONTACT_RX for full, a in own
                    if rx.search(" ".join(a["text"].split())) or rx.search(urllib.parse.urlsplit(full).path)
                    and full.count("-") < 4), None)
    verdict = "here" if mine_link else "unlinked" if named else "gap" if found else "none"
    return {"verdict": verdict, "title": " ".join((p.title or "").split())[:120], "mine": {"named": named, "link": mine_link},
            "rivals": found, "contact": contact}


def render(rows: dict) -> str:
    items = sorted(rows.items(), key=lambda kv: (ORDER.index(kv[1]["verdict"]), -len(kv[1].get("rivals", []))))
    n = {v: sum(1 for _, r in items if r["verdict"] == v) for v in ORDER}
    L = ["# Где есть конкуренты, но нет тебя", "", "Проверено страниц: " + str(len(items)) + ". "
         + "; ".join(f"{VERDICTS[v]}: {n[v]}" for v in ORDER if n[v]) + ".", "",
         "| Площадка | Что там | Конкуренты | Ссылка у них | Куда писать | Статус |", "|---|---|---|---|---|---|"]
    for url, r in items:
        rv = r.get("rivals", [])
        link = ", ".join(sorted({x["link"] or "нет" for x in rv})) or "—"
        L.append(f"| [{(r.get('title') or url).replace('|', '/').replace('[', '(').replace(']', ')')}]({url}) | {r.get('error') or VERDICTS[r['verdict']]} | "
                 f"{', '.join(x['name'] for x in rv) or '—'} | {link} | {r.get('contact') or '—'} | {STATUSES[r.get('status', 'new')]}"
                 f"{': ' + r['note'] if r.get('note') else ''} |")
    L += ["", "Письма и заявки отправляет владелец или ты после его «да». Шаблоны: references/mentions.md.", ""]
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--urls", help="файл со списком адресов")
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--brand", action="append", default=[], help="название, можно несколько раз (кириллица, латиница)")
    ap.add_argument("--domain", default="")
    ap.add_argument("--rival", action="append", default=[], help='"Название|domain.ru"')
    ap.add_argument("--log", default="seo-audit/mentions.json")
    ap.add_argument("--md")
    ap.add_argument("--set", nargs=2, metavar=("URL", "СТАТУС"))
    ap.add_argument("--note")
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--allow-local", action="store_true")
    a = ap.parse_args()
    rows = {}
    if os.path.exists(a.log):
        with open(a.log, encoding="utf-8") as fh:
            rows = json.load(fh)
    if a.set:
        url, status = a.set
        if status not in STATUSES:
            sys.exit("Статус: " + ", ".join(STATUSES))
        if url not in rows:
            sys.exit(f"Адреса нет в {a.log}")
        rows[url].update(status=status, status_date=dt.date.today().isoformat(), **({"note": a.note} if a.note else {}))
    else:
        urls = list(a.url)
        if a.urls:
            with open(a.urls, encoding="utf-8") as fh:
                urls += [ln.strip() for ln in fh if ln.strip() and not ln.lstrip().startswith("#")]
        rivals = [(r.split("|", 1)[0].strip(), (r.split("|", 1)[1] if "|" in r else "").strip().lower().removeprefix("www.")) for r in a.rival]
        if not urls or not rivals or not (a.brand or a.domain):
            sys.exit("Нужны адреса (--urls или --url), --rival и хотя бы одно из --brand, --domain")
        domain = a.domain.lower().removeprefix("www.")
        urls = list(dict.fromkeys(urls))
        for i, url in enumerate(urls):
            print(f"[{i + 1}/{len(urls)}] {url}", file=sys.stderr)
            keep = {k: v for k, v in rows.get(url, {}).items() if k in ("status", "status_date", "note")}
            rows[url] = {**look(url, a.brand, domain, rivals, a.allow_local), "checked": dt.date.today().isoformat(), "status": "new", **keep}
            if i + 1 < len(urls):
                time.sleep(a.delay)
    os.makedirs(os.path.dirname(os.path.abspath(a.log)), exist_ok=True)
    with open(a.log, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=2)
    text = render(rows)
    if a.md:
        os.makedirs(os.path.dirname(os.path.abspath(a.md)), exist_ok=True)
        with open(a.md, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"сохранено: {a.md}", file=sys.stderr)
    else:
        print(text)


if __name__ == "__main__":
    main()
