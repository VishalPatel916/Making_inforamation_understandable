"""Convert crawled thalassemicsindia.org files into Markdown knowledge files."""
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from lxml import html as lxml_html

RAW = Path(sys.argv[1])
TXT = Path(sys.argv[2])  # pdftotext / OCR output, <hash>.txt
OUT = Path(sys.argv[3])
META = json.loads(Path(sys.argv[4]).read_text())  # per-URL title/roles/area overrides
OUT.mkdir(parents=True, exist_ok=True)

SOURCE_NAME = "Thalassemics India"
RETRIEVED = "2026-10-14"
BLOCK = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "div", "section",
         "article", "td", "th", "blockquote", "dt", "dd", "figcaption"}

manifest = json.loads((RAW / "manifest.json").read_text())


def slug_for(url: str) -> str:
    p = urlparse(url)
    q = parse_qs(p.query)
    base = Path(p.path).stem or "home"
    if base == "index":
        base = "home"
    if "slug" in q:
        base = f"{base}-{q['slug'][0]}"
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def html_lines(raw: bytes) -> tuple[str, list[str]]:
    doc = lxml_html.fromstring(raw)
    title = clean(doc.findtext(".//title") or "")
    for bad in doc.xpath(
        "//script|//style|//noscript|//svg|//footer|//form|//iframe"
        "|//nav//nav"  # menus nested in the page-wrapping <nav>
        "|//*[contains(@class,'donateModal')]|//*[contains(@class,'donateToast')]"
    ):
        bad.getparent().remove(bad) if bad.getparent() is not None else None

    body = doc.find("body")
    lines: list[str] = []
    for el in body.iter():
        if not isinstance(el.tag, str) or el.tag not in BLOCK:
            continue
        if any(isinstance(d.tag, str) and d.tag in BLOCK for d in el.iterdescendants()):
            # Keep text that sits directly in a container, before its first child block.
            own = clean(el.text or "")
            if own and el.tag not in ("div", "section", "article"):
                lines.append(own)
            continue
        text = clean(el.text_content())
        if not text:
            continue
        if el.tag in ("h1", "h2"):
            lines.append(f"## {text}")
        elif el.tag in ("h3", "h4", "h5", "h6"):
            lines.append(f"### {text}")
        elif el.tag == "li":
            lines.append(f"- {text}")
        else:
            lines.append(text)
    return title, lines


# Pass 1: HTML pages, then drop boilerplate lines shared by most pages.
pages = {}
for m in manifest:
    if m["file"].endswith(".html"):
        pages[m["url"]] = html_lines((RAW / m["file"]).read_bytes())

freq = Counter(line for _, lines in pages.values() for line in set(lines))
boiler = {line for line, n in freq.items() if n >= max(3, len(pages) // 2)}


def dedupe(lines: list[str]) -> list[str]:
    out, seen = [], set()
    for line in lines:
        if line in boiler or line in seen:
            continue
        seen.add(line)
        out.append(line)
    return out


def pdf_text(name: str) -> str:
    text = (TXT / (Path(name).stem + ".txt")).read_text(errors="replace")
    pages_ = []
    for i, page in enumerate(text.split("\f"), 1):
        body = re.sub(r"[ \t]+", " ", page)
        body = re.sub(r"\n{3,}", "\n\n", body).strip()
        if len(body.split()) >= 5:
            pages_.append(f"<!-- page {i} -->\n{body}")
    return "\n\n".join(pages_)


index = []
written = set()
for m in manifest:
    url = m["url"]
    meta = META.get(url, {})
    if meta.get("skip"):
        continue
    slug = meta.get("slug") or slug_for(url)
    if m["file"].endswith(".pdf"):
        body = pdf_text(m["file"])
        title = meta.get("title") or Path(urlparse(url).path).stem
        kind = "pdf"
    else:
        title, lines = pages[url]
        title = meta.get("title") or re.sub(r"\s*\|\s*Thalassemics India\s*$", "", title)
        body = "\n\n".join(dedupe(lines))
        kind = "web page"
    if slug in written or len(body.split()) < 30:
        print("skip (dup/empty)", url, len(body.split()))
        continue
    written.add(slug)

    roles = meta.get("roles", ["patient"])
    area = meta.get("area", "healthcare")
    front = (
        "---\n"
        f"title: {json.dumps(title, ensure_ascii=False)}\n"
        f"source_name: {json.dumps(SOURCE_NAME)}\n"
        f"source_url: {url}\n"
        f"source_type: {kind}\n"
        f"roles: [{', '.join(roles)}]\n"
        f"area: {area}\n"
        f"retrieved: {RETRIEVED}\n"
        + (f"note: {json.dumps(meta['note'], ensure_ascii=False)}\n" if meta.get("note") else "")
        + "---\n\n"
    )
    path = OUT / f"{slug}.md"
    path.write_text(front + f"# {title}\n\n" + body + "\n", encoding="utf-8")
    words = len(body.split())
    index.append({"file": path.name, "title": title, "source_url": url,
                  "source_type": kind, "roles": roles, "area": area, "words": words})
    print(f"{words:>7} words  {path.name}")

(OUT / "sources.json").write_text(json.dumps(index, indent=2, ensure_ascii=False))
print("files:", len(index), "total words:", sum(i["words"] for i in index))
