"""Polite same-site crawler for thalassemicsindia.org. Saves raw files only."""
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urldefrag, urlparse

import requests
from lxml import html as lxml_html

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
HOST = "www.thalassemicsindia.org"
BASE = f"https://{HOST}/"
UA = "Mozilla/5.0 (compatible; DSI-hackathon-knowledge-crawler; non-commercial NGO project)"
MAX_PAGES = 300
MAX_BYTES = 40 * 1024 * 1024

seeds = [BASE + "tif.php", BASE]
sitemap = requests.get(BASE + "sitemap.xml", headers={"User-Agent": UA}, timeout=30).text
seeds += re.findall(r"<loc>([^<]+)</loc>", sitemap)


def normalise(url: str) -> str | None:
    url, _ = urldefrag(url.strip())
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        return None
    host = p.netloc.lower()
    if host not in (HOST, "thalassemicsindia.org"):
        return None
    if p.path.startswith(("/wp-admin", "/cdn-cgi")):
        return None
    path = p.path or "/"
    # The site links both projects.php and Projects.php; treat paths case-insensitively for .php
    if path.lower().endswith(".php"):
        path = path.lower()
    if re.search(r"\.(css|js|png|jpe?g|gif|svg|webp|ico|woff2?|ttf|mp4|webm)$", path, re.I):
        return None
    return f"https://{HOST}{path}" + (f"?{p.query}" if p.query else "")


queue = []
seen = set()
for s in seeds:
    n = normalise(s)
    if n and n not in seen:
        seen.add(n)
        queue.append(n)

manifest = []
session = requests.Session()
session.headers["User-Agent"] = UA

while queue and len(manifest) < MAX_PAGES:
    url = queue.pop(0)
    try:
        r = session.get(url, timeout=60, stream=True)
        body = r.raw.read(MAX_BYTES + 1, decode_content=True)
    except Exception as exc:
        print("ERR", url, exc)
        continue
    ctype = r.headers.get("content-type", "").split(";")[0].strip()
    if r.status_code != 200 or len(body) > MAX_BYTES:
        print("SKIP", r.status_code, len(body), url)
        time.sleep(1)
        continue

    ext = ".pdf" if ctype == "application/pdf" or url.lower().endswith(".pdf") else ".html"
    name = hashlib.sha1(url.encode()).hexdigest()[:12] + ext
    (OUT / name).write_bytes(body)
    manifest.append({"url": url, "file": name, "content_type": ctype, "bytes": len(body)})
    print("OK", len(body), url)

    if ext == ".html":
        try:
            doc = lxml_html.fromstring(body)
            for href in doc.xpath("//a/@href | //iframe/@src | //embed/@src | //object/@data"):
                n = normalise(urljoin(url, href))
                if n and n not in seen:
                    seen.add(n)
                    queue.append(n)
        except Exception as exc:
            print("PARSE-ERR", url, exc)

    time.sleep(1)

(OUT / "manifest.json").write_text(json.dumps(manifest, indent=2))
print("DONE", len(manifest), "files; unvisited:", len(queue))
