#!/usr/bin/env python3
"""Change log with before/after measurement: what was edited, when, and whether it helped.

Usage:
  python3 -I changes.py add --url https://site.ru/page --what "новый title" [--why "мало кликов"] [--before "было"] [--after "стало"]
                            [--date 2026-12-22]        дата, когда правка появилась на сайте; --url можно несколько раз
  python3 -I changes.py list                           журнал и что пора замерить
  python3 -I changes.py measure --site sc-domain:site.ru [--id 3]      из Search Console
  python3 -I changes.py measure --csv-before b.csv --csv-after a.csv --id 3          выгрузки страниц за 28 дней до и после
  python3 -I changes.py measure --id 3 --clicks 12 30 --site-clicks 300 320          числа до и после, снятые в кабинете

Журнал: --log seo-audit/changes.jsonl. Сравниваются 28 дней до правки и 28 после, с поправкой на то, как за это время
изменился остальной сайт. Only appends to the log, the site and the cabinets are not touched.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _search as S  # noqa: E402
import dashboard  # noqa: E402

LAG = 3  # Search Console final data comes with a delay
VERDICTS = {"up": "похоже, помогло", "down": "похоже, стало хуже", "same": "разницы не видно", "few": "мало данных"}
ADVICE = {"up": "оставить и повторить приём на похожих страницах", "down": "проверить выдачу и вернуть как было",
          "same": "оставить, пробовать другое", "few": "замерить позже с окном подлиннее: --window 56"}


def load(path: str) -> tuple[list[dict], dict[int, dict]]:
    changes, results = [], {}
    for r in dashboard.read_jsonl(path):
        if r.get("type") == "result":
            results[r["id"]] = r
        elif r.get("id"):
            changes.append(r)
    return changes, results


def append(path: str, row: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def windows(date: dt.date, days: int):
    one = dt.timedelta(days=1)
    return (date - dt.timedelta(days=days), date - one), (date + one, date + dt.timedelta(days=days))


def ready_on(date: dt.date, days: int) -> dt.date:
    return date + dt.timedelta(days=days + LAG)


def judge(before: float, after: float, rest_before: float | None, rest_after: float | None) -> dict:
    """Did the page change more than the rest of the site did. Clicks are treated as random counts."""
    ratio, adjusted = 1.0, False
    if rest_before and rest_after and rest_before >= 30 and rest_after >= 30:
        ratio, adjusted = rest_after / rest_before, True
    b, a = round(before), round(after)
    n, p = a + b, ratio / (1 + ratio)
    out = {"expected": round(before * ratio, 1), "site_change_pct": round(100 * (ratio - 1)) if adjusted else None}
    if n < 20:
        return {**out, "verdict": "few"}
    low, high = S.binom_cdf(a, n, p), 1 - S.binom_cdf(a - 1, n, p)
    verdict = "up" if high < 0.025 else "down" if low < 0.025 else "same"
    return {**out, "verdict": verdict}


def totals(rows: list[dict], urls: set[str]) -> tuple[dict, dict]:
    mine, rest = ({"clicks": 0, "impressions": 0, "_p": 0.0} for _ in range(2))
    for r in rows:
        side = mine if S.norm_url(r.get("page") or "") in urls else rest
        side["clicks"] += r["clicks"]
        side["impressions"] += r["impressions"]
        side["_p"] += (r.get("position") or 0) * r["impressions"]
    for s in (mine, rest):
        pw = s.pop("_p")
        s["position"] = round(pw / s["impressions"], 1) if s["impressions"] and pw else None
    return mine, rest


def confounders(ch: dict, changes: list[dict], days: int, updates: list[dict] | None) -> list[str]:
    date = dt.date.fromisoformat(ch["date"])
    before, after = windows(date, days)
    urls = {S.norm_url(u) for u in ch["urls"]}
    out = [f"правка №{o['id']} на той же странице {o['date']} («{o['what']}»)" for o in changes
           if o["id"] != ch["id"] and urls & {S.norm_url(u) for u in o["urls"]}
           and before[0] <= dt.date.fromisoformat(o["date"]) <= after[1]]
    return out + [f"апдейт Google: {S.show_update(u)}" for u in S.overlapping(updates or [], (before[0], after[1]))]


def show_result(ch: dict, r: dict) -> str:
    pos = f", позиция {r['before'].get('position')} стало {r['after'].get('position')}" if r["before"].get("position") and r["after"].get("position") else ""
    site = f", остальной сайт за это время {r['site_change_pct']:+d}%" if r.get("site_change_pct") is not None else ", без поправки на сайт"
    L = [f"№{ch['id']} «{ch['what']}» ({ch['date']}): {VERDICTS[r['verdict']]}",
         f"  клики {round(r['before']['clicks'])} стало {round(r['after']['clicks'])}{pos}{site}",
         f"  дальше: {ADVICE[r['verdict']]}"]
    if r.get("confounders") and r["verdict"] != "few":
        L.append("  вывод осторожный, в эти же недели: " + "; ".join(r["confounders"]))
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["add", "list", "measure"])
    ap.add_argument("--log", default="seo-audit/changes.jsonl")
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--what")
    ap.add_argument("--why")
    ap.add_argument("--before")
    ap.add_argument("--after")
    ap.add_argument("--date")
    ap.add_argument("--window", type=int, default=28)
    ap.add_argument("--id", type=int)
    ap.add_argument("--site", help="ресурс Search Console")
    ap.add_argument("--google-creds", default="~/.config/seo-geo/google.json")
    ap.add_argument("--csv-before")
    ap.add_argument("--csv-after")
    ap.add_argument("--clicks", nargs=2, type=float, metavar=("ДО", "ПОСЛЕ"))
    ap.add_argument("--site-clicks", nargs=2, type=float, metavar=("ДО", "ПОСЛЕ"), help="клики всего сайта, вместе с этой страницей")
    a = ap.parse_args()
    today = dt.date.today()
    changes, results = load(a.log)

    if a.cmd == "add":
        if not a.url or not a.what:
            sys.exit("Нужны --url и --what")
        try:
            date = dt.date.fromisoformat(a.date) if a.date else today
        except ValueError:
            sys.exit("Дата в виде 2026-12-22")
        row = {"id": max((c["id"] for c in changes), default=0) + 1, "date": date.isoformat(), "urls": a.url, "what": a.what}
        row.update({k: getattr(a, k) for k in ("why", "before", "after") if getattr(a, k)})
        append(a.log, row)
        print(f"записано №{row['id']}, замер {ready_on(date, a.window):%d.%m.%Y} или позже")
        return
    if not changes:
        print(f"Журнал пуст: {a.log}")
        return
    if a.cmd == "list":
        for c in changes:
            due = ready_on(dt.date.fromisoformat(c["date"]), a.window)
            state = VERDICTS[results[c["id"]]["verdict"]] if c["id"] in results else "пора замерить" if due <= today else f"замер {due:%d.%m.%Y}"
            print(f"№{c['id']}  {c['date']}  {c['what']}  [{state}]\n     {', '.join(c['urls'][:3])}")
        return

    manual = bool(a.clicks or a.csv_before)
    todo = [c for c in changes if (c["id"] == a.id if a.id else c["id"] not in results or
                                      (results[c["id"]]["verdict"] == "few" and a.window > results[c["id"]].get("window", 28)))]
    if not todo:
        sys.exit("Такой записи нет" if a.id else "Все правки уже замерены")
    if manual and not a.id:
        sys.exit("С --clicks и --csv-before укажи --id")
    if bool(a.csv_before) != bool(a.csv_after):
        sys.exit("Нужны оба файла: --csv-before и --csv-after")
    try:
        token = None if manual else dashboard.google_token(a.google_creds)
        if not manual and not (a.site and token):
            sys.exit("Нужны --site и токен Google (references/apis.md) или числа из кабинета: --clicks, --csv-before и --csv-after")
        try:
            updates = S.google_updates()
        except (dashboard.ApiError, ValueError, KeyError) as exc:
            updates = None
            print(f"апдейты Google не проверены: {exc}", file=sys.stderr)
        for c in todo:
            date = dt.date.fromisoformat(c["date"])
            due = ready_on(date, a.window)
            if due > today:
                print(f"№{c['id']} «{c['what']}»: рано, замер {due:%d.%m.%Y}")
                continue
            before, after = windows(date, a.window)
            urls = {S.norm_url(u) for u in c["urls"]}
            if a.clicks:
                mb, ma = {"clicks": a.clicks[0]}, {"clicks": a.clicks[1]}
                rb, ra = (a.site_clicks[i] - a.clicks[i] for i in (0, 1)) if a.site_clicks else (None, None)
            else:
                tables = [S.read_table(a.csv_before), S.read_table(a.csv_after)] if manual else \
                    [S.gsc_rows(a.site, token, w, ["page"]) for w in (before, after)]
                (mb, restb), (ma, resta) = totals(tables[0], urls), totals(tables[1], urls)
                rb, ra = restb["clicks"], resta["clicks"]
            res = {"type": "result", "id": c["id"], "measured": today.isoformat(), "window": a.window, "before": mb, "after": ma,
                   **judge(mb["clicks"], ma["clicks"], rb, ra), "confounders": confounders(c, changes, a.window, updates)}
            append(a.log, res)
            print(show_result(c, res))
    except (dashboard.ApiError, ValueError, OSError) as exc:
        sys.exit(f"Ошибка: {exc}")


if __name__ == "__main__":
    main()
