#!/usr/bin/env python3
"""Growth from what the site already has: pages with shows but few clicks, pages that lost traffic, Google updates.

Usage:
  python3 -I growth.py ctr     --site sc-domain:site.ru [--days 90] [--brand "имя|name"] [--md seo-audit/ctr.md]
  python3 -I growth.py ctr     --csv queries.csv                    export from Search Console or Вебмастер, or typed by hand
  python3 -I growth.py decay   --site sc-domain:site.ru [--days 28] [--by page|query] [--yoy] [--md seo-audit/decay.md]
  python3 -I growth.py decay   --csv now.csv --csv-prev before.csv [--dates 2026-11-20..2026-12-17 --prev-dates 2026-10-23..2026-11-19]
  python3 -I growth.py decay   --csv compare.csv                    one file with both periods (compare export)
  python3 -I growth.py updates                                      Google ranking updates with real rollout dates

Источник: --engine google (Search Console, токен как у dashboard.py) или --engine yandex (Вебмастер, YANDEX_OAUTH_TOKEN, только запросы).
ctr compares a row with the other rows of the same site at the same positions, not with an average table from the internet.
Read-only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402
import _search as S  # noqa: E402
import dashboard  # noqa: E402

BUCKETS = ((1, 1, "1"), (2, 2, "2"), (3, 3, "3"), (4, 5, "4–5"), (6, 10, "6–10"), (11, 20, "11–20"))
MIN_PEERS, MIN_PEER_IMPR = 4, 200


def bucket(pos):
    if not pos:
        return None
    r = max(1, round(pos))
    return next((name for lo, hi, name in BUCKETS if lo <= r <= hi), None)


def label(r: dict) -> str:
    return " · ".join(x for x in (r.get("query"), r.get("page")) if x)


# ---------- few clicks for the position ----------
def low_ctr(rows: list[dict], min_impr: int, brand: str | None) -> dict:
    rx = re.compile(brand, re.I) if brand else None
    use = [r for r in rows if bucket(r.get("position")) and not (rx and rx.search(r.get("query") or ""))]
    peers = {}
    for r in use:
        p = peers.setdefault(bucket(r["position"]), {"n": 0, "clicks": 0, "impressions": 0})
        p["n"] += 1
        p["clicks"] += r["clicks"]
        p["impressions"] += r["impressions"]
    found, by_hand, compared = [], [], 0
    for r in use:
        if r["impressions"] < min_impr:
            continue
        b = bucket(r["position"])
        n, im, cl = peers[b]["n"] - 1, peers[b]["impressions"] - r["impressions"], peers[b]["clicks"] - r["clicks"]
        enough = n >= MIN_PEERS and im >= MIN_PEER_IMPR and cl > 0
        item = {**{k: r[k] for k in ("query", "page") if r.get(k)}, "position": round(r["position"], 1), "impressions": int(r["impressions"]),
                "clicks": int(r["clicks"]), "ctr": round(100 * r["clicks"] / r["impressions"], 1), "bucket": b}
        if enough:
            compared += 1
            usual = cl / im
            expected = usual * r["impressions"]
            if expected - r["clicks"] >= 3 and r["clicks"] < 0.6 * expected and S.poisson_cdf(int(r["clicks"]), expected) < 0.01:
                found.append({**item, "usual_ctr": round(100 * usual, 1), "lost_clicks": round(expected - r["clicks"])})
                continue
        if not enough and r["clicks"] == 0 and r["position"] <= 10:
            by_hand.append(item)
    found.sort(key=lambda x: -x["lost_clicks"])
    by_hand.sort(key=lambda x: -x["impressions"])
    return {"rows": len(rows), "compared": compared, "brand_excluded": len(rows) - len(use) if rx else 0, "low_ctr": found,
            "by_hand": by_hand[:15]}


# ---------- lost traffic ----------
WHY = {
    "gone": ("пропала из выдачи", "Проверить ответ страницы, noindex, canonical, редирект и статус в «Проверке URL»."),
    "position": ("потеряла позиции", "Сравнить со страницами из топа (compare_pages.py), обновить факты, цены и примеры, усилить внутренними ссылками."),
    "demand": ("показов меньше, позиция та же", "Проверить спрос: Google Trends или Wordstat, тот же месяц прошлого года (--yoy). Сезон правками не лечится."),
    "ctr": ("показы и позиция те же, кликов меньше", "Открыть выдачу: появились ответ ИИ, реклама, карты? Если нет — переписать title и description."),
    "mixed": ("всего понемногу", "Посмотреть запросы страницы: какие именно просели."),
}


def reason(r: dict) -> str:
    if r["impressions"] == 0:
        return "gone"
    pos, prev = r.get("position"), r.get("prev_position")
    shows = r["impressions"] / r["prev_impressions"] if r["prev_impressions"] else 1
    if pos and prev and pos - prev >= max(1.5, 0.25 * prev):
        return "position"
    if shows <= 0.75:
        return "demand"
    if shows >= 0.85 and pos and prev and pos - prev < 1:
        return "ctr"
    return "mixed"


def lost(cur: list[dict], prev: list[dict] | None, by: str, min_clicks: int) -> dict:
    """prev=None: rows already carry prev_* columns."""
    merged = {}

    def add(rows, side):
        for r in rows:
            name = r.get(by)
            if not name:
                continue
            key = S.norm_url(name) if by == "page" else name.lower()
            m = merged.setdefault(key, {by: name, "clicks": 0, "impressions": 0, "prev_clicks": 0, "prev_impressions": 0, "_pw": 0, "_ppw": 0})
            for k, w in ((("", "_pw"),) if side == "cur" else (("prev_", "_ppw"),) if side == "prev" else (("", "_pw"), ("prev_", "_ppw"))):
                src = "" if side == "prev" else k
                clicks, impr, pos = r.get(src + "clicks") or 0, r.get(src + "impressions") or 0, r.get(src + "position")
                m[k + "clicks"] += clicks
                m[k + "impressions"] += impr
                m[w] += (pos or 0) * impr
    if prev is None:
        add(cur, "both")
    else:
        add(cur, "cur")
        add(prev, "prev")
    total, ptotal = sum(m["clicks"] for m in merged.values()), sum(m["prev_clicks"] for m in merged.values())
    out = []
    for m in merged.values():
        m["position"] = round(m.pop("_pw") / m["impressions"], 1) if m["impressions"] else None
        m["prev_position"] = round(m.pop("_ppw") / m["prev_impressions"], 1) if m["prev_impressions"] else None
        c, p = int(m["clicks"]), int(m["prev_clicks"])
        if p < min_clicks or c > 0.75 * p or S.binom_cdf(c, c + p, 0.5) >= 0.01:
            continue
        rest, prest = total - c, ptotal - p
        worse = prest >= 10 and S.binom_cdf(c, c + p, rest / (rest + prest) if rest + prest else 0.5) < 0.01
        out.append({**m, "clicks": c, "prev_clicks": p, "impressions": int(m["impressions"]), "prev_impressions": int(m["prev_impressions"]),
                    "reason": reason(m), "worse_than_site": worse})
    out.sort(key=lambda x: x["clicks"] - x["prev_clicks"])
    return {"by": by, "rows": len(merged), "site_clicks": int(total), "site_prev_clicks": int(ptotal), "lost": out}


# ---------- output ----------
def cell(x) -> str:
    return "—" if x is None else str(x).replace("|", "/")


def md_ctr(d: dict, src: str) -> str:
    L = ["# Показы есть, кликов мало", "", f"Источник: {src}. Строк: {d['rows']}, хватило данных для сравнения: {d['compared']}."
         + (f" Брендовых запросов убрано: {d['brand_excluded']}." if d["brand_excluded"] else ""), ""]
    if d["low_ctr"]:
        L += ["Сравнение с другими запросами или страницами этого же сайта на тех же позициях.", "",
              "| Запрос или страница | Позиция | Показы | Клики | CTR | Обычно здесь | Недобор кликов |", "|---|---|---|---|---|---|---|"]
        L += [f"| {cell(label(r))} | {r['position']} | {r['impressions']} | {r['clicks']} | {r['ctr']}% | {r['usual_ctr']}% | {r['lost_clicks']} |"
              for r in d["low_ctr"][:30]]
    else:
        L.append("Явных провалов по кликам нет." if d["compared"] else "Данных мало: сравнить CTR не с чем. Возьми выгрузку запросов, а не страниц, и период 3 месяца, или вернись, когда накопятся показы.")
    if d["by_hand"]:
        L += ["", "## Ориентировочно: в топ-10, но ни одного клика", "", "Сравнить не с чем, это повод открыть выдачу, а не вывод.", "",
              "| Запрос или страница | Позиция | Показы |", "|---|---|---|"]
        L += [f"| {cell(label(r))} | {r['position']} | {r['impressions']} |" for r in d["by_hand"]]
    L += ["", "Перед правкой открой выдачу по запросу: ответ ИИ, реклама или карты забирают клики сами по себе. "
          "Правку запиши в журнал: changes.py add.", ""]
    return "\n".join(L)


def md_lost(d: dict, src: str, cur, prev, updates, upd_error) -> str:
    c, p = d["site_clicks"], d["site_prev_clicks"]
    diff = f"{100 * (c - p) / p:+.0f}%" if p else "сравнить не с чем"
    L = ["# Что просело", "", f"Источник: {src}. Сейчас: {S.show_range(cur)}. Раньше: {S.show_range(prev)}.", "",
         f"Клики всего сайта: раньше {p}, сейчас {c} ({diff}).", ""]
    if d["lost"]:
        L += ["| " + ("Страница" if d["by"] == "page" else "Запрос") + " | Клики | Показы | Позиция | Что случилось | Сильнее, чем весь сайт |", "|---|---|---|---|---|---|"]
        for r in d["lost"][:30]:
            L.append(f"| {cell(r[d['by']])} | {r['prev_clicks']} стало {r['clicks']} | {r['prev_impressions']} стало {r['impressions']} | "
                     f"{cell(r['prev_position'])} стало {cell(r['position'])} | {WHY[r['reason']][0]} | {'да' if r['worse_than_site'] else 'нет'} |")
        L += ["", "## Что делать", ""]
        L += [f"- **{WHY[k][0].capitalize()}.** {WHY[k][1]}" for k in WHY if any(r["reason"] == k for r in d["lost"])]
    else:
        L.append("Заметно просевших нет (или кликов слишком мало, чтобы отличить падение от случайности).")
    if updates is not None or upd_error:
        L += ["", "## Апдейты Google за эти периоды", ""]
        if upd_error:
            L.append(f"Не проверено: {upd_error}")
        elif cur is None:
            L.append("Не сопоставлено: нет дат периодов. Передай --dates и --prev-dates.")
        else:
            hit = S.overlapping(updates, (prev[0] if prev and (cur[0] - prev[1]).days < 32 else cur[0], cur[1]))
            L += [f"- {S.show_update(u)}" for u in hit] or ["Не было."]
            fresh = [u for u in hit if u["status"] == "идёт" or (u["end"] and (dt.date.today() - u["end"]).days < 7)]
            if fresh:
                L.append("- Выводы делать рано: Google советует подождать неделю после конца апдейта.")
            soon = [u for u in updates if u["status"] == "анонсирован"]
            L += [f"- Впереди: {S.show_update(u)}" for u in soon]
    return "\n".join(L + [""])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["ctr", "decay", "updates"])
    ap.add_argument("--site", help="ресурс Search Console (sc-domain:site.ru) или адрес в Вебмастере (https://site.ru)")
    ap.add_argument("--engine", default="google", choices=["google", "yandex"])
    ap.add_argument("--google-creds", default="~/.config/seo-geo/google.json")
    ap.add_argument("--csv")
    ap.add_argument("--csv-prev")
    ap.add_argument("--dates", help="период файла --csv: 2026-11-20..2026-12-17")
    ap.add_argument("--prev-dates", help="период файла --csv-prev")
    ap.add_argument("--days", type=int, help="длина периода; ctr 90, decay 28")
    ap.add_argument("--by", choices=["page", "query"], help="decay: страницы (по умолчанию) или запросы")
    ap.add_argument("--yoy", action="store_true", help="decay: сравнить с тем же временем год назад, а не с предыдущим периодом")
    ap.add_argument("--brand", help="регулярка с названием бренда: такие запросы в ctr не участвуют")
    ap.add_argument("--min-impr", type=int, default=50)
    ap.add_argument("--min-clicks", type=int, default=10, help="decay: сколько кликов было раньше, чтобы строку считать")
    ap.add_argument("--md")
    ap.add_argument("--out", help="JSON")
    a = ap.parse_args()
    try:
        if a.cmd == "updates":
            for u in S.google_updates():
                print("- " + S.show_update(u) + (f": {u['note']}" if u["status"] == "анонсирован" else ""))
            return
        cur = S.parse_range(a.dates) if a.dates else None
        prev = S.parse_range(a.prev_dates) if a.prev_dates else None
        by = a.by or ("query" if a.engine == "yandex" else "page")
        if a.csv:
            rows, before, src = S.read_table(a.csv), (S.read_table(a.csv_prev) if a.csv_prev else None), os.path.basename(a.csv)
            if not a.by:
                by = "page" if rows and rows[0].get("page") else "query"
        else:
            if not a.site:
                sys.exit("Нужен --site или --csv")
            if a.engine == "yandex" and a.cmd == "decay" and by == "page":
                sys.exit("Вебмастер отдаёт по API только запросы: --by query, а страницы — выгрузкой через --csv")
            days = a.days or (90 if a.cmd == "ctr" else 28)
            cur, prev = dashboard.periods(days, 3)
            if a.yoy:
                prev = tuple(d - dt.timedelta(days=364) for d in cur)  # 52 weeks: same weekdays
            token = dashboard.google_token(a.google_creds) if a.engine == "google" else dashboard.yandex_token("webmaster")
            if not token:
                sys.exit("Нет токена (references/apis.md). Без токена: выгрузи таблицу из кабинета и передай --csv "
                         "(references/cabinets-browser.md)")

            def load(period):
                if a.engine == "yandex":
                    return S.yandex_rows(a.site, token, period)
                return S.gsc_rows(a.site, token, period, ["query", "page"] if a.cmd == "ctr" else [by])
            rows, before = load(cur), (load(prev) if a.cmd == "decay" else None)
            src = "Search Console" if a.engine == "google" else "Вебмастер"
        if a.cmd == "ctr":
            if rows and not any(r.get("position") for r in rows):
                sys.exit("В таблице нет колонки с позицией, без неё CTR не сравнить")
            data = low_ctr(rows, a.min_impr, a.brand)
            text = md_ctr(data, f"{src}, {S.show_range(cur)}")
        else:
            if before is None and not any("prev_clicks" in r for r in rows):
                sys.exit("Нужен прошлый период: --csv-prev или выгрузка со сравнением")
            data = lost(rows, before, by, a.min_clicks)
            upd, err = None, None
            if a.engine == "google":
                try:
                    upd = S.google_updates()
                except (dashboard.ApiError, ValueError, KeyError) as exc:
                    err = str(exc)
            text = md_lost(data, src, cur, prev, upd, err)
    except (dashboard.ApiError, ValueError, OSError) as exc:
        sys.exit(f"Ошибка: {exc}")
    if a.out:
        _net.dump(data, a.out)
    if a.md:
        os.makedirs(os.path.dirname(os.path.abspath(a.md)), exist_ok=True)
        with open(a.md, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"сохранено: {a.md}", file=sys.stderr)
    else:
        print(text)


if __name__ == "__main__":
    main()
