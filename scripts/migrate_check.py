#!/usr/bin/env python3
"""Check redirects after a site move or redesign: every old URL must reach a live page in one 301 hop.

Usage:
  python3 -I migrate_check.py --old old-sitemap.xml [--map map.csv] [--base https://staging.site.ru] [--out res.json] [--md report.md]
  python3 -I migrate_check.py --old https://site.ru/sitemap.xml --urls extra.txt --expect-host new-site.ru
  python3 -I migrate_check.py --old old-sitemap.xml --new new-sitemap.xml --draft-map map.csv   (draft of the 301 map, no requests to old URLs)

--old      old sitemap: saved file or URL (sitemap index is followed). Save it BEFORE the move.
--urls     extra old URLs, one per line (top pages from Search Console or Вебмастер, backlinks targets).
--map      CSV old,new: the agreed redirect map; final URL must match it.
--base     check old paths against another host (staging), e.g. https://new.site.ru
--new      new sitemap (file or URL) for --draft-map.
Read-only: HEAD requests (GET when HEAD is refused), pause --delay between URLs.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402

PERMANENT = (301, 308)


def _read_source(src: str, allow_local: bool) -> bytes:
    if os.path.exists(src):
        with open(src, "rb") as f:
            return f.read()
    res = _net.fetch(src, allow_local=allow_local, max_bytes=30 * 1024 * 1024)
    if res.get("status") != 200:
        sys.exit(f"не удалось получить {src}: {res.get('error') or res.get('status')}")
    return res.get("body") or b""


def load_locs(src: str, allow_local: bool, depth: int = 0) -> list[str]:
    body = _read_source(src, allow_local)
    if body[:2] == b"\x1f\x8b":
        import gzip
        body = gzip.decompress(body)
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        # plain list of URLs
        return [ln.strip() for ln in body.decode("utf-8", "replace").splitlines() if ln.strip().startswith("http")]
    tag = root.tag.split("}")[-1]
    locs = [el.text.strip() for el in root.iter() if el.tag.split("}")[-1] == "loc" and el.text]
    if tag == "sitemapindex" and depth < 2:
        out: list[str] = []
        for child in locs[:50]:
            out += load_locs(child, allow_local, depth + 1)
        return out
    return locs


def rebase(url: str, base: str | None) -> str:
    if not base:
        return url
    b, u = urllib.parse.urlsplit(base), urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((b.scheme, b.netloc, u.path or "/", u.query, ""))


def norm(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    path = p.path or "/"
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), path, p.query, ""))


def check_one(url: str, expected: str | None, expect_host: str | None, allow_local: bool) -> dict:
    res = _net.fetch(url, method="HEAD", allow_local=allow_local, retries=0, timeout=15)
    if res.get("status") in (405, 501) or (res.get("error") and not res.get("redirects")):
        res = _net.fetch(url, allow_local=allow_local, retries=0, timeout=15, max_bytes=64 * 1024)
    chain = res.get("redirects") or []
    final, status = res.get("final_url") or url, res.get("status")
    r = {"old": url, "final": final, "status": status, "hops": len(chain),
         "codes": [c["status"] for c in chain], "problems": []}

    def bad(prio: str, text: str) -> None:
        r["problems"].append({"priority": prio, "text": text})

    if res.get("error"):
        bad("P0", f"ошибка: {res['error']}")
        return r
    if status in (404, 410):
        bad("P0", f"страница пропала: {status}")
    elif status and status >= 500:
        bad("P0", f"ошибка сервера {status}")
    elif status and status != 200:
        bad("P1", f"итоговый ответ {status}, нужен 200")
    if chain and chain[0]["status"] not in PERMANENT:
        bad("P1", f"временный редирект {chain[0]['status']}, нужен 301")
    if len(chain) > 1:
        bad("P2", f"цепочка из {len(chain)} редиректов, нужен один")
    old_path = urllib.parse.urlsplit(url).path or "/"
    new_path = urllib.parse.urlsplit(final).path or "/"
    if chain and old_path not in ("", "/") and new_path == "/":
        bad("P1", "редирект на главную: поисковики считают это пропавшей страницей")
    if expected and norm(final) != norm(expected):
        bad("P1", f"ведёт не туда: ждали {expected}")
    if expect_host and urllib.parse.urlsplit(final).hostname != expect_host:
        bad("P1", f"итог не на {expect_host}")
    return r


def draft_map(old: list[str], new: list[str]) -> list[tuple[str, str, str]]:
    by_path = {urllib.parse.urlsplit(u).path.rstrip("/") or "/": u for u in new}
    by_slug: dict[str, list[str]] = {}
    for u in new:
        slug = (urllib.parse.urlsplit(u).path.rstrip("/").rsplit("/", 1)[-1]).lower()
        if slug:
            by_slug.setdefault(slug, []).append(u)
    rows = []
    for u in old:
        path = urllib.parse.urlsplit(u).path.rstrip("/") or "/"
        slug = path.rsplit("/", 1)[-1].lower()
        if path in by_path:
            rows.append((u, by_path[path], "тот же путь"))
        elif slug and len(by_slug.get(slug, [])) == 1:
            rows.append((u, by_slug[slug][0], "тот же slug, проверь"))
        else:
            rows.append((u, "", "подбери вручную"))
    return rows


def render(results: list[dict], meta: dict) -> str:
    probs = [r for r in results if r["problems"]]
    counts = {p: sum(1 for r in results for x in r["problems"] if x["priority"] == p) for p in ("P0", "P1", "P2")}
    home = sum(1 for r in results for x in r["problems"] if x["text"].startswith("редирект на главную"))
    L = [f"# Проверка редиректов: {meta['source']}", "",
         f"Проверено адресов: {len(results)}. Без проблем: {len(results) - len(probs)}. "
         f"Проблем: P0 {counts['P0']}, P1 {counts['P1']}, P2 {counts['P2']}.", ""]
    if meta.get("base"):
        L += [f"Старые пути проверялись на {meta['base']}.", ""]
    if home > 3:
        L += [f"**{home} адресов ведут на главную.** Так теряется трафик этих страниц: нужен 301 на ближайшую по смыслу страницу.", ""]
    if not probs:
        L += ["Все старые адреса за один 301 ведут на живые страницы."]
        return "\n".join(L) + "\n"
    L += ["| Старый адрес | Итог | Коды | Проблема |", "|---|---|---|---|"]
    order = {"P0": 0, "P1": 1, "P2": 2}
    for r in sorted(probs, key=lambda r: min(order[x["priority"]] for x in r["problems"]))[:100]:
        txt = "; ".join(f"{x['priority']} {x['text']}" for x in r["problems"])
        codes = " ".join(map(str, r["codes"] + [r["status"]])) if r["status"] else " ".join(map(str, r["codes"]))
        L.append(f"| {r['old']} | {r['final']} | {codes} | {txt} |")
    if len(probs) > 100:
        L += ["", f"Показаны первые 100 из {len(probs)}; все — в JSON."]
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--old", help="старый sitemap: файл или URL")
    ap.add_argument("--urls", help="файл со старыми адресами, по одному в строке")
    ap.add_argument("--map", help="CSV old,new")
    ap.add_argument("--base", help="проверять старые пути на этом хосте (стейджинг)")
    ap.add_argument("--expect-host", help="итог должен быть на этом хосте")
    ap.add_argument("--new", help="новый sitemap для --draft-map")
    ap.add_argument("--draft-map", help="записать черновик карты редиректов в CSV и выйти")
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--delay", type=float, default=0.2)
    ap.add_argument("--allow-local", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--md")
    a = ap.parse_args()

    old: list[str] = []
    if a.old:
        old += load_locs(a.old, a.allow_local)
    if a.urls:
        with open(a.urls, encoding="utf-8") as f:
            old += [ln.strip() for ln in f if ln.strip().startswith("http")]
    old = list(dict.fromkeys(old))
    if not old:
        sys.exit("нет старых адресов: передай --old или --urls")

    if a.draft_map:
        if not a.new:
            sys.exit("для --draft-map нужен --new (новый sitemap)")
        rows = draft_map(old, load_locs(a.new, a.allow_local))
        with open(a.draft_map, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["old", "new", "note"])
            w.writerows(rows)
        manual = sum(1 for r in rows if not r[1])
        print(f"черновик карты: {a.draft_map}; адресов {len(rows)}, подобрать вручную {manual}", file=sys.stderr)
        return

    mapping: dict[str, str] = {}
    if a.map:
        with open(a.map, encoding="utf-8") as f:
            for row in csv.reader(f):
                if len(row) >= 2 and row[0].startswith("http") and row[1].startswith("http"):
                    mapping[norm(row[0])] = row[1]

    results = []
    for i, u in enumerate(old[: a.limit], 1):
        target = rebase(u, a.base)
        expected = mapping.get(norm(u))
        if expected and a.base:
            expected = rebase(expected, a.base)
        print(f"[{i}/{min(len(old), a.limit)}] {target}", file=sys.stderr)
        results.append(check_one(target, expected, a.expect_host, a.allow_local))
        time.sleep(a.delay)

    meta = {"source": a.old or a.urls, "base": a.base, "checked": len(results), "total_old": len(old)}
    summary = {p: sum(1 for r in results for x in r["problems"] if x["priority"] == p) for p in ("P0", "P1", "P2")}
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(render(results, meta))
        print(f"отчёт: {a.md}", file=sys.stderr)
    _net.dump({"meta": meta, "summary": summary, "results": results}, a.out)


if __name__ == "__main__":
    main()
