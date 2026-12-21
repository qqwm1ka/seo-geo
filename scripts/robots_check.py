#!/usr/bin/env python3
"""robots.txt + llms.txt check: bot access matrix (search, AI search, AI training), sitemaps, Yandex directives.

Usage: python3 -I robots_check.py https://site.ru [--paths / /blog/] [--allow-local] [--out robots.json]
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402


ENGINES = {"Googlebot": ["google"], "YandexBot": ["yandex"], "Bingbot": ["bing", "geo"], "YandexAdditional": ["yandex", "geo"],
           "OAI-SearchBot": ["geo"], "ChatGPT-User": ["geo"], "PerplexityBot": ["geo"], "Claude-SearchBot": ["geo"]}


def run(url: str, allow_local: bool = False, paths: list[str] | None = None) -> dict:
    base = _net.origin(url)
    paths = paths or ["/"]
    res = _net.fetch(base + "/robots.txt", allow_local=allow_local, max_bytes=600 * 1024)
    out: dict = {"origin": base, "robots_url": base + "/robots.txt", "status": res.get("status"),
                 "error": res.get("error"), "redirects": res.get("redirects", []), "issues": []}
    status = res.get("status")
    text = _net.decode(res) if status and 200 <= status < 300 else ""
    size = len(res.get("body") or b"")
    out["size_bytes"] = size
    if status is None:
        out["mode"] = "unreachable"
        out["issues"].append({"level": "P1", "text": f"robots.txt недоступен: {res.get('error')}. "
                              "Google при недоступности временно не обходит сайт."})
    elif 500 <= status:
        out["mode"] = "server-error"
        out["issues"].append({"level": "P0", "text": f"robots.txt отдаёт {status}: Google считает весь сайт закрытым, пока ошибка не уйдёт."})
    elif 400 <= status:
        out["mode"] = "allow-all"
        out["issues"].append({"level": "P2", "text": f"robots.txt отдаёт {status}: боты считают, что разрешено всё. Нет Sitemap и Clean-param."})
    else:
        out["mode"] = "parsed"
    if size > 500 * 1024:
        out["issues"].append({"level": "P1", "text": "robots.txt больше 500 КБ: Яндекс и Google обрежут или проигнорируют его."})
    if text and any(ord(ch) > 127 for ch in text.split("#")[0]):
        non_ascii = [ln for ln in text.splitlines() if any(ord(c) > 127 for c in ln.split("#", 1)[0])]
        if non_ascii:
            out["issues"].append({"level": "P2", "text": "В правилах robots.txt есть не-ASCII символы (кириллица). "
                                  "Используй punycode и URL-кодирование.", "lines": non_ascii[:5]})
    parsed = _net.parse_robots(text)
    out["sitemaps"] = parsed["sitemaps"]
    out["clean_params"] = parsed["clean_params"]
    out["deprecated"] = {"host": parsed["hosts"], "crawl_delay": parsed["crawl_delays"]}
    out["unknown_directives"] = parsed["unknown_directives"]
    if parsed["hosts"]:
        out["issues"].append({"level": "P3", "engines": ["yandex"], "text": "Директива Host устарела: Яндекс её не читает. Главное зеркало — через 301 и Вебмастер."})
    if parsed["crawl_delays"]:
        out["issues"].append({"level": "P3", "engines": ["yandex"], "text": "Crawl-delay Яндекс игнорирует с 2018 г., Google не поддерживает. Скорость обхода — в Вебмастере."})
    matrix = {}
    for bot, (tokens, purpose, desc) in _net.BOTS.items():
        row = {"purpose": purpose, "desc": desc, "paths": {}}
        for p in paths:
            if out["mode"] == "server-error" and bot == "Googlebot":
                row["paths"][p] = {"allowed": False, "rule": "robots.txt 5xx", "group": "-"}
                continue
            allowed, rule, group = _net.is_allowed(parsed, tokens, p)
            row["paths"][p] = {"allowed": allowed, "rule": rule, "group": group}
        row["allowed"] = all(v["allowed"] for v in row["paths"].values())
        matrix[bot] = row
    out["matrix"] = matrix
    for bot in _net.SEARCH_CRITICAL:
        if not matrix[bot]["allowed"]:
            r = next(iter(matrix[bot]["paths"].values()))
            out["issues"].append({"level": "P0", "engines": ENGINES[bot], "text": f"{bot} закрыт ({r['rule']}, группа {r['group']}): сайт выпадает из поиска."})
    for bot in _net.AI_SEARCH:
        if not matrix[bot]["allowed"]:
            r = next(iter(matrix[bot]["paths"].values()))
            out["issues"].append({"level": "P1", "engines": ENGINES[bot], "text": f"{bot} закрыт ({r['rule']}): {matrix[bot]['desc']} — сайт не попадёт в эти AI-ответы."})
    if not parsed["sitemaps"]:
        out["issues"].append({"level": "P2", "text": "В robots.txt нет строки Sitemap:. Добавь абсолютный URL sitemap.xml."})
    # llms.txt
    lt = _net.fetch(base + "/llms.txt", allow_local=allow_local, max_bytes=200 * 1024)
    ltype = (lt.get("headers") or {}).get("content-type", "")
    has_llms = lt.get("status") == 200 and "html" not in ltype.lower()
    out["llms_txt"] = {"status": lt.get("status"), "present": has_llms, "content_type": ltype}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("--paths", nargs="*", default=["/"], help="пути для проверки доступа")
    ap.add_argument("--allow-local", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--table", action="store_true", help="печатать таблицу вместо JSON")
    a = ap.parse_args()
    a.url = _net.with_scheme(a.url)
    probe = _net.fetch(_net.normalize(a.url), allow_local=a.allow_local, max_bytes=64 * 1024)
    if not probe.get("status"):
        sys.exit(f"Сайт не открылся, robots.txt не проверен: {probe.get('error') or 'нет ответа'}")
    data = run(a.url, a.allow_local, a.paths)
    if a.table:
        print(f"robots.txt: {data['status']} ({data['mode']}), {data['size_bytes']} байт")
        for bot, row in data["matrix"].items():
            mark = "OK " if row["allowed"] else "ЗАКРЫТ"
            rule = next(iter(row["paths"].values()))["rule"]
            print(f"  {mark:7} {bot:20} {row['purpose']:12} {rule}")
        for i in data["issues"]:
            print(f"  [{i['level']}] {i['text']}")
    if a.out or not a.table:
        _net.dump(data, a.out)


if __name__ == "__main__":
    main()
