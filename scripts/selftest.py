#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""اختبارات سريعة لقواعد الفلترة — بتشتغل من غير إنترنت (مفيش أي طلب شبكة).

بتتأكد من الحالات اللي فشلت قبل كده، وأهمها:
إيميل فندق تاني على نفس الدومين (Sofitel Los Angeles) كان بيظهر لفندق Old Cataract Aswan.

  python3 scripts/selftest.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refresh as R  # noqa: E402


def page(title, h1="", body=""):
    return f"<html><head><title>{title}</title></head><body><h1>{h1}</h1><p>{body}</p></body></html>"


def check(name, got, want):
    ok = got == want
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else f"   got={got!r} want={want!r}"))
    return ok


def belongs(row, addr, page_url, html=""):
    site = row["website"]
    codes = R.property_codes(site)
    ok, _ = R.is_property_page(page_url, html, row, codes, site)
    verdict, why = R.address_belongs(addr, row, codes, site, R.registrable(site.split("/")[2]), ok)
    return verdict, why


CATARACT = {
    "name": "Sofitel Legend Old Cataract Aswan Hotel",
    "city": "Taqouk Mountain",
    "website": "https://all.accor.com/hotel/1070/index.en.shtml",
}
GEZIRAH = {
    "name": "Sofitel Cairo El Gezirah",
    "city": "Cairo",
    "website": "https://all.accor.com/hotel/5307/index.de.shtml",
}
KEMPINSKI = {
    "name": "Kempinski Nile Hotel Garden City Cairo",
    "city": "Cairo",
    "website": "https://www.kempinski.com/en/cairo/nile-hotel/",
}
PYRAMIDS = {"name": "Pyramids View Inn", "city": "Giza", "website": "https://pyramidsviewinn.com"}
RIXOS = {"name": "Rixos Premium Seagate", "city": "Sharm El Sheikh",
         "website": "https://www.rixos.com/de/hotel-resort/rixos-premium-seagate"}
NOVOTEL = {"name": "Novotel Cairo Airport", "city": "Cairo",
           "website": "https://all.accor.com/hotel/0502/index.en.shtml"}

results = []

# ---- 1) الحالة اللي فشلت قبل كده: إيميل لوس أنجلوس مكانش يظهر لأولد كتراكت أسوان
la_page = page("Sofitel Los Angeles at Beverly Hills | Luxury Hotel in Los Angeles",
               "Sofitel Los Angeles at Beverly Hills",
               "Book your stay in Los Angeles. Sofitel Legend collection. reservations@sofitel.com")
results.append(check("LA: صفحة فندق لوس أنجلوس مش صفحة أولد كتراكت",
                     R.is_property_page("https://sofitel.accor.com/en/hotels/0937.html", la_page,
                                        CATARACT, R.property_codes(CATARACT["website"]),
                                        CATARACT["website"])[0], False))
results.append(check("LA: sofitel.losangeles@sofitel.com مرفوض لأولد كتراكت",
                     belongs(CATARACT, "sofitel.losangeles@sofitel.com",
                             "https://sofitel.accor.com/en/hotels/0937.html", la_page)[0], False))
results.append(check("عنوان مركزي للشبكة مرفوض (groupwebsite.globalcommunications@accor.com)",
                     belongs(CATARACT, "groupwebsite.globalcommunications@accor.com",
                             "https://group.accor.com/en", page("Accor Group"))[0], False))
results.append(check("عنوان مركزي على دومين السلسلة مرفوض (reservations@accor.com)",
                     belongs(CATARACT, "reservations@accor.com",
                             CATARACT["website"], page("Sofitel Legend Old Cataract Aswan"))[0], False))
results.append(check("كود الفندق في العنوان مقبول (h1070@sofitel.com)",
                     belongs(CATARACT, "h1070@sofitel.com",
                             CATARACT["website"], page("Sofitel Legend Old Cataract Aswan"))[0], True))
results.append(check("عنوان إداري مرفوض (data.privacy@accor.com)",
                     belongs(CATARACT, "data.privacy@accor.com",
                             CATARACT["website"], page("Sofitel Legend Old Cataract Aswan"))[0], False))

# ---- 2) كود الفندق صح لفندق تاني على نفس الدومين
results.append(check("h5307@sofitel.com مقبول للجزيرة (كوده 5307)",
                     belongs(GEZIRAH, "h5307@sofitel.com",
                             GEZIRAH["website"], page("Sofitel Cairo El Gezirah"))[0], True))
results.append(check("h5307@sofitel.com مرفوض لأولد كتراكت لو الصفحة مش صفحته",
                     belongs(CATARACT, "h5307@sofitel.com",
                             "https://sofitel.accor.com/en/hotels/5307.html",
                             page("Sofitel Cairo El Gezirah"))[0], False))

# ---- 3) Kempinski: عنوان مركزي وإداري يتشالوا، وعناوين الفندق تفضل
kp = page("Kempinski Nile Hotel Garden City Cairo", "Kempinski Nile Hotel",
          "reservation.cairo@kempinski.com reservations.cairo@kempinski.com pr.corporate@kempinski.com")
for addr, want in [("reservation.cairo@kempinski.com", True),
                   ("reservations.cairo@kempinski.com", True),
                   ("meetings.cairo@kempinski.com", True),
                   ("reservations.corporate@kempinski.com", False),
                   ("pr.corporate@kempinski.com", False),
                   ("data.privacy@kempinski.com", False)]:
    results.append(check(f"Kempinski: {addr}", belongs(KEMPINSKI, addr, KEMPINSKI["website"], kp)[0], want))

# ---- 4) فندق صغير بموقع بتاعه: العنوان العادي يفضل
pvi = page("Pyramids View Inn — Giza", "Pyramids View Inn", "Contact: samy@pyramidsviewinn.com")
results.append(check("Pyramids View Inn: samy@ مقبول",
                     belongs(PYRAMIDS, "samy@pyramidsviewinn.com", "https://pyramidsviewinn.com/", pvi)[0], True))
results.append(check("Pyramids View Inn: booking@ لمضيف تاني مرفوض",
                     belongs(PYRAMIDS, "booking@pyramidsviewhotels.com",
                             "https://pyramidsviewinn.com/", pvi)[0], False))

# ---- 5) دومين سلسلة تاني (accor) وفندق على rixos.com
rx = page("Rixos Premium Seagate", "Rixos Premium Seagate", "rixos.premiumseagate@accor.com")
results.append(check("Rixos: rixos.premiumseagate@accor.com مقبول",
                     belongs(RIXOS, "rixos.premiumseagate@accor.com", RIXOS["website"], rx)[0], True))
results.append(check("Rixos: data.privacy@rixos.com مرفوض",
                     belongs(RIXOS, "data.privacy@rixos.com",
                             "https://www.rixos.com/de/privacy-policy", page("Privacy Policy"))[0], False))

# ---- 6) التصنيف: تشغيلي / أخرى / إداري
for local, want in [("reservations.cairo", R.OPERATIONAL), ("frontoffice.eltahrir", R.OPERATIONAL),
                    ("info.semiramisic", R.OPERATIONAL), ("meetings.cairo", R.OPERATIONAL),
                    ("revenue.cairo", R.OPERATIONAL), ("groups.cairo", R.OPERATIONAL),
                    ("gm", R.OTHER), ("restaurant.cairo", R.OTHER),
                    ("data.privacy", R.NON_OPERATIONAL), ("pr.corporate", R.NON_OPERATIONAL),
                    ("careers", R.NON_OPERATIONAL), ("webmaster", R.NON_OPERATIONAL),
                    ("legal", R.NON_OPERATIONAL), ("globalcommunications", R.NON_OPERATIONAL)]:
    results.append(check(f"تصنيف {local} = {want}", R.dept_of(local)[2], want))

# ---- 7) الترتيب: التشغيلي الأول دايمًا
mixed = [
    {"address": "data.privacy@x.com", "dept": "legal", "dept_ar": "", "email_class": R.NON_OPERATIONAL,
     "on_site_domain": True, "page_ok": True},
    {"address": "info@x.com", "dept": "info", "dept_ar": "", "email_class": R.OPERATIONAL,
     "on_site_domain": True, "page_ok": True},
    {"address": "gm@x.com", "dept": "management", "dept_ar": "", "email_class": R.OTHER,
     "on_site_domain": True, "page_ok": True},
]
ordered = [e["address"] for e in R.rank_emails(mixed, "Test Hotel")]
results.append(check("الترتيب: تشغيلي → أخرى → إداري",
                     ordered, ["info@x.com", "gm@x.com", "data.privacy@x.com"]))

# ---- 8) فندق مالهوش موقع: find_official_site لازم يرجّع فاضي من غير شبكة (مفيش تخمين)
R.bing = lambda q, limit=10: []
R.ddg = lambda q, limit=10: []
results.append(check("من غير نت: مفيش موقع مخترع", R.find_official_site(PYRAMIDS), ""))

print()
print(f"{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
