#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""يبني نسخة ملف واحد (index.html + البيانات جوّه) تشتغل من غير سيرفر ومن غير إنترنت."""
import json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
src = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
rows = json.load(open(os.path.join(ROOT, "data", "hotels.json"), encoding="utf-8"))

inline = "<script>window.INLINE_DB = " + json.dumps(rows, ensure_ascii=False) + ";</script>\n<script>"
out = src.replace("<script>", inline, 1)
out = out.replace("<title>مكتب المتابعة — بيانات الفنادق</title>",
                  "<title>مكتب المتابعة — بيانات الفنادق (نسخة أوفلاين)</title>")

dest = os.path.join(ROOT, "dist", "hoteldesk-standalone.html")
os.makedirs(os.path.dirname(dest), exist_ok=True)
open(dest, "w", encoding="utf-8").write(out)
print("built:", dest, os.path.getsize(dest), "bytes,", len(rows), "hotels")
