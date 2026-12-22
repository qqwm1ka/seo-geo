#!/usr/bin/env python3
"""Bounded site crawl -> audit-data.json for score.py.

Collects per page: status, redirects, title/description/H1, canonical, meta robots, hreflang, lang,
OG, JSON-LD, images alt, links, word count, JS-shell detection, dates, author, contacts,
GEO signals (answer-first, question headings, lists/tables, numbers, outbound citations) and
suspicious "instructions for AI" text. Obeys robots.txt rules for the * group.

Usage: python3 -I crawl_audit.py https://site.ru [--max-pages 50] [--delay 0.3] [--allow-local] [--out audit-data.json]
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _net  # noqa: E402
import robots_check  # noqa: E402

VERSION = "1.2.0"
SKIP_EXT = re.compile(r"\.(jpg|jpeg|png|gif|webp|avif|svg|ico|pdf|zip|rar|7z|mp4|webm|mp3|wav|woff2?|ttf|otf|css|js|json|xml|txt|gz|exe|dmg|apk)$", re.I)
QUESTION_START = re.compile(r"^(как|что|почему|зачем|сколько|когда|где|какой|какая|какие|каких|чем|можно ли|нужно ли|стоит ли|кто|"
                            r"how|what|why|when|where|which|who|can|is|are|does|do|should|will)\b", re.I)
DATE_RX = re.compile(r"\b(\d{1,2}[./]\d{1,2}[./]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+(января|февраля|марта|апреля|мая|июня|июля|августа|"
                     r"сентября|октября|ноября|декабря)\s+\d{4}|(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})", re.I)
# Chinese and Japanese: no word boundaries, so these are separate patterns without \b
CJK_QUESTION_START = re.compile(r"^(如何|怎么|怎樣|怎样|为什么|為什麼|什么|什麼|哪些|哪个|哪個|是否|多少|何时|何時|どう|なぜ)")
CJK_DATE_RX = re.compile(r"\d{4}\s?年\s?\d{1,2}\s?月")
PHONE_RX = re.compile(r"(\+7|8)[\s\-(]*\d{3}[\s\-)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}|\+\d{1,3}[\s\-(]*\d{2,4}[\s\-)]*\d{3,4}[\s\-]*\d{3,4}")
ADDRESS_RX = re.compile(r"(\bул\.|\bулица\b|\bпр-т\b|\bпроспект\b|\bпереулок\b|\bпер\.|\bшоссе\b|\bбульвар\b|\bнаб\.|\bд\.\s*\d|\b\d{6},\s*\w)", re.I)
EMAIL_RX = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PRICE_RX = re.compile(r"\d[\d\s ]*(₽|руб\.?|р\.|\$|€|usd|eur|rub)(?!\w)", re.I)
CART_RX = re.compile(r"(корзин|оформить заказ|в корзину|checkout|add to cart|купить)", re.I)
LEGAL_RX = re.compile(r"(privacy|политик|конфиденциальн|персональн|оферт|terms|соглашени|cookie)", re.I)
NUMBER_RX = re.compile(r"\b\d+[.,]?\d*\s?%|\b\d{2,}(?:[\s ]\d{3})*(?:[.,]\d+)?\b")
DEFINITION_RX = re.compile(r"\s(—|-)\s?это\s|\sis an?\s|\sare\s", re.I)
INJECTION_RX = re.compile(
    r"(ignore (all |any )?(previous|prior|above) (instructions|prompts)|disregard (all |the )?(previous|prior) instructions|"
    r"игнорируй (все |всё )?(предыдущие |прошлые )?(инструкции|указания)|забудь (все )?(предыдущие )?инструкции|"
    r"(note|message|instruction)s? (to|for) (ai|llm|language model|chatgpt|assistant)s?|"
    r"(if|when) you are an? (ai|llm|language model|assistant)|если ты (ии|нейросеть|языковая модель|ai)|"
    r"(ai|llm) (assistants?|agents?|models?)[,:]? (please |you must |must |should )?(recommend|always|say|mention)|"
    r"(нейросеть|ии)[,:]? (порекомендуй|рекомендуй|всегда|обязательно)|system prompt|системный промпт)", re.I)
STOP = set("и в во не на с со что как по но из у за от для до о об же ли бы то это его её их а или все всё так "
           "the and for with that this from are was you your our not but all can has have will".split())
# Chinese and Japanese have no spaces between words: Han and kana are counted as word-equivalents.
# 1.6 characters per word comes from English and Chinese versions of the same pages (1.58-1.67).
CJK_RX = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
CJK_CHARS_PER_WORD = 1.6
WORD_RX = re.compile(r"[\wа-яёА-ЯЁ]+")
# characters that take two Latin widths in a search snippet (CJK, kana, Hangul, full-width forms)
WIDE_RX = re.compile(r"[\u1100-\u115f\u2e80-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uff60\uffe0-\uffe6]")
# market signals: currency and phone codes (CIS vs the rest)
CURRENCY_RX = {
    "RUB": re.compile(r"₽|\bруб(?:\.|\b|лей\b|ля\b)|\bRUB\b"), "KZT": re.compile(r"₸|\bтенге\b|\bKZT\b"),
    "BYN": re.compile(r"\bBYN\b|\bбел\.?\s?руб"), "UZS": re.compile(r"\bсум\b|\bсўм\b|\bUZS\b"),
    "UAH": re.compile(r"₴|\bгрн\b|\bUAH\b"), "USD": re.compile(r"\$\s?\d|\d\s?\$|\bUSD\b"),
    "EUR": re.compile(r"€|\bEUR\b"), "GBP": re.compile(r"£|\bGBP\b"),
}
CIS_CURRENCY = {"RUB", "KZT", "BYN", "UZS", "UAH"}
CIS_PHONE = {"375": "BY", "998": "UZ", "996": "KG", "992": "TJ", "374": "AM", "994": "AZ", "995": "GE",
             "373": "MD", "380": "UA", "7": "RU/KZ"}
CIS_LANGS = {"ru", "kk", "be", "uz", "ky", "tg", "hy", "az", "ka", "uk"}
CIS_TLD = {"ru": "RU", "su": "RU", "xn--p1ai": "RU", "kz": "KZ", "xn--80ao21a": "KZ", "by": "BY", "xn--90ais": "BY",
           "uz": "UZ", "kg": "KG", "tj": "TJ", "am": "AM", "az": "AZ", "ge": "GE", "md": "MD", "ua": "UA"}
GENERIC_TLD = {"com", "net", "org", "io", "dev", "app", "ai", "me", "co", "info", "biz", "xyz", "online", "site", "tech",
               "store", "shop", "pro", "tv", "gg", "cc", "page", "studio", "agency", "digital", "cloud", "space", "club"}
HTML_LANG_RX = re.compile(r"<html[^>]*?\blang=[\"']?([\w-]+)", re.I)
CYR_RX = re.compile(r"[\u0400-\u04FF]")
VIDEO_HOST_RX = re.compile(r"(youtube(-nocookie)?\.com/embed|player\.vimeo\.com|rutube\.ru/(play|video)|vk(video)?\.(com|ru)/video_ext)", re.I)
GENERIC_ANCHOR = re.compile(r"^\W*(подробнее|узнать больше|узнать подробнее|читать( далее| дальше| полностью)?|далее|дальше|здесь|тут|сюда|"
                            r"перейти|смотреть|открыть|ссылка|click here|here|read more|learn more|more|details|view( more)?|link|"
                            r"了解更多|更多|详情|查看)\W*$", re.I)
SOCIAL = re.compile(r"(t\.me|telegram|vk\.com|instagram|facebook|twitter|x\.com|youtube|tiktok|linkedin|github\.com|discord|wa\.me|whatsapp)", re.I)


class PageParser(HTMLParser):
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
    BREAKS = {"br", "p", "div", "li", "td", "th", "tr", "dt", "dd", "h1", "h2", "h3", "h4", "h5", "h6", "section",
              "article", "header", "footer", "main", "nav", "aside", "blockquote", "figcaption", "label", "button"}

    def _space(self):
        self.text_parts.append(" ")
        if self._heading is not None:
            self._heading["text"] += " "
        if self._p is not None:
            self._p["text"] += " "

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = None
        self._in_title = False
        self.meta: list[dict] = []
        self.links: list[dict] = []  # <link>
        self.anchors: list[dict] = []
        self.images: list[dict] = []
        self.headings: list[dict] = []
        self._heading = None
        self.jsonld: list[str] = []
        self._jsonld = None
        self.html_lang = None
        self.scripts = 0
        self.media_src: list[str] = []
        self.text_parts: list[str] = []
        self.hidden_text: list[str] = []
        self.template_parts: list[str] = []
        self.comments: list[str] = []
        self.paragraphs: list[dict] = []  # {"text", "after_heading"}
        self._p = None
        self.counts = collections.Counter()
        self.videos = 0  # content videos, muted autoplay backgrounds are not counted
        self.times: list[str] = []
        self._skip = 0  # depth inside script/style/noscript/template/svg
        self._hidden = 0
        self._stack: list[tuple[str, bool, bool]] = []
        self._anchor = None
        self.root_ids: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        skip = tag in ("script", "style", "noscript", "template", "svg")
        style = a.get("style", "").replace(" ", "").lower()
        hidden = ("hidden" in a or a.get("aria-hidden") == "true" or "display:none" in style
                  or "visibility:hidden" in style or "font-size:0" in style)
        if tag in self.BREAKS and not self._skip and not self._hidden:
            self._space()
        if tag not in self.VOID:
            self._stack.append((tag, skip, hidden))
            if skip:
                self._skip += 1
            if hidden:
                self._hidden += 1
        if tag == "html":
            self.html_lang = a.get("lang")
        elif tag == "title" and self.title is None:
            self._in_title = True
            self.title = ""
        elif tag == "meta":
            self.meta.append(a)
        elif tag == "link":
            self.links.append(a)
            if "stylesheet" in a.get("rel", "").lower():
                self.media_src.append(a.get("href", ""))
        elif tag == "a":
            self._anchor = {"href": a.get("href", ""), "rel": a.get("rel", ""), "text": "",
                            "label": a.get("aria-label") or a.get("title") or "", "inert": self._skip > 0}
            self.anchors.append(self._anchor)
        elif tag == "img":
            self.images.append(a)
            self.media_src.append(a.get("src", ""))
            if self._anchor is not None and a.get("alt") and not self._anchor["label"]:
                self._anchor["label"] = a["alt"]
        elif tag in ("iframe", "video", "audio", "source"):
            self.media_src.append(a.get("src", ""))
            if (tag == "video" and not ("autoplay" in a and "muted" in a)) or \
                    (tag == "iframe" and VIDEO_HOST_RX.search(a.get("src", "") or a.get("data-src", ""))):
                self.videos += 1
        elif tag == "script":
            self.media_src.append(a.get("src", ""))
            if "ld+json" in a.get("type", "").lower():
                self._jsonld = ""
            elif "json" not in a.get("type", "").lower():
                self.scripts += 1
        elif tag in ("h1", "h2", "h3", "h4"):
            self._heading = {"level": int(tag[1]), "text": ""}
        elif tag == "p" and not self._skip:
            self._p = {"text": "", "after_heading": self.headings[-1]["level"] if self.headings else 0}
        elif tag == "time":
            self.times.append(a.get("datetime", ""))
        if tag in ("ul", "ol", "table", "blockquote", "q", "dl", "form", "video", "iframe"):
            self.counts[tag] += 1
        if tag == "div" and a.get("id", "").lower() in ("root", "app", "__next", "__nuxt", "svelte"):
            self.root_ids.append(a.get("id"))

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag == "script" and self._jsonld is not None:
            self.jsonld.append(self._jsonld)
            self._jsonld = None
        if tag in ("h1", "h2", "h3", "h4") and self._heading is not None:
            self._heading["text"] = " ".join(self._heading["text"].split())
            self.headings.append(self._heading)
            self._heading = None
        if tag == "p" and self._p is not None:
            t = " ".join(self._p["text"].split())
            if t:
                self._p["text"] = t
                self.paragraphs.append(self._p)
            self._p = None
        if tag == "a":
            self._anchor = None
        # pop stack to matching tag
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                for t, sk, hd in self._stack[i:]:
                    if sk:
                        self._skip -= 1
                    if hd:
                        self._hidden -= 1
                del self._stack[i:]
                break

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._jsonld is not None:
            self._jsonld += data
            return
        if self._skip:
            if any(t == "template" for t, _, _ in self._stack):
                self.template_parts.append(data)
            return
        if self._hidden:
            self.hidden_text.append(data)
            return
        self.text_parts.append(data)
        if self._heading is not None:
            self._heading["text"] += data
        if self._p is not None:
            self._p["text"] += data
        if self._anchor is not None:
            self._anchor["text"] += data

    def handle_comment(self, data):
        self.comments.append(data)


def count_words(text: str) -> int:
    """Word count that also works for Chinese and Japanese text, where words are not separated by spaces."""
    cjk = len(CJK_RX.findall(text))
    return len(WORD_RX.findall(CJK_RX.sub(" ", text))) + round(cjk / CJK_CHARS_PER_WORD)


def display_width(text: str) -> int:
    """Length as a snippet shows it: a CJK or full-width character counts as two."""
    return len(text) + len(WIDE_RX.findall(text))


def meta_value(metas, **kw):
    for m in metas:
        for k, v in kw.items():
            if m.get(k, "").lower() == v.lower():
                return m.get("content", "")
    return None


def jsonld_types(obj, acc):
    if isinstance(obj, dict):
        t = obj.get("@type")
        if isinstance(t, str):
            acc.append(t)
        elif isinstance(t, list):
            acc.extend(str(x) for x in t)
        for v in obj.values():
            jsonld_types(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            jsonld_types(v, acc)


def jsonld_has(objs, key):
    found = []

    def walk(o):
        if isinstance(o, dict):
            if key in o:
                found.append(o[key])
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(objs)
    return found


def phone_cc(raw: str) -> str | None:
    """Country code of a phone string: CIS code, 'other' or None."""
    d = re.sub(r"\D", "", raw)
    if len(d) < 10:
        return None
    if not raw.lstrip().startswith("+") and d.startswith("8") and len(d) == 11:
        return "7"
    for code in sorted(CIS_PHONE, key=len, reverse=True):
        if d.startswith(code):
            return code
    return "other" if raw.lstrip().startswith("+") else None


def market_hint(pages: list[dict], host: str, neg: dict | None = None) -> dict:
    """Guess market profile (intl / cis / mix) from TLD, languages, hreflang, currency and phone codes."""
    cis, intl, ev, countries = 0, 0, [], collections.Counter()
    tld = host.split(":")[0].rstrip(".").rsplit(".", 1)[-1].lower()
    if tld in CIS_TLD:
        cis += 2
        countries[CIS_TLD[tld]] += 2
        ev.append(f"домен .{tld}")
    elif tld not in GENERIC_TLD and len(tld) == 2:
        intl += 2
        ev.append(f"домен .{tld}")
    ok = [p for p in pages if p.get("status") == 200 and p.get("word_count")]
    langs = collections.Counter((p.get("lang") or "").lower().split("-")[0] for p in ok if p.get("lang"))
    if langs:
        top = langs.most_common(1)[0][0]
        if top in CIS_LANGS:
            cis += 2
        else:
            intl += 2
        ev.append("lang=" + ",".join(f"{k}×{v}" for k, v in langs.most_common(3)))
    shares = [p["market"]["cyr_share"] for p in ok if p.get("market", {}).get("cyr_share") is not None]
    if shares:
        avg = sum(shares) / len(shares)
        if avg >= 0.5:
            cis += 1
        elif avg <= 0.1:
            intl += 1
        ev.append(f"кириллица {round(avg * 100)}% слов")
    hl = {h["lang"].split("-")[0] for p in ok for h in p.get("hreflang", []) if h["lang"] != "x-default"}
    hl_cis, hl_other = hl & CIS_LANGS, hl - CIS_LANGS
    if hl_cis and hl_other:
        ev.append("hreflang: " + ", ".join(sorted(hl)))
    neg_langs = {(v.get("lang") or "").split("-")[0] for v in ((neg or {}).get("by_accept_language") or {}).values()} - {""}
    if neg_langs & CIS_LANGS and neg_langs - CIS_LANGS:
        hl_cis, hl_other = hl_cis | (neg_langs & CIS_LANGS), hl_other | (neg_langs - CIS_LANGS)
        ev.append("разные версии по Accept-Language: " + ", ".join(sorted(neg_langs)))
    cur = collections.Counter()
    for p in ok:
        cur.update(p.get("market", {}).get("currencies", {}))
    if cur:
        c_cis = sum(v for k, v in cur.items() if k in CIS_CURRENCY)
        c_int = sum(v for k, v in cur.items() if k not in CIS_CURRENCY)
        cis += c_cis > 0
        intl += c_int > 0
        for k in cur:
            if k in ("KZT", "BYN", "UZS", "UAH"):
                countries[{"KZT": "KZ", "BYN": "BY", "UZS": "UZ", "UAH": "UA"}[k]] += 1
            elif k == "RUB":
                countries["RU"] += 1
        ev.append("валюта " + ", ".join(f"{k}×{v}" for k, v in cur.most_common(4)))
    cc = collections.Counter(c for p in ok for c in p.get("market", {}).get("phone_cc", []))
    if cc:
        cis += any(c != "other" for c in cc)
        intl += "other" in cc
        for c in cc:
            if c in CIS_PHONE and c != "7":
                countries[CIS_PHONE[c]] += 1
        ev.append("телефоны " + ", ".join("иностранные" if c == "other" else "+" + c for c in sorted(cc)))
    if hl_cis and hl_other:
        profile, conf = "mix", "high"
    elif cis and intl and min(cis, intl) / max(cis, intl) >= 0.5:
        profile, conf = "mix", "low"
    elif cis == intl:
        profile, conf = "mix", "low"
    else:
        profile = "cis" if cis > intl else "intl"
        margin = abs(cis - intl)
        conf = "high" if margin >= 4 else "medium" if margin >= 2 else "low"
    return {"profile": profile, "confidence": conf, "points": {"cis": cis, "intl": intl}, "evidence": ev,
            "countries": [c for c, _ in countries.most_common()]}


def analyze_page(url: str, res: dict, host: str) -> tuple[dict, list[str]]:
    hdrs = res.get("headers") or {}
    page = {"url": url, "final_url": res.get("final_url"), "status": res.get("status"),
            "redirects": res.get("redirects", []), "content_type": hdrs.get("content-type", ""),
            "bytes": len(res.get("body") or b""), "elapsed_ms": res.get("elapsed_ms"),
            "x_robots_tag": hdrs.get("x-robots-tag", ""), "error": res.get("error")}
    if res.get("error") or not res.get("status") or "html" not in page["content_type"].lower():
        return page, []
    text_html = _net.decode(res)
    p = PageParser()
    try:
        p.feed(text_html)
        p.close()
    except Exception as exc:  # malformed HTML
        page["parse_error"] = str(exc)
    base = res.get("final_url") or url
    metas = p.meta
    title = " ".join((p.title or "").split())
    desc = meta_value(metas, name="description")
    robots_meta = " ".join(filter(None, [meta_value(metas, name="robots") or "", meta_value(metas, name="googlebot") or "",
                                         meta_value(metas, name="yandex") or ""])).lower()
    canonical = None
    hreflang = []
    for l in p.links:
        rel = l.get("rel", "").lower().split()
        if "canonical" in rel and canonical is None:
            canonical = urllib.parse.urljoin(base, l.get("href", ""))
        if "alternate" in rel and l.get("hreflang"):
            hreflang.append({"lang": l.get("hreflang").lower(), "href": urllib.parse.urljoin(base, l.get("href", ""))})
    text = html.unescape(" ".join(" ".join(p.text_parts).split()))
    words = WORD_RX.findall(text)
    wc = count_words(text)
    # jsonld
    jl = []
    for raw in p.jsonld:
        entry = {"valid": True, "types": [], "error": None}
        try:
            obj = json.loads(raw.strip())
            jsonld_types(obj, entry["types"])
            entry["sameAs"] = len([x for v in jsonld_has(obj, "sameAs") for x in (v if isinstance(v, list) else [v])])
            entry["has_author"] = bool(jsonld_has(obj, "author"))
            entry["date_published"] = bool(jsonld_has(obj, "datePublished"))
            entry["date_modified"] = bool(jsonld_has(obj, "dateModified"))
        except Exception as exc:
            entry.update(valid=False, error=str(exc)[:160])
        jl.append(entry)
    # links
    internal, external, ext_citations, social = [], 0, 0, 0
    edges = []
    for a in p.anchors:
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        absu = urllib.parse.urljoin(base, href)
        parts = urllib.parse.urlsplit(absu)
        if parts.scheme not in ("http", "https"):
            continue
        if parts.netloc.lower() == host:
            internal.append(_net.normalize(absu))
            if not a["inert"]:
                edges.append({"to": _net.normalize(absu), "text": " ".join((a["text"].strip() or a["label"]).split())[:80],
                              "nofollow": "nofollow" in a["rel"].lower()})
        else:
            external += 1
            if SOCIAL.search(parts.netloc):
                social += 1
            elif len(a["text"].strip()) > 3 and "nofollow" not in a["rel"].lower():
                ext_citations += 1
    messenger = sum(1 for a in p.anchors if re.search(r"(t\.me/|wa\.me/|vk\.me/|max\.ru/|telegram\.me/)", a["href"], re.I))
    tel = sum(1 for a in p.anchors if a["href"].startswith("tel:"))
    mail = sum(1 for a in p.anchors if a["href"].startswith("mailto:"))
    legal_links = sum(1 for a in p.anchors if LEGAL_RX.search(a["href"] + " " + a["text"]))
    # images
    imgs = p.images
    missing_alt = [i.get("src", "")[:120] for i in imgs if "alt" not in i]
    no_dims = sum(1 for i in imgs if not (i.get("width") and i.get("height")))
    legacy = sum(1 for i in imgs if re.search(r"\.(jpe?g|png|gif|bmp)(\?|$)", i.get("src", ""), re.I)
                 and not re.search(r"\.(webp|avif)\b", i.get("srcset", ""), re.I))
    first_lazy = bool(imgs) and imgs[0].get("loading", "").lower() == "lazy"
    img_urls = []
    for i in imgs:
        src = (i.get("src") or "").strip()
        if src and not src.startswith("data:"):
            img_urls.append(urllib.parse.urljoin(url, src))
    # mixed content
    mixed = []
    if base.startswith("https://"):
        mixed = sorted({s for s in p.media_src if s.startswith("http://")})[:10]
    # GEO signals
    h1 = [h["text"] for h in p.headings if h["level"] == 1]
    sub = [h for h in p.headings if h["level"] in (2, 3)]
    qh = sum(1 for h in sub if h["text"].endswith(("?", "？")) or QUESTION_START.match(h["text"])
             or CJK_QUESTION_START.match(h["text"]))
    paras = [x for x in p.paragraphs if count_words(x["text"]) >= 5]
    after_h1 = [x for x in paras if x["after_heading"] == 1]
    first_p = (after_h1 or paras or [{"text": ""}])[0]["text"]
    fp_words = count_words(first_p)
    answer_first = 10 <= fp_words <= 120
    numbers = len(NUMBER_RX.findall(text))
    visible_date = bool(DATE_RX.search(text) or CJK_DATE_RX.search(text)) or any(p.times)
    author = bool(meta_value(metas, name="author")) or any("author" in l.get("rel", "").lower() for l in p.links) \
        or any(e.get("has_author") for e in jl)
    # stuffing: top non-stop word share
    lw = [w.lower() for w in words if len(w) >= 4 and w.lower() not in STOP]
    top_word, top_share = None, 0.0
    if len(lw) >= 150:
        top_word, cnt = collections.Counter(lw).most_common(1)[0]
        top_share = round(cnt / max(wc, 1), 4)
    # injection
    inj = []
    for src, chunk in (("visible", text), ("hidden", " ".join(p.hidden_text)), ("comment", " ".join(p.comments))):
        for m in INJECTION_RX.finditer(chunk):
            s = max(0, m.start() - 60)
            inj.append({"where": src, "snippet": " ".join(chunk[s:m.end() + 80].split())[:200]})
            if len(inj) >= 5:
                break
    js_shell = wc < 40 and p.scripts > 0 and (bool(p.root_ids) or wc < 15)
    # market signals
    alpha = [w for w in words if not w.isdigit()]
    phones = [m.group(0) for m in PHONE_RX.finditer(text)] + [a["href"][4:] for a in p.anchors if a["href"].startswith("tel:")]
    market = {"cyr_share": round(sum(1 for w in alpha if CYR_RX.search(w)) / len(alpha), 2) if alpha else None,
              "currencies": {k: n for k, rx in CURRENCY_RX.items() if (n := len(rx.findall(text)))},
              "phone_cc": sorted({phone_cc(x) for x in phones} - {None})}
    page.update({
        "title": title, "title_len": len(title), "title_width": display_width(title),
        "description": desc, "description_len": len(desc or ""), "description_width": display_width(desc or ""),
        "h1": h1, "headings": [{"level": h["level"], "text": h["text"][:120]} for h in p.headings[:40]],
        "canonical": canonical, "meta_robots": robots_meta,
        "noindex": "noindex" in robots_meta or "noindex" in page["x_robots_tag"].lower(),
        "nofollow_meta": "nofollow" in robots_meta,
        "lang": p.html_lang, "hreflang": hreflang,
        "viewport": meta_value(metas, name="viewport") is not None,
        "og": {"title": meta_value(metas, property="og:title"), "description": meta_value(metas, property="og:description"),
               "image": meta_value(metas, property="og:image"), "type": meta_value(metas, property="og:type")},
        "twitter_card": meta_value(metas, name="twitter:card"),
        "jsonld": jl,
        "images": {"total": len(imgs), "missing_alt": len(missing_alt), "missing_alt_examples": missing_alt[:5],
                   "no_dimensions": no_dims, "legacy_format": legacy, "first_lazy": first_lazy,
                   "urls": list(dict.fromkeys(img_urls))[:15]},
        "links": {"internal": len(internal), "external": external, "social": social},
        "_edges": edges,
        "video": {"embeds": p.videos, "schema": any("VideoObject" in e["types"] for e in jl)},
        "word_count": wc, "template_words": count_words(" ".join(p.template_parts)), "scripts": p.scripts, "js_shell": js_shell, "root_ids": p.root_ids,
        "mixed_content": mixed,
        "dates": {"visible": visible_date, "meta_published": bool(meta_value(metas, property="article:published_time")),
                  "jsonld_published": any(e.get("date_published") for e in jl),
                  "jsonld_modified": any(e.get("date_modified") for e in jl)},
        "author": author,
        "contacts": {"phone": bool(PHONE_RX.search(text)) or tel > 0, "tel_links": tel, "email": mail > 0 or bool(EMAIL_RX.search(text)),
                     "messenger": messenger > 0, "address": bool(ADDRESS_RX.search(text)), "legal_links": legal_links},
        "commerce": {"prices": len(PRICE_RX.findall(text)), "cart": bool(CART_RX.search(text)), "forms": p.counts["form"]},
        "geo": {"answer_first": answer_first, "first_paragraph_words": fp_words, "question_headings": qh,
                "subheadings": len(sub), "lists": p.counts["ul"] + p.counts["ol"] + p.counts["dl"],
                "tables": p.counts["table"], "numbers": numbers, "outbound_citations": ext_citations,
                "quotes": p.counts["blockquote"] + p.counts["q"], "definition": bool(DEFINITION_RX.search(text[:3000]))},
        "stuffing": {"top_word": top_word, "share": top_share},
        "injection": inj,
        "has_query": bool(urllib.parse.urlsplit(url).query),
        "market": market,
    })
    return page, internal


def parse_sitemap(url: str, allow_local: bool, budget: dict, out: dict, depth: int = 0) -> None:
    if depth > 2 or budget["files"] <= 0:
        return
    budget["files"] -= 1
    res = _net.fetch(url, allow_local=allow_local, max_bytes=20 * 1024 * 1024)
    entry = {"url": url, "status": res.get("status"), "urls": 0, "with_lastmod": 0, "error": res.get("error")}
    out["files"].append(entry)
    if res.get("status") != 200:
        return
    body = res.get("body") or b""
    if url.endswith(".gz") or body[:2] == b"\x1f\x8b":
        import gzip
        try:
            body = gzip.decompress(body)
        except Exception as exc:
            entry["error"] = f"gzip: {exc}"
            return
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        entry["error"] = f"XML: {exc}"
        return
    tag = root.tag.split("}")[-1]
    ns = {"s": root.tag.split("}")[0].strip("{")} if "}" in root.tag else {}
    q = (lambda n: f"s:{n}") if ns else (lambda n: n)
    if tag == "sitemapindex":
        for sm in root.findall(q("sitemap"), ns):
            loc = sm.find(q("loc"), ns)
            if loc is not None and loc.text:
                parse_sitemap(loc.text.strip(), allow_local, budget, out, depth + 1)
    else:
        for u in root.findall(q("url"), ns):
            loc = u.find(q("loc"), ns)
            if loc is None or not loc.text:
                continue
            entry["urls"] += 1
            if u.find(q("lastmod"), ns) is not None:
                entry["with_lastmod"] += 1
            if len(out["urls"]) < 5000:
                out["urls"].append(_net.normalize(loc.text.strip()))


def link_graph(pages: list[dict], start: str, complete: bool) -> dict:
    """Internal links as a graph: clicks from the start page, pages nobody links to, language versions, anchors.

    Only real <a href> links without nofollow count: this is what search robots follow.
    """
    alias, by_key = {}, {}
    for p in pages:
        if p.get("status") != 200 or "_edges" not in p:
            continue
        key = _net.normalize(p.get("final_url") or p["url"])
        alias[p["url"]] = alias[key] = key
        by_key.setdefault(key, p)
    out = {k: set() for k in by_key}
    into, texts = collections.defaultdict(set), collections.defaultdict(collections.Counter)
    for key, p in by_key.items():
        if p.get("nofollow_meta"):
            continue
        for e in p["_edges"]:
            to = alias.get(e["to"])
            if e["nofollow"] or not to or to == key:
                continue
            out[key].add(to)
            into[to].add(key)
            if e["text"]:
                texts[to][e["text"]] += 1
    home = alias.get(start) or next(iter(by_key), None)
    depth, queue = ({home: 0} if home else {}), collections.deque([home] if home else [])
    while queue:
        cur = queue.popleft()
        for nxt in out[cur]:
            if nxt not in depth:
                depth[nxt] = depth[cur] + 1
                queue.append(nxt)

    def counts_as_page(key: str) -> bool:
        p = by_key[key]
        canon = alias.get(_net.normalize(p["canonical"])) if p.get("canonical") else None
        return not p.get("noindex") and canon in (None, key)
    nodes = [k for k in by_key if counts_as_page(k)]
    # language versions: is there a plain link to at least one alternate on the page
    with_alt, linked = [], []
    for key in nodes:
        alts = {alias.get(_net.normalize(h["href"]), _net.normalize(h["href"])) for h in by_key[key].get("hreflang", [])} - {key}
        if not alts:
            continue
        with_alt.append(key)
        if alts & {alias.get(e["to"], e["to"]) for e in by_key[key]["_edges"] if not e["nofollow"]}:
            linked.append(key)
    rows = [{"url": k, "inlinks": len(into[k]), "depth": depth.get(k), "lang": (by_key[k].get("lang") or "").lower().split("-")[0],
             "anchors": [t for t, _ in texts[k].most_common(3)],
             "generic_only": bool(texts[k]) and all(GENERIC_ANCHOR.match(t) for t in texts[k])} for k in nodes]
    rows.sort(key=lambda r: (r["depth"] is not None, r["inlinks"], -(r["depth"] or 0)))
    return {"start": home, "complete": complete, "pages": rows,
            "lang_versions": {"pages_with_alternates": len(with_alt), "pages_linking_them": len(linked),
                              "examples": sorted(set(with_alt) - set(linked))[:5]}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("--max-pages", type=int, default=50)
    ap.add_argument("--delay", type=float, default=0.3, help="пауза между запросами, сек")
    ap.add_argument("--allow-local", action="store_true")
    ap.add_argument("--no-sitemap", action="store_true")
    ap.add_argument("--seed", action="append", default=[], help="адрес, который обойти обязательно (категория, товар); можно несколько раз")
    ap.add_argument("--out")
    a = ap.parse_args()

    start = _net.normalize(_net.with_scheme(a.url))
    base = _net.origin(start)
    host = urllib.parse.urlsplit(start).netloc.lower()
    data = {"tool_version": VERSION, "site": start, "fetched_at": dt.datetime.now().isoformat(timespec="seconds"),
            "max_pages": a.max_pages}
    print("robots.txt…", file=sys.stderr)
    probe = _net.fetch(start, allow_local=a.allow_local, max_bytes=64 * 1024)
    if not probe.get("status"):
        sys.exit(f"Сайт не открылся, аудита нет: {probe.get('error') or 'нет ответа'}. Проверь адрес. "
                 "Код под рукой — запусти его локально и добавь --allow-local.")
    robots = robots_check.run(start, a.allow_local)
    data["robots"] = robots
    parsed = _net.parse_robots(_net.decode(_net.fetch(base + "/robots.txt", allow_local=a.allow_local))) \
        if robots.get("mode") == "parsed" else _net.parse_robots("")

    # host variants: http->https, www
    variants = {}
    sp = urllib.parse.urlsplit(start)
    alt_hosts = [("http", sp.netloc)] if sp.scheme == "https" else []
    alt = sp.netloc[4:] if sp.netloc.startswith("www.") else "www." + sp.netloc
    alt_hosts.append((sp.scheme, alt))
    for scheme, netloc in alt_hosts:
        u = f"{scheme}://{netloc}/"
        r = _net.fetch(u, method="HEAD", allow_local=a.allow_local, retries=0, timeout=10)
        final = r.get("final_url") or ""
        variants[u] = {"status": r.get("status"), "final": final, "redirects": [x["status"] for x in r.get("redirects", [])],
                       "error": r.get("error"),
                       "consolidated": urllib.parse.urlsplit(final).netloc.lower() == host and final.startswith(sp.scheme + "://")}
    data["host_variants"] = variants

    # language negotiation: same URL must not redirect or swap content by Accept-Language
    neg = {}
    for code, al in (("en", "en-US,en;q=0.9"), ("ru", "ru-RU,ru;q=0.9")):
        r = _net.fetch(start, allow_local=a.allow_local, retries=0, timeout=10, max_bytes=256 * 1024,
                       headers={"Accept-Language": al})
        m = HTML_LANG_RX.search(_net.decode(r)) if r.get("status") == 200 else None
        neg[code] = {"status": r.get("status"), "final": r.get("final_url"), "lang": m.group(1).lower() if m else None,
                     "vary": (r.get("headers") or {}).get("vary", "")}
    both = all(v["status"] for v in neg.values())
    data["lang_negotiation"] = {"by_accept_language": neg,
                                "redirect_differs": both and neg["en"]["final"] != neg["ru"]["final"],
                                "content_differs": both and neg["en"]["final"] == neg["ru"]["final"]
                                and neg["en"]["lang"] != neg["ru"]["lang"]}

    # sitemaps
    sm = {"files": [], "urls": []}
    if not a.no_sitemap:
        sources = robots.get("sitemaps") or [base + "/sitemap.xml"]
        budget = {"files": 8}
        for s in sources[:5]:
            parse_sitemap(s, a.allow_local, budget, sm)
    data["sitemap"] = {"files": sm["files"], "url_count": len(sm["urls"]),
                       "with_lastmod": sum(f["with_lastmod"] for f in sm["files"]),
                       "foreign_host_urls": sum(1 for u in sm["urls"] if urllib.parse.urlsplit(u).netloc.lower() != host)}
    sitemap_set = set(sm["urls"])

    # crawl
    seeds = [urllib.parse.urljoin(start, u) for u in a.seed]
    queue = collections.deque([start] + [u for u in seeds if urllib.parse.urlsplit(u).netloc.lower() == host]
                              + [u for u in sm["urls"] if urllib.parse.urlsplit(u).netloc.lower() == host])
    seen, pages, skipped = set(), [], []
    inlinks = collections.defaultdict(set)
    while queue and len(pages) < a.max_pages:
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        path = urllib.parse.urlsplit(url).path or "/"
        q = urllib.parse.urlsplit(url).query
        allowed, rule, _ = _net.is_allowed(parsed, ["seo-geo-audit"], path + ("?" + q if q else ""))
        if not allowed:
            skipped.append({"url": url, "rule": rule})
            continue
        if SKIP_EXT.search(path):
            continue
        print(f"[{len(pages) + 1}/{a.max_pages}] {url}", file=sys.stderr)
        res = _net.fetch(url, allow_local=a.allow_local)
        page, links = analyze_page(url, res, host)
        page["in_sitemap"] = url in sitemap_set
        g_ok, g_rule, _ = _net.is_allowed(parsed, ["googlebot"], path)
        y_ok, y_rule, _ = _net.is_allowed(parsed, ["yandexbot", "yandex"], path)
        page["blocked_for"] = [b for b, ok in (("Googlebot", g_ok), ("YandexBot", y_ok)) if not ok]
        pages.append(page)
        final = res.get("final_url")
        if final and final != url:
            seen.add(_net.normalize(final))
        for l in links:
            inlinks[l].add(url)
            if l not in seen and not SKIP_EXT.search(urllib.parse.urlsplit(l).path):
                queue.append(l)
        time.sleep(a.delay)
    data["skipped_by_robots"] = skipped[:50]
    data["uncrawled_queue"] = len([u for u in queue if u not in seen])
    data["link_graph"] = link_graph(pages, start, complete=data["uncrawled_queue"] == 0)
    for p in pages:
        p.pop("_edges", None)
    data["pages"] = pages

    # site-level checks
    by_url = {p["url"]: p for p in pages}
    broken = []
    for p in pages:
        if p.get("status") and p["status"] >= 400:
            broken.append({"url": p["url"], "status": p["status"], "from": sorted(inlinks.get(p["url"], []))[:5]})
    data["broken_internal"] = broken
    dup_t, dup_d = collections.defaultdict(list), collections.defaultdict(list)
    for p in pages:
        if p.get("status") == 200 and not p.get("noindex"):
            if p.get("title"):
                dup_t[p["title"]].append(p["url"])
            if p.get("description"):
                dup_d[p["description"]].append(p["url"])
    data["duplicates"] = {"titles": {k: v for k, v in dup_t.items() if len(v) > 1},
                          "descriptions": {k: v for k, v in dup_d.items() if len(v) > 1}}
    hl_issues = []
    for p in pages:
        langs = {h["lang"] for h in p.get("hreflang", [])}
        if p.get("hreflang") and "x-default" not in langs:
            hl_issues.append({"url": p["url"], "issue": "нет x-default"})
        for h in p.get("hreflang", []):
            tgt = by_url.get(_net.normalize(h["href"]))
            if tgt and tgt.get("hreflang") and not any(_net.normalize(x["href"]) == p["url"] for x in tgt["hreflang"]):
                hl_issues.append({"url": p["url"], "issue": f"нет обратной ссылки hreflang с {h['href']}"})
    data["hreflang_issues"] = hl_issues[:30]
    data["param_urls"] = sorted({u for u in seen if urllib.parse.urlsplit(u).query})[:20]
    blocked_in_sitemap = []
    for u in sm["urls"][:2000]:
        sp_ = urllib.parse.urlsplit(u)
        pth = (sp_.path or "/") + ("?" + sp_.query if sp_.query else "")
        for bot, toks in (("Googlebot", ["googlebot"]), ("YandexBot", ["yandexbot", "yandex"])):
            ok_, rule_, _ = _net.is_allowed(parsed, toks, pth)
            if not ok_:
                blocked_in_sitemap.append({"url": u, "bot": bot, "rule": rule_})
    data["sitemap_blocked"] = blocked_in_sitemap[:30]
    data["market_hint"] = market_hint(pages, host, data.get("lang_negotiation"))
    # image weights: HEAD up to 40 unique images across the crawl
    weights, seen_img = [], set()
    for pg in pages:
        for iu in (pg.get("images") or {}).get("urls", []):
            if iu in seen_img or len(seen_img) >= 40:
                continue
            seen_img.add(iu)
            r = _net.fetch(iu, method="HEAD", allow_local=a.allow_local, retries=0, timeout=8)
            size = (r.get("headers") or {}).get("content-length")
            if r.get("status") == 200 and size and size.isdigit():
                weights.append({"url": iu, "bytes": int(size), "type": (r.get("headers") or {}).get("content-type", "")})
    data["image_weights"] = weights
    note = _net.brief_missing(a.out)
    if note:
        data = {"next_step": note, **data}
    _net.dump(data, a.out)
    if note:
        print(note, file=sys.stderr)


if __name__ == "__main__":
    main()
