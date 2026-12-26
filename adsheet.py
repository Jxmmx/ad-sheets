"""Ad sheets: one plain-text page per ECMS consultant ad, made by code from the public guest copy.

A sheet lists the ad's projects, the design agreements with their prime firm (from the public ECMS
list of executed agreements) and every number and spelling worth searching for. Public facts only.
Nothing here calls an AI.
"""
import glob
import os
import re
from datetime import date

import ecms

SHEET_FORMAT = "2"
KEEP_DAYS = 14                      # a sheet may be removed this long after the SOI date
SERVICE = {"ci": "CI", "cm": "CM", "constructability": "CONSTRUCTABILITY", "survey": "SURVEY",
           "dept_review": "DEPT_REVIEW", "db_team": "DB_TEAM"}
_MAP = {0x2013: "-", 0x2014: "-", 0x2012: "-", 0x96: "-", 0x97: "-", 0xa0: " ", 0x2018: "'", 0x2019: "'",
        0x201c: '"', 0x201d: '"', 0x2022: "-", 0xfffd: " ", 0x92: "'", 0x93: '"', 0x94: '"', 0xad: "-"}


def plain(text):
    """Keyboard characters only, single spaces."""
    text = (text or "").translate(_MAP)
    text = "".join(c if 31 < ord(c) < 127 else " " for c in text)
    return re.sub(r"\s*-(\s*-)+\s*", " - ", " ".join(text.split()))


def sr_spellings(sr, section):
    """The ways one route and section are written in file names and documents."""
    n = (sr or "").lstrip("0")
    if not n.isdigit():
        return [], []
    z = n.zfill(4)
    sec = (section or "").strip()
    route = [f"SR {n}", f"SR {z}", f"SR{z}"] if n != z else [f"SR {z}", f"SR{z}"]
    if not sec or sec.lower() == "var":
        return [], route
    exact = [f"{z}-{sec}", f"{z}/{sec}"]
    if n != z:
        exact.append(f"{n}-{sec}")
    return exact, route


_SHORT = {"Street": "St", "Avenue": "Ave", "Road": "Rd", "Boulevard": "Blvd", "Drive": "Dr", "Lane": "Ln",
          "Highway": "Hwy", "Parkway": "Pkwy", "Pike": "Pike"}


def street_spellings(name, title):
    """'East Ohio Street' -> also 'East Ohio St', 'E. Ohio St' and so on, when it is a street the ad is named
    for. A cross street is only given as written."""
    w = plain(name).split()
    core = [x for x in w[:-1] if x not in ("North", "South", "East", "West")]
    if not core or w[-1] not in _SHORT or not re.search(rf"\b{re.escape(' '.join(core))}\b", plain(title), re.I):
        return [plain(name)]
    heads = [" ".join(w[:-1])]
    if w[0] in ("North", "South", "East", "West"):
        heads += [w[0][0] + ". " + " ".join(w[1:-1]), w[0][0] + " " + " ".join(w[1:-1])]
    out = []
    for h in heads:
        for kind in (w[-1], _SHORT[w[-1]]):
            if f"{h} {kind}" not in out:
                out.append(f"{h} {kind}")
    return out


def structure_spellings(name):
    """'County Bridge 196' -> also 'Bridge 196', 'CB 196'. 'NB-733' -> also 'NB 733', 'NB733'."""
    name = plain(name)
    out = [name]
    m = re.fullmatch(r"(?i)county bridge (?:no\.? ?)?(\d+)", name)
    if m:
        out += [f"Bridge {m.group(1)}", f"Bridge No. {m.group(1)}", f"CB {m.group(1)}", f"CB{m.group(1)}"]
    m = re.fullmatch(r"([A-Z]{1,3})[- ]?(\d{2,4}[A-Z]?)", name)
    if m:
        out += [f"{m.group(1)}-{m.group(2)}", f"{m.group(1)} {m.group(2)}", f"{m.group(1)}{m.group(2)}"]
    seen = []
    for o in out:
        if o not in seen:
            seen.append(o)
    return seen


def mp_phrases(mileposts):
    """Whole mileposts inside a Turnpike range, as people write them."""
    nums, prefix = [], ""
    for m in mileposts or []:
        k = re.match(r"([A-Z]?)(\d+(?:\.\d+)?)", m)
        if k:
            prefix = prefix or k.group(1)
            nums.append(float(k.group(2)))
    if not nums:
        return [], None
    lo, hi = min(nums), max(nums)
    whole = list(range(int(lo), int(hi) + 1))
    if len(whole) > 12:
        whole = [int(lo), int(hi)]
    out = []
    for w in whole:
        out += [f"MP {prefix}{w}", f"Milepost {prefix}{w}"]
    for m in mileposts:
        if "." in m:                                   # 316.19 is worth a search; a bare 49 is not
            out.append(m)
    return out, (prefix, lo, hi)



def _prime(agr, reg):
    r = reg.get(agr) if reg else None
    if r:
        return "prime " + plain(r["prime"])
    if agr.startswith("T"):
        return "Turnpike agreement, prime not in the ECMS public list"
    return "not in the ECMS public list of executed agreements"


def sheet(ad, reg=None, prime_note=None, extra=None):
    """The text the agent reads for one ad. Deterministic: same ad in, same sheet out."""
    reg = reg or {}
    L = []
    services = [SERVICE[s] for s in ad.get("services") or [] if s in SERVICE] or ["CI"]
    parts = ad.get("parts") or []
    named = any(p.get("mpms") or p.get("child_mpms") or p.get("design_agreements") or p.get("mileposts")
                or p.get("roads") or (p.get("sr") or "").strip() for p in parts) or bool(ad.get("structures"))
    L.append(f"AD SHEET {ad['agreement']}  (format {SHEET_FORMAT}, read {ad['source']['read_on']} by code from the ECMS guest copy)")
    L.append(f"OWNER: {ad['owner']}  |  {plain(ad.get('org'))}")
    L.append(f"TITLE: {plain(ad.get('title'))}")
    L.append(f"SERVICE: {' + '.join(services)}  |  TYPE: {plain(ad.get('agreement_type'))}  |  SOI DUE: {plain(ad.get('soi_deadline'))}")
    title = plain(ad.get("title")).lower()
    if not {"CI", "CM"} & set(services) or re.search(r"in-depth inspection|safety inspection|\bnbis\b", title) \
            or (re.match(r"(design|engineering|environmental|survey\w*|geotechnical|traffic|planning)\b", title)
                and not re.search(r"construction (management|inspection)", title)):
        L.append("NOT A CI OR CM AD: the title does not read as construction inspection or construction management.")
    L.append(f"DESIGN-BUILD: {'yes, the ad mentions it' if ad.get('design_build_mentioned') else 'no'}")
    # "Nothing to search" makes the agent answer No Conflict, so it is only for a true open-end ad with no parts.
    unread = not named and ("specific" in plain(ad.get("agreement_type")).lower() or any(p.get("from_text") for p in parts))
    L.append("PROJECTS:" + ("" if named or unread else " none named. Open-end ad: projects come later by work order."))
    strong, sr_exact, weak, design = [], [], [], []

    def add(lst, v):
        v = plain(v)
        if v and v not in lst:
            lst.append(v)

    for i, p in enumerate(parts, 1):
        if not named and not unread:
            break
        label = plain(p.get("label")) or f"Project {i}"
        bits = [] if label.startswith("MPMS") else [label]
        if (p.get("from_text") or unread) and p.get("name"):
            bits.append('"' + plain(p["name"]) + '"')
        if p.get("county"):
            bits.append(plain(p["county"]))
        sr, sec = (p.get("sr") or "").strip(), (p.get("section") or "").strip()
        if sr:
            bits.append(f"SR {sr}" + (f" section {sec}" if sec else ""))
        nums = (p.get("mpms") or []) + (p.get("child_mpms") or [])
        if nums:
            bits.append("MPMS " + ", ".join(nums))
        if p.get("mileposts"):
            _, span = mp_phrases(p["mileposts"])
            bits.append("mileposts " + (f"{span[0]}{span[1]:g} to {span[0]}{span[2]:g}" if span and span[2] > span[1]
                                        else ", ".join(p["mileposts"])))
        place = ", ".join([plain(r) for r in p.get("roads") or []] + [plain(t) + " Township" for t in p.get("townships") or []])
        if place:
            bits.append(place)
        if p.get("design_agreements"):
            bits.append("DESIGNED UNDER " + ", ".join(p["design_agreements"]))
        elif p.get("designer"):
            d = plain(p["designer"]).lower()
            bits.append("DESIGNED " + ("in-house by the owner" if "in house" in d or "in-house" in d else
                                       "by municipality forces" if "municipal" in d else "by a designer the ad does not name"))
        else:
            bits.append("DESIGNER not stated in the ad")
        L.append("  " + " | ".join(bits))
        for a in p.get("design_agreements") or []:
            add(design, a)
        for n in nums:
            add(strong, n)
        exact, route = sr_spellings(sr, sec)
        for e in exact:
            add(sr_exact, e)
        m = re.search(r"SR\s?0*(\d{1,4})", plain(p.get("name")))
        if m and sr and m.group(1) != sr.lstrip("0"):          # the ad wrote two different routes: search both
            for e in sr_spellings(m.group(1), sec)[0]:
                add(sr_exact, e)
        for r in p.get("roads") or []:
            for v in street_spellings(r, f"{p.get('name')} {ad.get('title')}") if p.get("from_text") else [r]:
                add(weak, v)
        for t in p.get("townships") or []:
            add(weak, t + " Township")
    for s in ad.get("structures") or []:
        for v in structure_spellings(s):
            add(strong, v)
    for c in ad.get("ptc_contracts") or []:
        add(strong, c)
    mps = [m for p in parts for m in (p.get("mileposts") or [])]
    mp_terms, rng = mp_phrases(mps)

    L.append("DESIGN AGREEMENTS:" + ("" if design else " none named in the ad."))
    for a in design:
        L.append(f"  {a}: {_prime(a, reg)}" + (prime_note(a, reg.get(a)) if prime_note else ""))
    if ad.get("designer_quote"):
        L.append('DESIGNER LINE IN THE AD: "' + plain(ad["designer_quote"])[:400] + '"')
    L.append("SEARCH LIST. Search each term as an exact phrase, in file names and file contents."
             + ("" if strong or design or sr_exact or mp_terms or weak or unread else " Nothing to search: the ad names no project."))
    if unread and not (strong or design or sr_exact or mp_terms or weak):
        L.append("  THE CODE FOUND NO TERM IN THIS AD, BUT THE AD IS FOR A PROJECT. This sheet cannot support No Conflict. "
                 "Answer Potential Conflict: a person must read the ad and search by hand.")
    if strong or design:
        L.append("  A numbers (a hit ties a file to this ad): " + "  ".join(f'"{t}"' for t in strong + design))
    if sr_exact:
        L.append("  B route-section (same strength as A): " + "  ".join(f'"{t}"' for t in sr_exact))
    if mp_terms:
        L.append("  C mileposts (a hit counts only inside a Turnpike job): " + "  ".join(f'"{t}"' for t in mp_terms))
    if weak:
        L.append("  D names (weak: counts only if the same file or job folder also has an A, B or C term, "
                 "or the ad has no A/B/C project number): " + "  ".join(f'"{t}"' for t in weak))
    numbers = [t for t in strong + design if re.fullmatch(r"[ELT]\d{5}|\d{5,6}", t)] + list(ad.get("structures") or [])
    if extra:
        L += extra(ad, numbers, rng)
    for w in ad.get("warnings") or []:
        L.append("READER NOTE: " + plain(w))
    for k in re.finditer(r"[^.]*(own work and services|cannot participate as a member)[^.]*\.", plain(ad.get("text"))):
        L.append('AD CONFLICT WORDING: "' + k.group(0).strip()[:400] + '"')
    L.append(f"NOT SEARCHED: \"{ad['agreement']}\" itself. Files named with it are the bidder's own pursuit of this ad, not earlier work.")
    L.append("END OF SHEET")
    return "\n".join(L) + "\n"


OPEN_LISTS = (("PennDOT inspection", "AGR_TYPE_OF_SERVICE_CODE=02", "STATE"),
              ("PennDOT construction management", "AGR_TYPE_OF_SERVICE_CODE=03", "STATE"),
              ("Turnpike", "AGR_TYPE_OF_SERVICE_CODE=04", "PTC"),
              ("Municipal inspection", "AGR_TYPE_OF_SERVICE_CODE=02", "MUNICIPAL"))


def open_ads(guest=None):
    """The inspection, management and Turnpike ads open on ECMS now. Four slow guest requests."""
    g = guest or ecms.Guest()
    if not g.entered:
        g.get("SVCOMLogin?action=login&anonymous=true")
        g.entered = True
    tail = ("&SOI_DEADLINE_DATE_SEARCH_DIRECTION=00&SOI_DEADLINE_DATE_UNITS=10&SOI_DEADLINE_DATE_UNIT_CODE=04"
            "&SORT_BY_CODE=01&IS_EXPRESS_SEARCH=true&ADV_SEARCH_TYPE=")
    out = []
    for label, code, kind in OPEN_LISTS:
        page = g.get("SVADVSearch?action=search&" + code + tail + kind).decode("latin-1")
        for agr, row in ecms._reg_rows_any(page):
            if agr not in [o["agreement"] for o in out]:
                out.append({"agreement": agr, "list": label, "title": row[0] if row else "", "soi": row[1] if len(row) > 1 else ""})
    return out


def expired(out_dir, today=None):
    """Sheets whose SOI date passed more than KEEP_DAYS ago. Returned, not deleted."""
    today = today or date.today()
    old = []
    for p in glob.glob(os.path.join(out_dir, "*.txt")):
        with open(p, encoding="ascii", errors="replace") as f:
            m = re.search(r"SOI DUE: (\d\d)/(\d\d)/(\d{4})", f.read(600))
        if m and (today - date(int(m.group(3)), int(m.group(1)), int(m.group(2)))).days > KEEP_DAYS:
            old.append(p)
    return old
