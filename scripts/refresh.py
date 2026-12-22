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
DATA = os.path.join(ROOT, "data", "hotels.json")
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
ASSET_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js", ".ico", ".woff", ".woff2", ".ttf")

HOTEL_TYPES = {"hotel", "resort", "guest_house", "motel", "hostel", "apartment", "chalet"}
STOP_TOKENS = {
    "hotel", "hotels", "resort", "resorts", "inn", "suites", "suite", "apartments", "apartment",
    "the", "and", "by", "spa", "club", "house", "hostel", "lodge", "cairo", "egypt", "giza",
    "sharm", "el", "al", "an", "of", "at", "city", "garden", "golf", "cours",
}

DEPTS = [
    ("reservations", "حجوزات", ("reservation", "reservations", "reserva", "booking", "bookings", "rez", "rezev", "book")),
    ("front_office", "استقبال", ("frontoffice", "front.office", "front-office", "reception", "frontdesk", "front.desk", "fo")),
    ("sales_events", "مبيعات وفعاليات", ("sales", "events", "event", "meetings", "meeting", "groups", "group", "banquet", "mice", "wedding", "conference")),
    ("revenue", "إيرادات", ("revenue", "rms", "yield", "ecommerce")),
    ("management", "إدارة", ("gm", "manager", "management", "director", "md", "ceo", "office")),
    ("info", "عام", ("info", "hello", "contact", "contactus", "general", "mail", "hotel", "enquiries", "inquiries", "inquiry", "ask")),
    ("hr", "وظائف", ("hr", "jobs", "career", "careers", "recruitment", "recruiting")),
    ("legal", "قانوني/خصوصية", ("privacy", "dpo", "legal", "gdpr", "compliance", "abuse", "security", "breach")),
    ("marketing", "تسويق", ("marketing", "pr", "press", "media", "social", "digital", "crm")),
]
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


def dept_of(local):
    l = local.lower()
    for key, ar, words in DEPTS:
        for w in words:
            if l == w or l.startswith(w + ".") or l.startswith(w + "_") or l.startswith(w + "-"):
                return key, ar
            if l.startswith(w) and len(l) - len(w) <= 3:
                return key, ar
    return "other", "أخرى"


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
def collect_emails(html, base_url, hotel_name, site_host):
    found = {}
    for m in MAILTO_RE.findall(html):
        m = urllib.parse.unquote(m).split("?")[0].strip()
        if EMAIL_RE.fullmatch(m):
            found.setdefault(m.lower(), "mailto")
    for m in EMAIL_RE.findall(html):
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
        key, ar = dept_of(local)
        on_site = registrable(dom) == registrable(site_host)
        out.append({
            "address": addr, "dept": key, "dept_ar": ar,
            "on_site_domain": on_site,
            "confidence": "high" if on_site else "low",
            "source": base_url, "how": how,
        })
    return out


def rank_emails(emails, hotel_name):
    toks = set(name_tokens(hotel_name))

    def score(e):
        s = 0
        if e["on_site_domain"]:
            s += 10
        if e["dept"] in ("reservations", "front_office", "info"):
            s += 6
        if e["dept"] in ("sales_events", "management"):
            s += 2
        if e["dept"] in ("legal", "hr", "marketing"):
            s -= 3
        if toks & set(norm(e["address"].split("@")[0]).split()):
            s += 3
        return -s

    emails.sort(key=score)
    keep = [e for e in emails if e["dept"] != "legal"]
    return keep[:8]


def find_contact_links(html, base_url, limit=2):
    links, seen = [], set()
    base_host = registrable(urllib.parse.urlparse(base_url).netloc)
    for m in re.finditer(r'href=["\']([^"\']+)["\']', html, re.I):
        href = m.group(1)
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        u = urllib.parse.urljoin(base_url, href)
        if registrable(urllib.parse.urlparse(u).netloc) != base_host:
            continue
        path = urllib.parse.urlparse(u).path.lower()
        if any(h in path for h in CONTACT_HINTS) and u not in seen:
            seen.add(u)
            links.append(u)
        if len(links) >= limit:
            break
    for guess in ("/contact", "/contact-us", "/en/contact"):
        if len(links) >= limit:
            break
        u = urllib.parse.urljoin(base_url, guess)
        if u not in seen:
            seen.add(u)
            links.append(u)
    return links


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


def scrape_hotel(row):
    site = row.get("website")
    if not site:
        return {"status": "no_website", "note": "مفيش موقع معروف للفندق", "emails": [], "phones": [], "tried": []}

    st, html, final = resolve_site(site)
    tried = [final if st == 200 else site]
    emails, phones = [], []

    if st == 200 and len(html) > 400:
        host = urllib.parse.urlparse(final).netloc
        emails = collect_emails(html, final, row.get("name", ""), host)
        phones = [clean_phone(x) for x in TEL_RE.findall(html)]
        for link in find_contact_links(html, final, limit=2):
            if link.rstrip("/") == final.rstrip("/"):
                continue
            time.sleep(1.0)
            st2, h2, f2 = http_get(link)
            tried.append(f2 if st2 == 200 else link)
            if st2 == 200 and len(h2) > 300:
                emails += collect_emails(h2, f2, row.get("name", ""), urllib.parse.urlparse(f2).netloc)
                phones += [clean_phone(x) for x in TEL_RE.findall(h2)][:2]
    elif st in (401, 403, 429) or st == "ERR":
        txt = jina_text(site)
        if txt:
            tried.append(JINA + site)
            host = urllib.parse.urlparse(site).netloc
            emails = collect_emails(txt, site, row.get("name", ""), host)
            phones = [clean_phone(x) for x in TEL_RE.findall(txt)]
        if not emails:
            return {"status": "blocked", "note": f"الموقع رفض الوصول ({st}) ومفيش إيميل منشور",
                    "emails": [], "phones": [p for p in phones if p], "tried": tried}
    else:
        return {"status": "error", "note": f"الموقع رد {st}", "emails": [], "phones": [], "tried": tried}

    uniq = {}
    for e in emails:
        uniq.setdefault(e["address"], e)
    all_found = list(uniq.values())
    tokens = set(name_tokens(row.get("name", ""))) | set(norm(row.get("city", "")).split())
    matched = [e for e in all_found if property_match(e["address"].split("@")[0], tokens)]
    if matched:
        ignored = len(all_found) - len(matched)
        for e in matched:
            e["confidence"] = "high"   # منشور على صفحة الفندق نفسه ومطابق لاسمه
        emails = rank_emails(matched, row.get("name", ""))
    else:
        ignored = max(0, len(all_found) - 2)
        emails = rank_emails(all_found, row.get("name", ""))[:2]
    if emails:
        note = f"اتجاهل {ignored} إيميل على نفس الموقع بتاع فنادق/إدارات تانية (مش للفندق ده)" if ignored else ""
    else:
        note = "الموقع اتفتح بس مفيش إيميل منشور عليه (غالبًا بيستخدم فورم)"
    return {
        "status": "ok" if emails else "no_email",
        "emails": emails,
        "phones": [p for p in dict.fromkeys(phones) if p],
        "tried": tried,
        "note": note,
    }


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
