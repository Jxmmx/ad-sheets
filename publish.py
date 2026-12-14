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
    print(json.dumps({"open": len(ads), "made": made, "kept": kept, "failed": failed, "removed": gone,
                      "requests": guest.requests}, indent=1))
    if failed and not made and not kept:
        sys.exit(1)


if __name__ == "__main__":
    main()
