"""Make one plain-text sheet for every consultant ad open on ECMS today.

Reads ECMS as a guest: few requests, seconds apart, read-only. Signs nobody in.
An ad that already has a recent sheet costs no request. Public ad facts only.
"""
import json
import os
import re
import sys
from datetime import date

import adreader
import adsheet
import ecms

OUT = "ads"
CACHE = os.environ.get("AD_CACHE", ".cache")
REG = "agreements.json"
REREAD_DAYS = 3          # an open ad is read again after this long (addenda, new answers)
REG_DAYS = 7


def _age(path, pattern):
    """Days since the date written inside the file. File times mean nothing after a checkout."""
    try:
        with open(path, encoding="utf-8") as f:
            m = re.search(pattern, f.read(400))
        y, mo, d = (int(x) for x in m.group(1).split("-"))
        return (date.today() - date(y, mo, d)).days
    except Exception:
        return 9999


def pages():
    """One web page holding every sheet, and one page per ad, for readers that only open web pages."""
    import glob
    import html
    os.makedirs("docs", exist_ok=True)
    for old in glob.glob(os.path.join("docs", "*.html")):
        os.remove(old)
    open(os.path.join("docs", ".nojekyll"), "w").close()
    sheets = []
    for p in sorted(glob.glob(os.path.join(OUT, "[ELT]*.txt"))):
        with open(p, encoding="ascii", errors="replace") as f:
            sheets.append((os.path.basename(p)[:-4], f.read()))
    head = "<!doctype html><html lang=en><meta charset=utf-8><title>%s</title><body>\n"
    for n, text in sheets:
        with open(os.path.join("docs", n + ".html"), "w", encoding="ascii", newline="\n") as f:
            f.write(head % ("AD SHEET " + n) + "<pre>\n" + html.escape(text) + "</pre>\n")
    with open(os.path.join("docs", "index.html"), "w", encoding="ascii", newline="\n") as f:
        f.write(head % "ECMS ad sheets" + f"<h1>ECMS ad sheets, {date.today().isoformat()}</h1>\n"
                + "<p>" + " ".join(f'<a href="{n}.html">{n}</a>' for n, _ in sheets) + "</p>\n"
                + "".join(f"<h2>AD SHEET {n}</h2>\n<pre>\n{html.escape(t)}</pre>\n" for n, t in sheets))


def main():
    os.makedirs(OUT, exist_ok=True)
    guest = ecms.Guest()
    ads = adsheet.open_ads(guest)
    if not ads:
        sys.exit("ECMS listed no open ads. Nothing changed.")
    reg = {}
    if _age(REG, r'"_read": "(\d{4}-\d\d-\d\d)"') <= REG_DAYS:
        with open(REG, encoding="utf-8") as f:
            reg = json.load(f)
    else:
        reg = ecms.register(CACHE, guest, refresh=True)
        reg["_read"] = date.today().isoformat()
        with open(REG, "w", encoding="utf-8", newline="\n") as f:
            json.dump(reg, f, indent=0, sort_keys=True)
    made, kept, failed = [], [], []
    for o in ads:
        agr = o["agreement"]
        dest = os.path.join(OUT, agr + ".txt")
        if _age(dest, r"read (\d{4}-\d\d-\d\d) by code") < REREAD_DAYS:
            kept.append(agr)
            continue
        if len(made) + len(failed) >= ecms.MAX_ADS:
            continue
        try:
            pdf, _ = ecms.fetch_ad(agr, CACHE, guest)
            ad = adreader.read_ad(pdf, agr + " Advertisement.pdf")
            if ad.get("agreement") != agr or not ad["source"].get("guest_copy"):
                raise ecms.EcmsError("the page read was not a guest copy of " + agr)
            with open(dest, "w", encoding="ascii", errors="replace", newline="\n") as f:
                f.write(adsheet.sheet(ad, reg))
            made.append(agr)
        except Exception as e:                      # one bad ad must not stop the rest
            failed.append(f"{agr}: {e}")
    gone = []
    for p in adsheet.expired(OUT):
        os.remove(p)
        gone.append(os.path.basename(p))
    with open(os.path.join(OUT, "index.txt"), "w", encoding="ascii", errors="replace", newline="\n") as f:
        f.write(f"OPEN ADS, listed {date.today().isoformat()}\n")
        for o in ads:
            f.write(f"{o['agreement']} | SOI due {adsheet.plain(o['soi'])} | {adsheet.plain(o['title'])}\n")
    pages()
    print(json.dumps({"open": len(ads), "made": made, "kept": kept, "failed": failed, "removed": gone,
                      "requests": guest.requests}, indent=1))
    if failed and not made and not kept:
        sys.exit(1)


if __name__ == "__main__":
    main()
