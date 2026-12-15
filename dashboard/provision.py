"""Generate the operator invitation locally. Send only activation.json to the server."""

import argparse
import base64
import html
import json
import os
import secrets
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlparse

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("origin")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    origin = args.origin.rstrip("/")
    if urlparse(origin).scheme != "https" and origin != "http://127.0.0.1:18292":
        parser.error("HTTPS required")
    os.umask(0o077)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    token = secrets.token_urlsafe(40)
    with (args.output / "activation.json").open("x") as f:
        json.dump(
            {
                "hash": sha256(token.encode()).hexdigest(),
                "otp": base64.b32encode(secrets.token_bytes(20)).decode("ascii"),
            },
            f,
        )
    with (args.output / "CI-Activation.html").open("x") as f:
        f.write(f"""<!doctype html><html dir="rtl" lang="fa"><meta charset="utf-8">
<meta name="referrer" content="no-referrer"><title>فعال‌سازی پنل انتشار</title>
<style>body{{background:#101c32;color:#fff;text-align:center;margin:18vh auto;font:18px/2 Tahoma,sans-serif}}a{{display:inline-block;background:#5de7c7;color:#092430;padding:10px 30px;border-radius:12px;text-decoration:none}}</style>
<h1>پنل مدیریت انتشار</h1><p>لینک اختصاصی و یک‌بارمصرف مدیر را برای کسی ارسال نکنید.</p>
<a href="{html.escape(origin)}/#activate={token}">فعال‌سازی حساب مدیر</a>
<p>پس از فعال‌سازی، این فایل را حذف کنید.</p></html>""")
