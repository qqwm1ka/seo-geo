#!/usr/bin/env python3
"""Check whether a newer seo-geo version is published on GitHub.

Compares `version:` in the local SKILL.md with SKILL.md on the main branch of the public repo.
Checks the network at most once a day (cache in ~/.cache/seo-geo/update-check.json) and
never updates anything itself: it prints one line with the command to update.
Without network it prints a short note and exits 0, so work can go on.

Usage: python3 -I update_check.py [--force] [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402

REPO = "qqwm1ka/seo-geo"
REMOTE_SKILL = f"https://raw.githubusercontent.com/{REPO}/main/SKILL.md"
REPO_URL = f"https://github.com/{REPO}"
CACHE = os.path.expanduser("~/.cache/seo-geo/update-check.json")
TTL = 24 * 3600
VERSION_RX = re.compile(r"^\s*version:\s*['\"]?(\d+(?:\.\d+)*)", re.M)


def parse_version(text: str) -> str | None:
    head = text.split("\n---", 2)[0] if text.startswith("---") else text[:2000]
    m = VERSION_RX.search(head)
    return m.group(1) if m else None


def as_tuple(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def read_cache() -> dict:
    try:
        with open(CACHE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def write_cache(data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
    except OSError:
        pass


def remote_version(force: bool) -> tuple[str | None, str]:
    cache = read_cache()
    if not force and cache.get("remote") and time.time() - cache.get("checked", 0) < TTL:
        return cache["remote"], "кэш"
    res = _net.fetch(REMOTE_SKILL, timeout=6, retries=0, max_bytes=300 * 1024)
    if res.get("status") != 200:
        return None, res.get("error") or f"HTTP {res.get('status')}"
    v = parse_version(_net.decode(res))
    if v:
        write_cache({"checked": time.time(), "remote": v})
    return v, "GitHub"


def main() -> None:
    ap = argparse.ArgumentParser(description="Проверка новой версии скилла seo-geo")
    ap.add_argument("--force", action="store_true", help="не брать результат из кэша")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    real = os.path.realpath(root)
    with open(os.path.join(root, "SKILL.md"), encoding="utf-8") as fh:
        local = parse_version(fh.read()) or "0"
    remote, source = remote_version(a.force)
    is_git = os.path.isdir(os.path.join(real, ".git"))
    command = f"git -C {real} pull --ff-only" if is_git else None

    if remote is None:
        status, line = "unknown", f"seo-geo {local}: не удалось проверить обновления ({source}), работаем дальше."
    elif as_tuple(remote) > as_tuple(local):
        status = "update"
        how = f"Обновить: {command}" if command else f"Обновить: скачай свежую версию с {REPO_URL} и замени папку {real}"
        line = f"seo-geo: вышла версия {remote}, у тебя {local}. {how}"
    else:
        status, line = "current", f"seo-geo {local}: версия актуальная."

    if a.json:
        print(json.dumps({"status": status, "local": local, "remote": remote, "source": source,
                          "path": real, "command": command}, ensure_ascii=False))
    else:
        print(line)


if __name__ == "__main__":
    main()
