#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HotelDesk — جمع بيانات فنادق (تليفون / موقع / إيميلات الأقسام المنشورة على موقع الفندق).

مصادر مجانية بالكامل وبدون أي مفتاح يحتاج بطاقة:
  • OpenStreetMap / Nominatim  → اسم الفندق، العنوان، الموقع، التليفون
  • Wikidata (P856/P1329)      → موقع وتليفون رسمي لما الخريطة تبقى ناقصة
  • موقع الفندق نفسه          → الإيميلات والتليفونات المنشورة عليه

قاعدة صارمة: مفيش اختراع بيانات. لو مفيش إيميل منشور، الحقل يفضل فاضي
والحالة تتكتب "no_email" مع المصادر اللي اتفحصت.

الاستخدام:
  python3 scripts/refresh.py --add "Kempinski Nile Hotel" --city Cairo
  python3 scripts/refresh.py --refresh 5        # يعيد فحص أقدم 5 صفوف
  python3 scripts/refresh.py --from-queue       # يستهلك data/queue.json
"""
import argparse
import base64
import datetime
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse

try:
    import requests
except ImportError:
    print("need: pip install requests", file=sys.stderr)
    raise

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("HOTELDESK_DATA") or os.path.join(ROOT, "data", "hotels.json")
QUEUE = os.path.join(ROOT, "data", "queue.json")
TODAY = datetime.date.today().isoformat()

UA = "HotelDesk/1.0 (small travel-agency ops tool; contact: emadclub@outlook.com)"
HEADERS = {"User-Agent": UA, "Accept-Language": "en,ar;q=0.7"}
NOMINATIM = "https://nominatim.openstreetmap.org/search"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
JINA = "https://r.jina.ai/"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
MAILTO_RE = re.compile(r"mailto:([^\"'?>\s]+)", re.I)
TEL_RE = re.compile(r"tel:([+0-9()\-\s./]{6,25})", re.I)

JUNK_DOMAINS = {
    "example.com", "example.org", "domain.com", "email.com", "yourdomain.com", "sentry.io",
    "sentry-next.wixpress.com", "wixpress.com", "godaddy.com", "schema.org", "w3.org",
    "mysite.com", "site.com", "test.com", "acme.com", "company.com", "yoursite.com",
    "squarespace.com", "shopify.com", "cloudflare.com", "gstatic.com", "googleapis.com",
}
JUNK_LOCAL = {"your", "yourname", "name", "email", "user", "username", "test", "example", "someone", "abc"}
# عناوين إدارية/مؤسسية مش بتاعة الفندق نفسه — مبتتحسبش كإيميل تواصل للفندق
CORPORATE_LOCAL = {"privacy", "dataprivacy", "data.privacy", "dpo", "legal", "abuse", "webmaster",
                   "press", "media", "careers", "jobs", "hr", "investor", "investors", "sustainability",
                   "globalcommunications", "groupwebsite", "corporate", "unsubscribe", "newsletter",
                   "communications", "corpcomm", "newsroom", "dataprotection", "gdpr", "compliance",
                   "ethics", "recruitment", "security"}
# مقطع في العنوان نفسه بيقول إنه عنوان مركزي للشبكة مش للفندق (reservations.corporate@، pr.group@)
CORPORATE_SEGMENTS = {"corporate", "corp", "group", "global", "groupwebsite", "globalcommunications",
                      "central", "hq", "headoffice", "headquarters", "worldwide", "corporateoffice",
                      "intl", "international", "sharedservices"}
ASSET_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js", ".ico", ".woff", ".woff2", ".ttf")

HOTEL_TYPES = {"hotel", "resort", "guest_house", "motel", "hostel", "apartment", "chalet"}
STOP_TOKENS = {
    "hotel", "hotels", "resort", "resorts", "inn", "suites", "suite", "apartments", "apartment",
    "the", "and", "by", "spa", "club", "house", "hostel", "lodge", "cairo", "egypt", "giza",
    "sharm", "el", "al", "an", "of", "at", "city", "garden", "golf", "cours",
}

# كل قسم: (المفتاح، الاسم بالعربي، التصنيف، الكلمات اللي بتدل عليه)
# التصنيف: operational = مفيد لشغل الحجوزات · other = مش تشغيلي ومش إداري · non_operational = إداري/مؤسسي
OPERATIONAL = "operational"
OTHER = "other"
NON_OPERATIONAL = "non_operational"

DEPTS = [
    ("reservations", "حجوزات", OPERATIONAL,
     ("reservation", "reservations", "reserva", "booking", "bookings", "rez", "rezev", "book")),
    ("front_office", "استقبال", OPERATIONAL,
     ("frontoffice", "front.office", "front-office", "reception", "frontdesk", "front.desk", "fo")),
    ("meetings_groups", "اجتماعات ومجموعات", OPERATIONAL,
     ("meetings", "meeting", "groups", "group", "banquet", "mice", "events", "event", "wedding",
      "conference", "sales")),
    ("revenue", "إيرادات", OPERATIONAL, ("revenue", "rms", "yield", "ecommerce")),
    ("info", "عام", OPERATIONAL,
     ("info", "hello", "contact", "contactus", "general", "enquiries", "inquiries", "inquiry", "ask")),
    ("management", "إدارة", OTHER, ("gm", "manager", "management", "director", "md", "ceo", "office")),
    ("hr", "وظائف", NON_OPERATIONAL, ("hr", "jobs", "career", "careers", "recruitment", "recruiting")),
    ("legal", "قانوني/خصوصية", NON_OPERATIONAL,
     ("privacy", "dpo", "legal", "gdpr", "compliance", "abuse", "security", "breach")),
    ("comms", "تسويق وعلاقات عامة", NON_OPERATIONAL,
     ("marketing", "pr", "press", "media", "social", "digital", "crm", "communications", "corpcomm",
      "webmaster", "globalcommunications", "groupwebsite", "newsroom", "investor", "investors",
      "sustainability", "dataprotection")),
]
CLASS_AR = {OPERATIONAL: "تشغيلي", OTHER: "أخرى", NON_OPERATIONAL: "إداري"}
CONTACT_HINTS = ("contact", "contact-us", "contactus", "contact_us", "about", "about-us", "reach",
                 "get-in-touch", "find-us", "location", "اتصل", "تواصل", "عن-الفندق")


# ---------------------------------------------------------------- helpers
def norm(s):
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def name_tokens(name):
    return [t for t in norm(name).split() if len(t) > 2 and t not in STOP_TOKENS]


def registrable(host):
    host = (host or "").lower().split(":")[0]
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    two = {"co.uk", "com.au", "co.jp", "com.br", "co.za", "com.tr", "co.in", "com.sa",
           "com.eg", "co.nz", "com.mx", "com.ar", "com.ua", "co.il"}
    if ".".join(parts[-2:]) in two:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def property_match(local, tokens):
    """هل الإيميل بتاع الفندق ده ولا بتاع فندق/إدارة تانية على نفس الموقع؟"""
    l = norm(local).replace(" ", "")
    return any(t in l for t in tokens if len(t) >= 4)


# ------------------------------------------------------- هوية الفندق (مش فندق تاني على نفس الدومين)
GENERIC_PATH_SEGS = {"hotel", "hotels", "index", "home", "hoteldetail", "overview", "about", "about-us",
                     "contact", "contact-us", "contactus", "rooms", "reservations", "en", "ar", "de", "fr",
                     "es", "it", "ru", "zh", "ja", "pt", "nl", "tr", "www"}
CODE_RE = re.compile(r"(?<!\d)(\d{3,6})(?!\d)")


def norm_code(c):
    c = str(c).lstrip("0")
    return c or "0"


def property_codes(site_url):
    """كود الفندق اللي في مسار موقعه: all.accor.com/hotel/1070/ ← 1070، /hotel/0502/ ← 0502."""
    path = urllib.parse.unquote(urllib.parse.urlparse(site_url or "").path or "")
    return set(CODE_RE.findall(path))


def identity_tokens(row):
    """كلمات بتعرّف الفندق بعينه: اسمه (بدون الكلمات العامة) + مدينته."""
    toks = name_tokens(row.get("name", ""))
    city = [t for t in norm(row.get("city", "")).split() if len(t) >= 4]
    return toks, city


def tail_tokens(row):
    """آخر كلمتين مميزتين في الاسم — دي اللي بتفرّق الفندق عن باقي فنادق نفس السلسلة."""
    toks, _ = identity_tokens(row)
    return toks[-2:] if len(toks) >= 2 else toks


def page_title(html):
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.S | re.I)
    return strip_tags(m.group(1))[:300] if m else ""


def page_headings(html):
    out = []
    for m in re.finditer(r"<h1[^>]*>(.*?)</h1>", html or "", re.S | re.I):
        out.append(strip_tags(m.group(1)))
        if len(out) >= 3:
            break
    return " ".join(out)[:400]


def name_on_page(html, row):
    """اسم الفندق نفسه مكتوب على الصفحة؟ لازم الكلمات المميزة كلها، مش اسم البراند بس.
    بنبص على العنوان والعناوين الكبيرة بس — صفحة بتعدّ فنادق في نصها مش صفحة الفندق."""
    tail = tail_tokens(row)
    if not tail:
        return False
    txt = norm(page_title(html) + " " + page_headings(html))
    if not all(t in txt for t in tail):
        return False
    if len(tail) == 1:
        _, city = identity_tokens(row)
        return any(c in txt for c in city) if city else False
    return True


def is_property_page(page_url, page_html, row, codes, site_url):
    """الصفحة اللي الإيميل اتلقط منها هي صفحة الفندق ده بنفسه؟
    الدليل: كود الفندق في المسار · سلج الفندق في المسار · الصفحة جوه مسار موقعه ·
    أو اسمه (كلماته المميزة) مكتوب عليها. أي دليل إن الصفحة لفندق تاني = رفض."""
    p = urllib.parse.urlparse(page_url or "")
    path = urllib.parse.unquote(p.path or "").lower()
    norm_codes = {norm_code(c) for c in codes}
    if norm_codes:
        page_codes = {norm_code(c) for c in CODE_RE.findall(path)}
        if page_codes & norm_codes:
            return True, "كود الفندق في الرابط"
        if page_codes:
            return False, "كود فندق تاني في الرابط"
    tail = tail_tokens(row)
    if tail and all(t in path for t in tail):
        return True, "سلج الفندق في الرابط"
    sp = urllib.parse.unquote(urllib.parse.urlparse(site_url or "").path or "").lower().rstrip("/")
    if sp and path.rstrip("/").startswith(sp):
        return True, "صفحة جوه مسار موقع الفندق"
    if page_html and name_on_page(page_html, row):
        return True, "اسم الفندق على الصفحة"
    return False, "مش صفحة الفندق"


def is_multi_property(site_url, codes):
    """الدومين ده فيه أكتر من فندق؟ (ساعتها العنوان من غير علامة الفندق يبقى عنوان مركزي)."""
    if codes:
        return True
    segs = [s for s in (urllib.parse.urlparse(site_url or "").path or "").lower().split("/") if s]
    real = [s for s in segs if s not in GENERIC_PATH_SEGS and not re.fullmatch(r"[a-z]{2}(-[a-z]{2})?", s)]
    return len(real) >= 1


def property_marker(local, row, codes):
    """العنوان نفسه فيه علامة على الفندق ده؟ code = كوده · property = كلمة مميزة/مدينة · brand = البراند بس."""
    digits = re.sub(r"\D", "", local)
    for c in codes:
        nc = norm_code(c)
        if nc and nc in digits:
            return "code"
    l = norm(local).replace(" ", "")
    toks, city = identity_tokens(row)
    if any(t in l for t in (set(tail_tokens(row)) | set(city)) if len(t) >= 4):
        return "property"
    if any(t in l for t in toks if len(t) >= 4):
        return "brand"
    return ""


def address_belongs(addr, row, codes, site_url, site_reg, page_ok):
    """الإيميل ده بتاع الفندق ده؟ القاعدة:
    ١) مفيش عناوين إدارية ولا مركزية للشبكة.
    ٢) لو العنوان نفسه فيه كود الفندق ← تابع له.
    ٣) الصفحة اللي اتلقط منها لازم تكون صفحة الفندق نفسه (كود/سلج/اسم).
    ٤) على دومين فيه أكتر من فندق: العنوان لازم يحمل علامة الفندق، وإلا فهو عنوان مركزي.
    ٥) على دومين تاني: لازم يحمل كلمة مميزة من اسم الفندق، مش البراند بس."""
    local, _, dom = addr.partition("@")
    l = local.lower()
    if l in CORPORATE_LOCAL or re.sub(r"[^a-z]", "", l) in CORPORATE_LOCAL:
        return False, "عنوان إداري"
    segs = {s for s in re.split(r"[._\-+]", l) if s}
    if segs & CORPORATE_SEGMENTS:
        return False, "عنوان مركزي للشبكة"
    marker = property_marker(local, row, codes)
    if marker == "code":
        return True, "كود الفندق في العنوان"
    if not page_ok:
        return False, "الصفحة مش صفحة الفندق"
    dom_reg = registrable(dom)
    if dom_reg == site_reg:
        if is_multi_property(site_url, codes) and not marker:
            return False, "عنوان مركزي على دومين السلسلة"
        return True, "على دومين الفندق"
    if marker in ("code", "property"):
        return True, "اسم الفندق في العنوان"
    if marker == "brand" and not is_multi_property(site_url, codes):
        return True, "على دومين الفندق"
    return False, "بيتقال على فندق تاني"


def dept_of(local):
    """قسم الإيميل وتصنيفه: تشغيلي / أخرى / إداري."""
    l = local.lower()
    segs = [x for x in re.split(r"[._\-+]", l) if x]
    for key, ar, cls, words in DEPTS:
        for w in words:
            if l == w or l.startswith(w + ".") or l.startswith(w + "_") or l.startswith(w + "-"):
                return key, ar, cls
            if w in segs:
                return key, ar, cls
            if l.startswith(w) and len(l) - len(w) <= 3:
                return key, ar, cls
    return "other", "أخرى", OTHER


def clean_phone(p):
    if not p:
        return ""
    p = re.sub(r"[^\d+]", "", p)
    if p.count("+") > 1:
        p = p.replace("+", "", 1).replace("+", "")
    digits = re.sub(r"\D", "", p)
    if len(digits) < 7 or len(digits) > 15:
        return ""
    if len(digits) > 10 and digits[:4] == digits[-4:]:
        return ""
    if len(set(digits)) <= 3:
        return ""
    return p


def http_get(url, timeout=20, tries=2):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
            return r.status_code, r.text or "", r.url
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.0 + i)
    return "ERR", str(last)[:160], url


def slug(name, city=""):
    s = norm(f"{name} {city}").replace(" ", "-")
    return re.sub(r"-+", "-", s).strip("-")[:80] or "hotel"


# ---------------------------------------------------------------- sources
def nominatim(query, limit=6):
    params = {"q": query, "format": "jsonv2", "addressdetails": 1, "extratags": 1,
              "limit": limit, "accept-language": "en"}
    try:
        return requests.get(NOMINATIM, params=params, headers=HEADERS, timeout=25).json()
    except Exception as e:  # noqa: BLE001
        print(f"  ! nominatim: {e}", file=sys.stderr)
        return []


def pick_candidate(results, query):
    q = set(name_tokens(query))
    best, best_score = None, -10.0
    for it in results:
        et = it.get("extratags") or {}
        t = (it.get("type") or "").lower()
        tourism = (et.get("tourism") or "").lower()
        score = 0.0
        if t in HOTEL_TYPES or tourism in HOTEL_TYPES:
            score += 4
        elif t in ("yes", "building"):
            score += 0.5
        else:
            score -= 3
        nm = set(name_tokens(it.get("name") or ""))
        overlap = len(q & nm) / max(1, len(q)) if q else 0.0
        score += 6 * overlap
        if overlap < 0.6:
            score -= 4
        if et.get("website") or et.get("contact:website"):
            score += 1
        if score > best_score:
            best, best_score = it, score
    return best if best_score >= 3 else None


def wikidata_facts(name, city=""):
    """موقع وتليفون رسمي من Wikidata (P856 موقع رسمي، P1329 تليفون)."""
    def search(q):
        try:
            r = requests.get(WIKIDATA_API, params={"action": "wbsearchentities", "search": q,
                                                   "language": "en", "format": "json", "limit": 7},
                             headers=HEADERS, timeout=20)
            return r.json().get("search", [])
        except Exception:  # noqa: BLE001
            return []

    toks = set(name_tokens(name))
    best = None
    for q in (f"{name} {city}".strip(), name):
        for h in search(q):
            desc = (h.get("description") or "").lower()
            label = set(name_tokens(h.get("label") or ""))
            coverage = len(toks & label) / max(1, len(toks)) if toks else 0
            if ("hotel" in desc or "resort" in desc) and coverage >= 0.6:
                best = h
                break
        if best:
            break
    if not best:
        return {}
    try:
        r = requests.get(WIKIDATA_API, params={"action": "wbgetentities", "ids": best["id"],
                                               "props": "claims", "format": "json"},
                         headers=HEADERS, timeout=20)
        cl = r.json()["entities"][best["id"]].get("claims", {})
    except Exception:  # noqa: BLE001
        return {}
    out = {"wikidata": best["id"], "label": best.get("label", "")}
    if "P856" in cl:
        urls = [c.get("mainsnak", {}).get("datavalue", {}).get("value") for c in cl["P856"]]
        urls = [u for u in urls if isinstance(u, str)]
        en = [u for u in urls if "/en/" in u or "/en-" in u] or urls
        if en:
            out["website"] = en[0]
    if "P1329" in cl:
        ph = [c.get("mainsnak", {}).get("datavalue", {}).get("value") for c in cl["P1329"]]
        ph = [p for p in ph if isinstance(p, str)]
        if ph:
            out["phone"] = ph[0]
    return out


# ---------------------------------------------------------------- site scrape
PAGE_HINTS = ("contact", "contact-us", "contactus", "contact_us", "reserv", "booking", "book-now",
              "meeting", "event", "about", "legal", "imprint", "privacy", "get-in-touch",
              "reach-us", "find-us", "locations", "اتصل", "تواصل", "عن-الفندق")
CONTACT_PATHS = ("/contact", "/contact-us", "/en/contact", "/en/contact-us",
                 "/reservations", "/about", "/about-us", "/meetings", "/events")

OBF_AT = re.compile(r"\s*[\[\(\{<]\s*(?:at|@|&#64;|&commat;)\s*[\]\)\}>]\s*", re.I)
OBF_DOT = re.compile(r"\s*[\[\(\{<]\s*(?:dot|&#46;|&period;)\s*[\]\)\}>]\s*", re.I)


def deobfuscate(html):
    """يفك الإيميلات المتحايلة: name [at] domain [dot] com · name(at)domain(dot)com."""
    import html as htmlmod
    txt = htmlmod.unescape(html)
    txt = OBF_AT.sub("@", txt)
    txt = OBF_DOT.sub(".", txt)
    return txt


def jsonld_emails(html):
    """إيميلات من JSON-LD (schema.org) ومن itemprop="email"."""
    out = []
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        raw = m.group(1).strip()
        try:
            data = json.loads(raw)
        except Exception:
            continue
        stack = [data]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                for k, v in cur.items():
                    if k.lower() in ("email", "e-mail") and isinstance(v, str):
                        out.append(v.replace("mailto:", "").strip())
                    else:
                        stack.append(v)
            elif isinstance(cur, list):
                stack.extend(cur)
    for m in re.finditer(r'itemprop=["\']email["\'][^>]*content=["\']([^"\']+)', html, re.I):
        out.append(m.group(1).strip())
    return out


def collect_emails(html, page_url, row, site_host, codes=None, site_url=""):
    """كل إيميلات صفحة واحدة. كل إيميل مسجّل معاه الصفحة اللي اتلقط منها بالظبط،
    وهل الصفحة دي صفحة الفندق نفسه ولا لأ."""
    codes = codes or set()
    page_ok, page_why = is_property_page(page_url, html, row, codes, site_url)
    found = {}
    for m in MAILTO_RE.findall(html):
        m = urllib.parse.unquote(m).split("?")[0].strip()
        if EMAIL_RE.fullmatch(m):
            found.setdefault(m.lower(), "mailto")
    for m in jsonld_emails(html):
        if EMAIL_RE.fullmatch(m):
            found.setdefault(m.lower(), "jsonld")
    for m in EMAIL_RE.findall(deobfuscate(html)):
        found.setdefault(m.lower(), "text")
    out = []
    for addr, how in found.items():
        if any(addr.endswith(e) for e in ASSET_EXT):
            continue
        local, _, dom = addr.partition("@")
        if not dom or "." not in dom:
            continue
        if dom in JUNK_DOMAINS or registrable(dom) in JUNK_DOMAINS:
            continue
        if local in JUNK_LOCAL or len(local) < 3:
            continue
        if re.search(r"u00[0-9a-f]{2}", local) or "\\u" in local or local.startswith("."):
            continue
        key, ar, cls = dept_of(local)
        on_site = registrable(dom) == registrable(site_host)
        out.append({
            "address": addr, "dept": key, "dept_ar": ar, "email_class": cls,
            "on_site_domain": on_site,
            "confidence": "high" if on_site else "low",
            "source": page_url, "found_on": page_url, "how": how,
            "source_type": "hotel-site",
            "page_ok": page_ok, "page_why": page_why,
        })
    return out


CLASS_ORDER = {OPERATIONAL: 0, OTHER: 1, NON_OPERATIONAL: 2}


def rank_emails(emails, hotel_name):
    """ترتيب: التشغيلي الأول، وبعده «أخرى»، والإداري في الآخر (بيظهر مطويًا في الواجهة)."""
    toks = set(name_tokens(hotel_name))

    def score(e):
        s = 0
        if e.get("page_ok"):
            s += 6
        if e["on_site_domain"]:
            s += 10
        if e["dept"] in ("reservations", "front_office", "info"):
            s += 4
        if e["dept"] in ("meetings_groups", "revenue"):
            s += 2
        if toks & set(norm(e["address"].split("@")[0]).split()):
            s += 3
        return s

    emails.sort(key=lambda e: (CLASS_ORDER.get(e.get("email_class"), 1), -score(e)))
    ops = [e for e in emails if e.get("email_class") == OPERATIONAL]
    rest = [e for e in emails if e.get("email_class") != OPERATIONAL]
    non_op = [e for e in rest if e.get("email_class") == NON_OPERATIONAL][:6]
    other = [e for e in rest if e.get("email_class") != NON_OPERATIONAL]
    return (ops + other + non_op)[:14]


def discover_pages(html, base_url, limit=8):
    """لينكات صفحات التواصل/الحجز/الاجتماعات/القانونية من صفحة الفندق."""
    base_host = registrable(urllib.parse.urlparse(base_url).netloc)
    found, seen = [], {base_url}
    for m in re.finditer(r'href=["\']([^"\']+)["\']', html, re.I):
        href = m.group(1)
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        u = urllib.parse.urljoin(base_url, href)
        p = urllib.parse.urlparse(u)
        if registrable(p.netloc) != base_host:
            continue
        path = (p.path or "/").lower()
        if not any(h in path for h in PAGE_HINTS):
            continue
        u = u.split("#")[0]
        if u in seen:
            continue
        seen.add(u)
        found.append(u)
        if len(found) >= limit:
            break
    return found



# صفحات التواصل الرسمية للسلاسل (بنتحقق إنها بتفتح 200 قبل ما نحطها)
CHAIN_CONTACTS = {
    "hilton.com": ["https://www.hilton.com/en/support/"],
    "marriott.com": ["https://www.marriott.com/about/contact-us.mi"],
    "ritzcarlton.com": ["https://www.ritzcarlton.com/en/contact-us"],
    "ihg.com": ["https://www.ihg.com/customer-care"],
    "accor.com": ["https://all.accor.com/customer-care/index.en.shtml"],
    "fourseasons.com": ["https://www.fourseasons.com/contact_us/"],
    "kempinski.com": ["https://www.kempinski.com/en/contact-us"],
    "steigenberger.com": ["https://www.steigenberger.com/en/contact"],
    "hyatt.com": ["https://www.hyatt.com/contact-us"],
    "radissonhotels.com": ["https://www.radissonhotels.com/en-us/contact-us"],
    "wyndhamhotels.com": ["https://www.wyndhamhotels.com/contact-us"],
    "rotana.com": ["https://www.rotana.com/contact-us"],
    "sonesta.com": ["https://www.sonesta.com/contact-us"],
    "melia.com": ["https://www.melia.com/en/contact"],
    "nh-hotels.com": ["https://www.nh-hotels.com/contact"],
}


def chain_contact(host):
    """صفحة التواصل الرسمية للشبكة — بس لو فتحت فعلاً (200)."""
    for cand in CHAIN_CONTACTS.get(registrable(host), []):
        st, _, final = http_get(cand, timeout=15, tries=1)
        if st == 200:
            return final
    return ""

# دومينات مش بتاعة الفندق: منصات حجز/تجمعات/سوشيال — مش مصدر رسمي لموقع الفندق
SITE_BLOCK_HOSTS = {
    "booking.com", "expedia.com", "hotels.com", "agoda.com", "tripadvisor.com", "kayak.com",
    "trivago.com", "priceline.com", "orbitz.com", "travelocity.com", "hotelscombined.com",
    "google.com", "wikipedia.org", "wikidata.org", "facebook.com", "instagram.com", "twitter.com",
    "x.com", "linkedin.com", "youtube.com", "tiktok.com", "yelp.com", "trip.com", "ctrip.com",
    "hostelworld.com", "airbnb.com", "mapcarta.com", "zenhotels.com", "skyscanner.net",
    "hrs.com", "despegar.com", "bing.com", "duckduckgo.com", "tripadvisor.co.uk",
}


SITE_TLDS = (".com", ".net", ".com.eg")


def guess_site(row):
    """لو البحث العام ماوصلش لحاجة: بنجرّب دومين متوقع من اسم الفندق نفسه
    (pyramidsviewinn.com مثلاً)، ومش بنقبله غير لو الصفحة اتأكد إنها صفحة الفندق —
    اسمه (كلماته المميزة) مكتوب عليها. مفيش موقع بيتحط من غير التحقق ده."""
    toks, city_toks = identity_tokens(row)
    if len(toks) < 2:
        return ""
    variants = []
    for n in (len(toks), max(2, len(toks) - 1)):
        base = "".join(toks[:n])
        if base not in variants:
            variants.append(base)
    for base in variants:
        for tld in SITE_TLDS:
            for host in (f"www.{base}{tld}", f"{base}{tld}"):
                url = "https://" + host + "/"
                st, html, final = http_get(url, timeout=10, tries=1)
                if st == 200 and len(html) > 800 and name_on_page(html, row):
                    return final.split("#")[0]
    return ""


def find_official_site(row):
    """للفنادق اللي مالهاش موقع في الخريطة ولا Wikidata: بندور على الموقع الرسمي في بحث
    عام، وبنتحقق إن الصفحة بتاعة الفندق نفسه (كلماته المميزة مكتوبة عليها) قبل ما نعتبرها
    موقعه. بيرجّع لينك الصفحة، أو سلسلة فاضية لو مفيش حاجة اتأكدت — مفيش تخمين."""
    name = row.get("name", "")
    city = row.get("city", "")
    _, city_toks = identity_tokens(row)
    tail = tail_tokens(row)
    if not tail:
        return ""
    queries = [f'"{name}"', f'"{name}" {city}', f'{name} {city} hotel']
    seen_hosts = set()
    for q in queries:
        results = bing(q, limit=10) or ddg(q, limit=10)
        time.sleep(1.0)
        for item in results:
            u = (item.get("url") or "").split("#")[0]
            p = urllib.parse.urlparse(u)
            if p.scheme not in ("http", "https"):
                continue
            host = registrable(p.netloc)
            if not host or host in SITE_BLOCK_HOSTS:
                continue
            # الدومين نفسه لازم يكون بتاع الفندق أو بتاع سلسلته — مش دليل فنادق ولا منصة حجز
            flat_dom = re.sub(r"[^a-z0-9]+", "", host.lower())
            toks, _ = identity_tokens(row)
            dom_hits = {t for t in toks if len(t) >= 4 and t in flat_dom}
            if not dom_hits:
                continue
            flat = re.sub(r"[^a-z0-9]+", "", (p.netloc + (p.path or "")).lower())
            # على دومين سلسلة: المسار لازم يحمل حاجة من اسم الفندق أو مدينته
            # (مش الصفحة الرئيسية للسلسلة) — والتحقق النهائي باسم الفندق على الصفحة
            if not (dom_hits & set(tail)) and not any(t in flat for t in tail) \
                    and not any(c in flat for c in city_toks):
                continue
            if host in seen_hosts:
                continue
            seen_hosts.add(host)
            st, html, final = http_get(u, timeout=15, tries=1)
            if st == 200 and len(html) > 800 and name_on_page(html, row):
                # الصفحة اللي وصلنا لها لازم تفضل صفحة الفندق (مش تحويل لبوابة عامة)
                fp = urllib.parse.urlparse(final)
                fflat = re.sub(r"[^a-z0-9]+", "", (fp.netloc + (fp.path or "")).lower())
                if all(t in fflat for t in tail) or name_on_page(html, row):
                    return final.split("#")[0]
            elif st in (401, 403, 429):
                txt = jina_text(u)
                if txt and len(txt) > 800 and name_on_page(txt, row):
                    return u
    return ""


def pdf_links(html, base_url, limit=2):
    """ملفات الـ fact sheet / brochure اللي عليها إيميل الفندق غالبًا."""
    out, seen = [], set()
    for m in re.finditer(r'href=["\']([^"\']+\.pdf[^"\']*)["\']', html, re.I):
        u = urllib.parse.urljoin(base_url, m.group(1))
        if u in seen:
            continue
        seen.add(u)
        low = u.lower()
        if any(k in low for k in ("fact", "sheet", "contact", "propert", "brochure", "meeting", "event")):
            out.append(u)
        if len(out) >= limit:
            break
    return out


def resolve_site(url):
    """لو الصفحة 404، يدور على لينك الفندق من الصفحة الرئيسية للدومين."""
    st, html, final = http_get(url)
    if st in (200, "ERR") or st in (401, 403, 429):
        return st, html, final
    if st in (404, 410):
        parsed = urllib.parse.urlparse(url)
        root = f"{parsed.scheme}://{parsed.netloc}/"
        st2, html2, final2 = http_get(root)
        if st2 == 200 and len(html2) > 500:
            toks = set(re.findall(r"[a-z0-9]{4,}", parsed.path.lower()))
            for m in re.finditer(r'href=["\']([^"\']+)["\']', html2, re.I):
                u = urllib.parse.urljoin(root, m.group(1))
                pu = urllib.parse.urlparse(u)
                if registrable(pu.netloc) != registrable(parsed.netloc):
                    continue
                if toks & set(re.findall(r"[a-z0-9]{4,}", pu.path.lower())):
                    st3, html3, final3 = http_get(u)
                    if st3 == 200 and len(html3) > 500:
                        return st3, html3, final3
    return st, html, final


def jina_text(url):
    """بديل لما الموقع يرفض (403): قارئ عام بيرجّع نص الصفحة."""
    try:
        r = requests.get(JINA + url, headers={"User-Agent": UA}, timeout=40)
        if r.status_code == 200 and "Access Denied" not in r.text[:400]:
            return r.text
    except Exception:  # noqa: BLE001
        pass
    return ""


def crawl_site(site, row, tried, pages, max_pages=9):
    """يمشي على موقع الفندق: الصفحة نفسها + صفحات التواصل/الحجز/الاجتماعات/القانونية،
    وكمان صفحة التواصل الرئيسية للشبكة لو الفندق جوه دومين سلسلة.
    كل إيميل بيتسجل معاه الصفحة اللي اتلقط منها وهل الصفحة دي صفحة الفندق نفسه."""
    st, html, final = resolve_site(site)
    emails, phones, contact_url = [], [], ""
    host = urllib.parse.urlparse(final).netloc
    codes = property_codes(site) | property_codes(final)

    if st == 200 and len(html) > 400:
        tried.append(final)
        pages.append(final)
        emails += collect_emails(html, final, row, host, codes, site)
        # التليفون كمان: بناخده من صفحة الفندق نفسه بس (مش من صفحة حجوزات مركزية للشبكة)
        if is_property_page(final, html, row, codes, site)[0]:
            phones += [clean_phone(x) for x in TEL_RE.findall(html)]

        queue = discover_pages(html, final, limit=max_pages - 2)
        # مسارات متوقعة لو الصفحة الرئيسية مش فيها لينكات واضحة
        if len(queue) < 2:
            queue += [urllib.parse.urljoin(final, p) for p in CONTACT_PATHS[:5]]
        # صفحة التواصل الرئيسية للشبكة (لو الفندق جوه دومين سلسلة ومساره أعمق من مستوى)
        segs = [s for s in urllib.parse.urlparse(final).path.split("/") if s]
        if len(segs) >= 2:
            root = f"{urllib.parse.urlparse(final).scheme}://{registrable(host)}"
            queue += [root + p for p in ("/contact", "/contact-us", "/en/contact", "/contactus")]

        done = {final.rstrip("/")}
        for link in queue:
            if len(pages) >= max_pages:
                break
            key = link.split("#")[0].rstrip("/")
            if key in done:
                continue
            done.add(key)
            time.sleep(0.8)
            st2, h2, f2 = http_get(link, timeout=15, tries=1)
            if st2 == 200 and len(h2) > 300:
                tried.append(f2)
                pages.append(f2)
                if any(h in (urllib.parse.urlparse(f2).path or "").lower() for h in ("contact", "اتصل", "تواصل")) and not contact_url:
                    contact_url = f2
                emails += collect_emails(h2, f2, row, urllib.parse.urlparse(f2).netloc, codes, site)
                if is_property_page(f2, h2, row, codes, site)[0]:
                    phones += [clean_phone(x) for x in TEL_RE.findall(h2)][:2]
            else:
                tried.append(f"{link} ({st2})")

        if not contact_url:
            for u in pages:
                if any(h in (urllib.parse.urlparse(u).path or "").lower() for h in ("contact", "اتصل", "تواصل")):
                    contact_url = u
                    break

        # ملفات fact sheet / brochure
        for pdf in pdf_links(html, final):
            txt = jina_text(pdf)
            tried.append(pdf)
            if txt:
                emails += collect_emails(txt, pdf, row, urllib.parse.urlparse(pdf).netloc, codes, site)

        # صفحات السلاسل بتترسم بالجافاسكريبت: قارئ عام بيرجّع النص بعد الرسم
        if not emails:
            for u in [final] + ([contact_url] if contact_url else []):
                txt = jina_text(u)
                if txt:
                    tried.append(JINA + u)
                    emails += collect_emails(txt, u, row, urllib.parse.urlparse(u).netloc, codes, site)

        if not contact_url:
            contact_url = chain_contact(urllib.parse.urlparse(final).netloc)
    elif st in (401, 403, 429) or st == "ERR":
        # الموقع بيرفض الطلبات الآلية: نجرّب قارئ عام على الصفحة وعلى صفحات التواصل المتوقعة
        for u in [site] + [urllib.parse.urljoin(site, p) for p in ("/contact", "/contact-us")]:
            txt = jina_text(u)
            if not txt:
                tried.append(f"{u} (blocked)")
                continue
            tried.append(JINA + u)
            pages.append(u)
            emails += collect_emails(txt, u, row, urllib.parse.urlparse(u).netloc, codes, site)
            if is_property_page(u, txt, row, codes, site)[0]:
                phones += [clean_phone(x) for x in TEL_RE.findall(txt)]
            if "/contact" in u and not contact_url:
                contact_url = u
    else:
        return {"status": "error", "note": f"الموقع رد {st}", "emails": [], "phones": [],
                "tried": tried, "pages": pages, "contact_url": ""}

    if not contact_url:
        contact_url = chain_contact(urllib.parse.urlparse(final).netloc)
    return {"emails": emails, "phones": [p for p in dict.fromkeys(phones) if p],
            "tried": list(dict.fromkeys(tried)), "pages": list(dict.fromkeys(pages)),
            "contact_url": contact_url}


def scrape_hotel(row):
    site = row.get("website")
    if not site:
        # مفيش موقع في الخريطة: بندور على الموقع الرسمي الأول وبعدين بنزحف عليه
        found, how = "", ""
        wd = wikidata_facts(row.get("name", ""), row.get("city", ""))
        if wd.get("website"):
            found, how = wd["website"], "wikidata"
        if not found:
            found = find_official_site(row)
            how = "search" if found else ""
        if not found:
            found = guess_site(row)
            how = "domain" if found else ""
        if found:
            site = found
            row["website"] = found
            row["website_source"] = how
            row["website_note"] = {"wikidata": "الموقع من Wikidata — مفيش في OpenStreetMap",
                                   "search": "الموقع اتلاقى بالبحث العام — مفيش في OpenStreetMap",
                                   "domain": "الموقع اتأكد من اسم الفندق نفسه — مفيش في OpenStreetMap"}[how]
        else:
            return {"status": "no_website",
                    "note": "مفيش موقع للفندق في الخريطة ولا Wikidata ولا البحث العام ولا دومين متوقع باسمه",
                    "emails": [], "phones": [], "tried": [], "pages": [], "contact_url": ""}

    tried, pages = [], []
    res = crawl_site(site, row, tried, pages)
    if res.get("status") == "error":
        return res

    emails, phones = res["emails"], res["phones"]
    sr = search_pass(row, tried)
    emails += sr["emails"]
    if sr["social"]:
        row["social_links"] = list(dict.fromkeys((row.get("social_links") or []) + sr["social"]))

    if not emails and not phones:
        if pages:
            return {"status": "no_email",
                    "note": f"اتفحصت {len(pages)} صفحة على الموقع ومفيش إيميل منشور",
                    "emails": [], "phones": [], "tried": tried, "pages": pages,
                    "contact_url": res.get("contact_url") or chain_contact(urllib.parse.urlparse(site).netloc)}
        if any("blocked" in t for t in tried):
            cc = res.get("contact_url") or chain_contact(urllib.parse.urlparse(site).netloc)
            return {"status": "blocked", "note": "الموقع رفض الوصول ومفيش إيميل منشور نقدر نقراه",
                    "emails": [], "phones": [], "tried": tried, "pages": pages,
                    "contact_url": cc}
        return {"status": "error", "note": "الصفحات اتفتحت بس مفيش محتوى مقروء",
                "emails": [], "phones": [], "tried": tried, "pages": pages,
                "contact_url": res.get("contact_url", "")}

    uniq = {}
    for e in emails:
        uniq.setdefault(e["address"], e)
    all_found = list(uniq.values())
    site_reg = registrable(urllib.parse.urlparse(site).netloc)
    codes = property_codes(site)

    # القاعدة: الصفحة اللي الإيميل اتلقط منها لازم تكون صفحة الفندق ده بنفسه،
    # والعنوان لازم يحمل علامة على الفندق (كود/اسم/مدينة). أي إيميل لفندق تاني على نفس
    # الدومين بيتشال، وكمان العناوين الإدارية والمركزية بتاعة الشبكة.
    dropped = {}
    keepers = []
    for e in all_found:
        ok, why = address_belongs(e["address"], row, codes, site, site_reg, bool(e.get("page_ok")))
        if ok:
            keepers.append(e)
        else:
            dropped.setdefault(why, []).append(e["address"])
    ignored = sum(len(v) for v in dropped.values())
    for e in keepers:
        same_domain = registrable(e["address"].split("@")[-1]) == site_reg
        e["confidence"] = "high" if (same_domain and e.get("source_type", "hotel-site") == "hotel-site") else "low"
    emails = rank_emails(keepers, row.get("name", ""))
    if emails:
        parts = [f"اتفحصت {len(pages)} صفحة على الموقع"]
        if ignored:
            why_txt = "، ".join(f"{k}: {len(v)}" for k, v in sorted(dropped.items(), key=lambda x: -len(x[1])))
            parts.append(f"واتجاهل {ignored} إيميل مش تابع للفندق ده ({why_txt})")
        note = "، ".join(parts)
    else:
        note = "الموقع اتفتح ومفيش إيميل منشور على الصفحات اللي اتفحصت (غالبًا بيستخدم فورم)"
        if ignored:
            note += f" — واتجاهل {ignored} إيميل مش تابع للفندق ده"
    return {
        "status": "ok" if emails else "no_email",
        "emails": emails,
        "phones": phones,
        "tried": tried,
        "pages": pages,
        "contact_url": res.get("contact_url", ""),
        "note": note,
        "dropped": {k: v[:6] for k, v in dropped.items()},
    }



# ---------------------------------------------------------------- بحث عام (بدون تسجيل دخول)
DDG = "https://html.duckduckgo.com/html/"
SOCIAL_HOSTS = ("facebook.com", "instagram.com", "linkedin.com", "x.com", "twitter.com",
                "tiktok.com", "youtube.com")
LOGIN_WALLED = set(SOCIAL_HOSTS) | {"tripadvisor.com", "booking.com", "expedia.com"}


def strip_tags(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def ddg_decode(u):
    if u.startswith("//"):
        u = "https:" + u
    p = urllib.parse.urlparse(u)
    if "duckduckgo.com" in p.netloc and p.path.startswith("/l/"):
        q = urllib.parse.parse_qs(p.query)
        if q.get("uddg"):
            return q["uddg"][0]
    return u


def bing_decode(u):
    """يفك لينك إعادة التوجيه بتاع Bing (bing.com/ck/a?u=a1<base64>)."""
    p = urllib.parse.urlparse(u)
    if "bing.com" in p.netloc and p.path.startswith("/ck/"):
        raw = (urllib.parse.parse_qs(p.query).get("u") or [""])[0]
        if raw.startswith("a1"):
            raw = raw[2:]
        raw += "=" * (-len(raw) % 4)
        try:
            return base64.urlsafe_b64decode(raw).decode("utf-8", "ignore")
        except Exception:  # noqa: BLE001
            return u
    return u


def bing(query, limit=8):
    """نتايج بحث عام من Bing (HTML عادي، من غير أي مفتاح أو تسجيل دخول)."""
    import html as htmlmod
    try:
        r = requests.get("https://www.bing.com/search",
                         params={"q": query, "setlang": "en", "count": 20},
                         headers=HEADERS, timeout=25)
        if r.status_code != 200:
            return []
        html = r.text
    except Exception:  # noqa: BLE001
        return []
    out = []
    for block in html.split('<li class="b_algo"')[1:]:
        a = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"', block)
        if not a:
            continue
        u = bing_decode(htmlmod.unescape(a.group(1)))
        if not u.startswith("http") or "bing.com" in u:
            continue
        if "SERP." in block[:60]:
            block = block.split(">", 1)[-1]
        snip = strip_tags(re.sub(r"<h2.*?</h2>", " ", block, flags=re.S))[:700]
        out.append({"url": u, "snippet": snip})
        if len(out) >= limit:
            break
    return out


def ddg(query, limit=8):
    """نتايج بحث عام (HTML). مفيش أي تسجيل دخول ولا API key."""
    try:
        r = requests.post(DDG, data={"q": query, "kl": "wt-wt"}, headers=HEADERS, timeout=25)
        if r.status_code != 200:
            return []
        html = r.text
    except Exception:  # noqa: BLE001
        return []
    links = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"', html, re.I):
        u = ddg_decode(urllib.parse.unquote(m.group(1)))
        if u.startswith("http") and u not in links:
            links.append(u)
    snippets = [strip_tags(x) for x in re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html, re.S)]
    return [{"url": u, "snippet": snippets[i] if i < len(snippets) else ""} for i, u in enumerate(links[:limit])]


def search_pass(row, tried):
    """بحث عام عن إيميلات الفندق + صفحاته الاجتماعية العامة.
    بنقرا اللي ظاهر في نتيجة البحث أو صفحة عامة مش محتاجة تسجيل دخول — ومفيش أي دخول أو تجاوز لجدار تسجيل."""
    name = row.get("name", "")
    city = row.get("city", "")
    out_emails, social, seen = [], [], set()

    queries = [
        (f'"{name}" {city} email contact'.strip(), "general"),
        (f'"{name}" site:facebook.com', "facebook"),
        (f'"{name}" site:instagram.com', "instagram"),
    ]
    fetched = 0
    for q, kind in queries:
        res = bing(q, limit=8)
        if not res:
            res = ddg(q, limit=8)
        tried.append(f"بحث عام: {q}")
        time.sleep(1.2)
        for item in res:
            u, snip = item["url"], item["snippet"]
            host = registrable(urllib.parse.urlparse(u).netloc)
            if kind != "general":
                if kind in host and u not in social:
                    social.append(u)
                src_type = f"{kind}-snippet"
            else:
                src_type = "search-snippet"
            # إيميلات ظاهرة في نص نتيجة البحث
            for addr in EMAIL_RE.findall(deobfuscate(snip)):
                addr = addr.lower().strip(".,;")
                if not EMAIL_RE.fullmatch(addr) or addr in seen:
                    continue
                local, _, dom = addr.partition("@")
                if dom in JUNK_DOMAINS or registrable(dom) in JUNK_DOMAINS:
                    continue
                if len(local) < 3 or local in JUNK_LOCAL:
                    continue
                seen.add(addr)
                key, ar, cls = dept_of(local)
                site_url = row.get("website") or ""
                site_reg = registrable(urllib.parse.urlparse(site_url).netloc or "x")
                # نتيجة البحث نفسها هي الصفحة اللي الإيميل اتشاف فيها: لازم تكون صفحة الفندق
                page_ok, page_why = is_property_page(u, "", row, property_codes(site_url), site_url)
                out_emails.append({
                    "address": addr, "dept": key, "dept_ar": ar, "email_class": cls,
                    "on_site_domain": registrable(dom) == site_reg,
                    "confidence": "low", "source": u, "found_on": u,
                    "source_type": src_type, "how": "search",
                    "page_ok": page_ok, "page_why": page_why,
                })
            # صفحة عامة (مش منصة محتاجة تسجيل) فيها تفاصيل تواصل
            if kind == "general" and fetched < 2 and host not in LOGIN_WALLED and registrable(host) != registrable(urllib.parse.urlparse(row.get("website") or "").netloc or "x"):
                st, html, final = http_get(u, timeout=15, tries=1)
                fetched += 1
                tried.append(final if st == 200 else f"{u} ({st})")
                if st == 200 and len(html) > 300:
                    for e in collect_emails(html, final, row, urllib.parse.urlparse(final).netloc,
                                            property_codes(row.get("website") or ""), row.get("website") or ""):
                        if e["address"] in seen:
                            continue
                        seen.add(e["address"])
                        e["confidence"] = "low"
                        e["source_type"] = "search-page"
                        out_emails.append(e)
                time.sleep(0.8)
    return {"emails": out_emails, "social": social}


# ---------------------------------------------------------------- records
def load(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def row_from_candidate(cand, query):
    et = cand.get("extratags") or {}
    addr = cand.get("address") or {}
    city = (addr.get("city") or addr.get("town") or addr.get("village")
            or addr.get("suburb") or addr.get("county") or "")
    name = cand.get("name") or query
    website = et.get("website") or et.get("contact:website") or et.get("url") or ""
    phone = et.get("phone") or et.get("contact:phone") or et.get("contact:mobile") or ""
    return {
        "id": slug(name, city),
        "name": name,
        "city": city,
        "country": addr.get("country", ""),
        "address": cand.get("display_name", ""),
        "lat": float(cand.get("lat") or 0),
        "lon": float(cand.get("lon") or 0),
        "phone": clean_phone(phone),
        "phone_source": "osm" if phone else "",
        "website": website,
        "website_source": "osm" if website else "",
        "osm_url": f"https://www.openstreetmap.org/{cand.get('osm_type', 'node')}/{cand.get('osm_id', '')}",
        "emails": [],
        "sources": ["https://nominatim.openstreetmap.org/"],
        "status": "new",
        "note": "",
        "checked_at": "",
        "last_attempt_at": "",
    }


def row_from_wikidata(wd, query, city=""):
    name = wd.get("label") or query
    return {
        "id": slug(name, city), "name": name, "city": city, "country": "",
        "address": "", "lat": 0, "lon": 0,
        "phone": clean_phone(wd.get("phone", "")),
        "phone_source": "wikidata" if wd.get("phone") else "",
        "website": wd.get("website", ""),
        "website_source": "wikidata" if wd.get("website") else "",
        "osm_url": "",
        "emails": [], "sources": [f"https://www.wikidata.org/wiki/{wd['wikidata']}"],
        "status": "new", "note": "مش موجود في خريطة OSM — الاسم والموقع من Wikidata (راجع الاسم)",
        "checked_at": "", "last_attempt_at": "",
    }


def enrich(row, verbose=True):
    """يفحص صف واحد. عند الفشل: مفيش مسح لبيانات قديمة، بس تعليم إنها قديمة."""
    res = scrape_hotel(row)
    row["last_attempt_at"] = TODAY
    if res.get("tried"):
        row["sources"] = list(dict.fromkeys(row.get("sources", []) + res["tried"]))
    if res.get("pages"):
        row["pages_checked"] = res["pages"]
    if res.get("dropped"):
        row["dropped_emails"] = res["dropped"]
    if res.get("contact_url"):
        row["contact_url"] = res["contact_url"]
    if res["status"] in ("ok", "no_email"):
        row["checked_at"] = TODAY
        row["status"] = res["status"]
        row["note"] = res["note"]
        if res["emails"]:
            row["emails"] = res["emails"]
        elif row.get("emails"):
            row["status"] = "stale"
            row["note"] = (res["note"] + " — الإيميلات القديمة لسه معروضة، محتاجة تأكيد").strip()
        if not row.get("phone") and res.get("phones"):
            p0 = res["phones"][0]
            if p0.startswith("+"):
                row["phone"] = p0
                row["phone_source"] = "site"
            else:
                row["phone_alt"] = p0
                row["phone_note"] = "رقم من الموقع — ممكن يكون خط الحجز المركزي مش الفندق"
    else:
        row["status"] = "stale" if (row.get("emails") or row.get("phone")) else res["status"]
        row["note"] = res.get("note", "")
    if verbose:
        n = len(row.get("emails") or [])
        print(f"  · {row['name'][:44]:44s} {row['status']:10s} emails={n} phone={'yes' if row.get('phone') else 'no ':3s} {row.get('note', '')[:50]}")
    return row


def add_hotel(query, city=""):
    rows = load(DATA, [])
    q = f"{query} {city}".strip()
    res = nominatim(q)
    cand = pick_candidate(res, q) if res else None
    if cand:
        row = row_from_candidate(cand, query)
        if city and not row["city"]:
            row["city"] = city
    else:
        wd = wikidata_facts(query, city)
        if not wd:
            print(f"  ! مفيش نتيجة لا في الخريطة ولا في Wikidata: {q}")
            return None
        row = row_from_wikidata(wd, query, city)
    if any(r["id"] == row["id"] for r in rows):
        print(f"  = موجود بالفعل: {row['name']}")
        return None
    if not row["website"] or not row["phone"]:
        wd = wikidata_facts(row["name"], row["city"])
        if wd:
            if not row["website"] and wd.get("website"):
                row["website"] = wd["website"]
                row["website_source"] = "wikidata"
            if not row["phone"] and wd.get("phone"):
                row["phone"] = clean_phone(wd["phone"])
                row["phone_source"] = "wikidata"
            if wd.get("wikidata"):
                row["sources"] = list(dict.fromkeys(row["sources"] + [f"https://www.wikidata.org/wiki/{wd['wikidata']}"]))
    print(f"  + {row['name']} | {row['city'] or '?'} | موقع: {row['website'] or 'مفيش'} | تليفون: {row['phone'] or 'مفيش'}")
    enrich(row)
    rows.append(row)
    rows.sort(key=lambda r: norm(r.get("name", "")))
    save(DATA, rows)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--add", help="اسم فندق تضيفه (بحث جديد)")
    ap.add_argument("--city", default="")
    ap.add_argument("--refresh", type=int, default=0, help="عدد الصفوف اللي يعاد فحصها (الأقدم أولًا)")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--from-queue", action="store_true", help="يستهلك data/queue.json")
    ap.add_argument("--batch", type=int, default=5, help="أقصى عدد في المرة (للبقاء مؤدب مع المصادر المجانية)")
    a = ap.parse_args()

    if a.add:
        add_hotel(a.add, a.city)
    if a.from_queue:
        q = load(QUEUE, [])
        for item in q[: a.batch]:
            add_hotel(item.get("name", ""), item.get("city", ""))
            time.sleep(1.2)
        save(QUEUE, q[a.batch:])
    if a.refresh or a.all:
        rows = load(DATA, [])
        if a.all:
            batch = rows
        else:
            ordered = sorted(rows, key=lambda r: (r.get("checked_at") or "0000-00-00",
                                                  r.get("last_attempt_at") or "0000-00-00"))
            batch = ordered[: a.refresh]
        print(f"فحص {len(batch)} فندق…")
        for r in batch:
            enrich(r)
            time.sleep(1.2)
        save(DATA, rows)
    print("تم.")


if __name__ == "__main__":
    main()
