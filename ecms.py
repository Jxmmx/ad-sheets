"""Gets a public ad from PennDOT ECMS as a guest and turns it into a PDF.

Rules this file keeps (see HANDOFF.md):
  - Guest only. It opens the public "anonymous" door. It never signs anyone in and holds no password.
  - Read only. It asks for the ad page and the site's style files, nothing else.
  - Gentle. At least GAP seconds between requests, at most MAX_ADS ads per go, and a copy of
    each ad is kept for the day so the same ad is not asked for twice.
  - It refuses the page unless the page itself says "logged in as Anonymous".

The PDF is made on this PC by Edge from the saved page. Edge is started with the network
switched off, so the only requests ECMS sees are the ones made in this file.
"""
import http.cookiejar
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.request
from datetime import date

BASE = "https://www.ecms.penndot.pa.gov/ECMS/"
GAP = 3.0          # seconds between requests
MAX_ADS = 10       # ads per go
CSS_DAYS = 30      # how long the site's style files are reused
AGR = re.compile(r"^[ELT]\d{5}$")   # E PennDOT, L municipal, T Turnpike
EDGES = (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
         r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ConflictChecker (guest, read-only)"

_last = [0.0]


class EcmsError(Exception):
    pass


def clean_numbers(text):
    """'e06807, E06804 e06807' -> ['E06807', 'E06804']. Raises on anything that is not an agreement number."""
    out = []
    for tok in re.split(r"[\s,;]+", (text or "").strip().upper()):
        if not tok:
            continue
        if not AGR.match(tok):
            raise EcmsError(f"'{tok}' is not an ECMS agreement number. They look like E06807.")
        if tok not in out:
            out.append(tok)
    if not out:
        raise EcmsError("Type at least one agreement number, such as E06807.")
    if len(out) > MAX_ADS:
        raise EcmsError(f"At most {MAX_ADS} ads at a time, to go easy on ECMS.")
    return out


class Guest:
    """One guest visit. Signs nobody in; ECMS hands every visitor a session cookie."""

    def __init__(self, opener=None):
        self.opener = opener or urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.opener.addheaders = [("User-Agent", AGENT)]
        self.entered = False
        self.requests = 0

    def get(self, rel):
        wait = GAP - (time.monotonic() - _last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            with self.opener.open(BASE + rel, timeout=45) as r:
                data = r.read()
        except Exception as e:
            raise EcmsError(f"ECMS did not answer ({type(e).__name__}). Try again later, or drop in a PDF of the ad.")
        finally:
            _last[0] = time.monotonic()
            self.requests += 1
        return data

    def ad_page(self, agreement):
        if not self.entered:
            self.get("SVCOMLogin?action=login&anonymous=true")
            self.entered = True
        return self.get("SVADVSearch?action=GoAdvertisement&ADV_AGR=" + agreement).decode("latin-1")


def check_page(html, agreement):
    """Raises unless this is a guest copy of the ad for this agreement."""
    flat = re.sub(r"<[^>]+>", "", html)
    if "logged in as Anonymous" not in " ".join(flat.split()):
        raise EcmsError("ECMS did not show the page as a guest, so it was not used.")
    if 'id="dataView"' not in html or not re.search(r"Agreements:", flat) or agreement not in flat:
        raise EcmsError(f"ECMS has no published ad for {agreement}. Check the number, or drop in a PDF of the ad.")


def _css(guest, html, folder):
    """The site's own style files, kept on this PC for CSS_DAYS days."""
    os.makedirs(folder, exist_ok=True)
    out = []
    for href in re.findall(r"<link[^>]+href=[\"']?(css/[\w.-]+\.css)", html, flags=re.I):
        path = os.path.join(folder, os.path.basename(href))
        if not os.path.exists(path) or time.time() - os.path.getmtime(path) > CSS_DAYS * 86400:
            data = guest.get(href)
            with open(path, "wb") as f:
                f.write(data)
        with open(path, encoding="latin-1") as f:
            out.append(re.sub(r"url\([^)]*\)", "none", re.sub(r"@import[^;]*;", "", f.read())))
    return "\n".join(out)


def printable(html, css):
    """The page with nothing that runs and nothing that loads: no scripts, pictures, links out or forms."""
    h = re.sub(r"<script\b.*?</script\s*>", "", html, flags=re.S | re.I)
    h = re.sub(r"<!--.*?-->", "", h, flags=re.S)
    h = re.sub(r"<(link|img|iframe|object|embed|meta|base)\b[^>]*>", "", h, flags=re.I)
    h = re.sub(r"\son\w+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", h, flags=re.I)
    h = re.sub(r"\s(href|action|src|background)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", h, flags=re.I)
    head = ('<meta charset="utf-8"><style>' + css.replace("</", "<\\/") +
            "\n#dataView{height:auto!important;overflow:visible!important;position:static!important}"
            "#timeoutWarning{display:none!important}</style>")
    return re.sub(r"<head[^>]*>", lambda m: m.group(0) + head, h, count=1, flags=re.I)


def to_pdf(page):
    edge = next((e for e in EDGES if os.path.exists(e)), None)
    if not edge:
        raise EcmsError("Microsoft Edge was not found, so the ad could not be saved as a PDF.")
    with tempfile.TemporaryDirectory() as tmp:
        src, out = os.path.join(tmp, "ad.html"), os.path.join(tmp, "ad.pdf")
        with open(src, "w", encoding="utf-8") as f:
            f.write(page)
        subprocess.run(
            [edge, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--disable-extensions",
             "--host-resolver-rules=MAP * ~NOTFOUND",          # Edge gets no network at all
             "--user-data-dir=" + os.path.join(tmp, "profile"), "--print-to-pdf=" + out,
             "file:///" + src.replace("\\", "/")],
            timeout=120, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not os.path.exists(out):
            raise EcmsError("The ad page could not be saved as a PDF.")
        with open(out, "rb") as f:
            return f.read()


def fetch_ad(agreement, cache_dir, guest=None):
    """Returns (pdf bytes, info). The page is kept for the day in cache_dir."""
    guest = guest or Guest()
    os.makedirs(cache_dir, exist_ok=True)
    page_file = os.path.join(cache_dir, f"{agreement}-{date.today().isoformat()}.html")
    cached = os.path.exists(page_file)
    if cached:
        with open(page_file, encoding="latin-1") as f:
            html = f.read()
    else:
        html = guest.ad_page(agreement)
    check_page(html, agreement)
    if not cached:
        with open(page_file, "w", encoding="latin-1", errors="replace") as f:
            f.write(html)
    pdf = to_pdf(printable(html, _css(guest, html, os.path.join(cache_dir, "css"))))
    return pdf, {"from_cache": cached, "requests": guest.requests}


REG_DAYS = 7
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)


def _reg_rows(page):
    import html as _html
    out = {}
    for r in _ROW.findall(page):
        cells = [_html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))).strip() for c in _CELL.findall(r)]
        for i, c in enumerate(cells):
            if re.fullmatch(r"[A-Z]\d{5}", c) and len(cells) >= i + 5:
                out[c] = {"type": cells[i - 1] if i else "", "status": cells[i + 1], "executed": cells[i + 2],
                          "prime": cells[i + 3], "org": cells[i + 4]}
                break
    return out


def _reg_rows_any(page):
    """[(agreement, [the cells after it])] for any ECMS list page."""
    import html as _html
    out = []
    for r in _ROW.findall(page):
        cells = [_html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))).strip() for c in _CELL.findall(r)]
        for i, c in enumerate(cells):
            if re.fullmatch(r"[A-Z]\d{5}", c):
                out.append((c, cells[i + 1:]))
                break
    return out


def register(cache_dir, guest=None, refresh=False):
    """ECMS's public list of executed agreements: {agreement: {prime, org, executed, status, type}}.
    Read as a guest, a page at a time, a few seconds apart, and kept for a week."""
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, "agreements.json")
    if not refresh and os.path.isfile(path) and time.time() - os.path.getmtime(path) < REG_DAYS * 86400:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    g = guest or Guest()
    if not g.entered:
        g.get("SVCOMLogin?action=login&anonymous=true")
        g.entered = True
    page = g.get("SVLGLSearch?action=SearchPublicAgr").decode("latin-1")
    reg = _reg_rows(page)
    for _ in range(40):
        if "action=next&" not in page:
            break
        page = g.get("PDTagServlet?action=next&nextPage=WEB-INF/jsp/LGLresultLegalAgreements.jsp&beanName=DOLGLSEARCHRESULTSLIST").decode("latin-1")
        new = _reg_rows(page)
        if not new or all(k in reg for k in new):
            break
        reg.update(new)
    if len(reg) < 100:
        raise EcmsError("ECMS did not show its list of executed agreements.")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(reg, f)
    return reg
