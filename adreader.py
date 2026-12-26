"""Reads an ECMS advertisement PDF and pulls out the fields a conflict check needs.

No AI is used. Every value is found with a pattern and carries the line of the
ad it came from (the "quote"), so a person can check it against the PDF.
Anything the reader is unsure about goes into "warnings"; the screens let the
person correct every field.
"""
import hashlib
import re
from datetime import date

import pymupdf

AGR = r"[ETL]\d{5}"
# The ECMS menu that is printed at every page break. The line after "logout"
# is the name of whoever was signed in, so the whole block is removed.
_CHROME = re.compile(
    r"Engineering and Construction\s*\nManagement System\s*\n.*?\blogout\s*\n[^\n]*\n",
    re.S,
)


def pdf_text(data: bytes) -> tuple[str, int]:
    doc = pymupdf.open(stream=data, filetype="pdf")
    pages = [pg.get_text() for pg in doc]
    return "\n".join(pages).replace("\x00", ""), len(pages)


def _clean(text: str) -> str:
    text = _CHROME.sub("\n", text)
    return "\n".join(ln.rstrip() for ln in text.splitlines())


def _field(text: str, label: str) -> dict:
    m = re.search(rf"^{label}:[ \t]*(.*)$", text, re.M)
    if not m:
        return {"value": "", "quote": ""}
    return {"value": m.group(1).strip(), "quote": m.group(0).strip()}


def _between(text: str, start: str, end: str) -> str:
    m = re.search(rf"^{start}\s*$(.*?)^{end}\s*$", text, re.M | re.S)
    return m.group(1).strip() if m else ""


def _uniq(items):
    seen, out = set(), []
    for it in items:
        k = it.lower() if isinstance(it, str) else it
        if it and k not in seen:
            seen.add(k)
            out.append(it)
    return out


def _mpms(block: str) -> list[str]:
    return _uniq(re.findall(r"(?:MPMS|ECMS)\s*#?\s*(\d{5,6})\b", block))


_ROADWORD = r"(?:Road|Rd|Pike|Street|Avenue|Highway|Lane|Drive|Trail|Parkway|Boulevard)"


def _roads(block: str) -> list[str]:
    out = [m.strip() for m in re.findall(r"SR\s?\d{1,4}\s*\(([^)]{3,60})\)", block)]
    out += [m.strip() for m in re.findall(rf"\(([^()]{{3,50}}\b{_ROADWORD})\)", block)]
    return _uniq(out)


def _routes(block: str) -> list[str]:
    return _uniq("SR " + m for m in re.findall(r"\bSR\s?(\d{3,4})\b", block))


def _townships(block: str) -> list[str]:
    found = re.findall(r"\b((?:[A-Z][a-z]+\s){1,3})Township\b", block)
    skip = {"In", "The", "And", "Of"}
    out = []
    for f in found:
        words = [w for w in f.split() if w not in skip]
        if words:
            out.append(" ".join(words))
    return _uniq(out)


# Street names in running text. Used only when an ad leaves its location table blank.
_STREETS = re.compile(r"\b((?:[NSEW]\. )?(?:[A-Z][a-z]+ ){1,3})"
                      r"(Street|Avenue|Road|Pike|Boulevard|Drive|Lane|Highway|Parkway)\b")
_NOT_NAMES = {"The", "From", "To", "On", "Along", "At", "And", "Of", "In", "Between", "Near", "Provide", "Extend",
              "Districtwide", "Various", "Countywide", "State", "Interstate"}
_FULL_DIR = {"N.": "North", "S.": "South", "E.": "East", "W.": "West"}
_COMMON = {"North", "South", "East", "West", "Main", "Market", "High", "Front", "Church", "State", "Center",
           "Water", "Park", "Mill", "First", "Second", "Third", "Fourth", "Fifth", "Railroad", "School"}


def _streets(text: str, title: str) -> list[str]:
    """Named streets. A one-word common name (East Street, Main Street) is in half of all files, so it is
    kept only when the ad's own title or part name uses it."""
    out = []
    for words, kind in _STREETS.findall(text):
        w = [_FULL_DIR.get(x, x) for x in words.split()]
        while w and w[0] in _NOT_NAMES:
            w.pop(0)
        if w and not (len(w) == 1 and w[0] in _COMMON and not re.search(rf"\b{w[0]} {kind}\b", title)):
            out.append(" ".join(w + [kind]))
    return _uniq(out)


def _from_text(part: dict, title: str, ad_title: str) -> None:
    """The location table is blank ("No records found." or "--/--"): take the route, section, project number
    and streets from the part name, the description and the ad title. Seen in E06888 and L00994."""
    head = part["name"] + " \n " + title
    text = head + " \n " + part["description"]
    part["from_text"] = True
    if not part["mpms"] and not part["child_mpms"]:
        part["mpms"] = _uniq(re.findall(r"\((\d{5,6})\)", head))
    route = r"\b(?:SR|S\.R\.|State Route)\s*0*(\d{1,4})"
    m = (re.search(route + r",?\s*(?:Section|Sec\.?)\s*([A-Z0-9]{2,5})\b", text, re.I)
         or re.search(route + r"\s*[-/]\s*([A-Z0-9]{2,5})\b", text) or re.search(route + r"\b()", head, re.I))
    if m and m.group(1).strip("0"):             # SR0000 means districtwide, not a route
        part["sr"], part["section"] = m.group(1), m.group(2).upper()
    part["roads"] = _uniq(part["roads"] + _streets(text, head + " " + ad_title))


def _part_blocks(body: str):
    marks = list(re.finditer(r"^\s*Part (\d+)\s*$", body, re.M))
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        yield m.group(1), body[m.end():end]


def _parse_part(no: str, block: str) -> dict:
    stop = re.search(r"^(Selection Criteria|Questions and Responses)\s*$", block, re.M)
    if stop:
        block = block[: stop.start()]
    county = sr = section = ""
    loc = re.search(r"(?:State )?Route/Section\s*\n\s*(.+?)\s*\n\s*(\S+)\s*\n", block)
    if loc:
        county = loc.group(1).strip()
        if "/" in loc.group(2):
            sr, section = (v if re.search(r"\w", v) else "" for v in loc.group(2).split("/", 1))   # "--/--" is blank
    name = re.search(r"^Part Name:\s*(.*)$", block, re.M)
    desc = re.search(r"^Project Description:\s*(.*?)(?=^Anticipated NTP|^Project Time|\Z)", block, re.M | re.S)
    desc_text = " ".join(desc.group(1).split()) if desc else ""
    child = re.findall(r"child project is (?:MPMS|ECMS)\s*#?\s*(\d{5,6})", block, re.I)
    mpms = _mpms(block)
    part = {
        "label": f"Part {no}",
        "county": county,
        "sr": sr.lstrip("0") or sr,
        "section": section,
        "name": name.group(1).strip() if name else "",
        "mpms": [m for m in mpms if m not in child],
        "child_mpms": _uniq(child),
        "roads": _roads(block),
        "townships": _townships(block),
        "mileposts": [],
        "description": desc_text,
        "designer": "",
        "design_agreements": [],
        "quote": (name.group(0).strip() if name else ""),
    }
    if part["name"] and sr:
        # Quirk seen in E06807: the part name says SR4017 while the route line says 4037.
        named = re.search(r"SR\s?0*(\d{1,4})", part["name"])
        if named and named.group(1) != part["sr"]:
            part["warning"] = (
                f"The part name says SR {named.group(1)} but the route line says {sr}. Check which is right."
            )
    return part


def _designer(text: str) -> tuple[list[dict], str]:
    """Returns (rows, quote). Each row ties an MPMS (or '' for all parts) to who designed it."""
    m = re.search(r"^(Design (?:work |for (?:this|these|the) projects? (?:was|were|is|has been|is being) (?:performed|prepared|completed|done|provided)\b).*?)(?=^All questions and answers|^Questions and Responses|\Z)", text, re.M | re.S)
    if not m:
        s = re.search(r"[^.\n]*\bdesigner\b[^.]*\.", text, re.I)
        if s:
            return [{"mpms": "", "kind": "not named", "agreements": [], "quote": " ".join(s.group(0).split())}], " ".join(s.group(0).split())
        return [], ""
    quote = m.group(1).strip()
    rows = []
    for ln in quote.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        low = ln.lower()
        agrs = re.findall(AGR, ln)
        pair = re.match(r"^(\d{5,6})\s*[-–—]\s*(.+)$", ln)
        if pair:
            who = pair.group(2).strip()
            kind = "agreement" if re.search(AGR, who) else ("in-house" if "house" in who.lower() else "other")
            rows.append({"mpms": pair.group(1), "kind": kind, "agreements": re.findall(AGR, who), "quote": ln})
            continue
        mp = re.search(r"(?:MPMS|ECMS)\s*#?\s*(\d{5,6})", ln)
        if agrs:
            rows.append({"mpms": mp.group(1) if mp else "", "kind": "agreement", "agreements": agrs, "quote": ln})
        elif "in-house" in low or "in house" in low:
            rows.append({"mpms": mp.group(1) if mp else "", "kind": "in-house", "agreements": [], "quote": ln})
        elif "municipal" in low:
            rows.append({"mpms": mp.group(1) if mp else "", "kind": "municipal", "agreements": [], "quote": ln})
    if not rows:                                # "performed through open end City design contracts"
        rows.append({"mpms": "", "kind": "not named", "agreements": [], "quote": " ".join(quote.split())})
    return rows, quote


def _services(text: str) -> list[str]:
    low = text.lower()
    out = []
    if "construction inspection" in low or "inspection services" in low:
        out.append("ci")
    if "construction management" in low:
        out.append("cm")
    if "constructability" in low:
        out.append("constructability")
    if re.search(r"\bsurvey(ing)?\b", low) and "construction management" in low:
        out.append("survey")
    return out


def read_ad(data: bytes, filename: str = "") -> dict:
    raw, pages = pdf_text(data)
    guest = "logged in as Anonymous" in raw
    text = _clean(raw)
    warnings = []
    if not guest:
        warnings.append(
            "This copy does not say 'logged in as Anonymous'. It may carry a signed-in person's name. "
            "It is fine to check, but keep it out of any shared folder or repository."
        )

    lines = [ln for ln in text.splitlines() if ln.strip()]
    title_lines = []
    for ln in lines:
        if ln.strip() == "Special Comments":
            break
        title_lines.append(ln.strip())
    title = " ".join(title_lines[:3])

    special = _between(text, "Special Comments", "General")
    org = _field(text, "Initiating Organization")
    if not org["value"]:
        org = _field(text, "Initiating Business Partner")
    agr_line = re.search(rf"^Agreements:\s*({AGR})\s+(.*?)(?=^\s*$|^\s*\*)", text, re.M | re.S)
    agreement = agr_line.group(1) if agr_line else ""
    agr_title = " ".join(agr_line.group(2).split()) if agr_line else ""
    if not agreement:
        warnings.append("No agreement number was found. Type it in.")

    if "Turnpike" in org["value"]:
        owner = "PTC"
    elif "Business Partner" in org["quote"]:
        owner = "Municipal"
    else:
        owner = "PennDOT"

    body_start = re.search(r"^Services\s*$", text[text.find("Agreements:"):] if "Agreements:" in text else text, re.M)
    body = text[text.find("Agreements:") + body_start.end():] if body_start and "Agreements:" in text else text
    body_end = re.search(r"^Selection Criteria\s*$", body, re.M)
    scope = body[: body_end.start()] if body_end else body

    parts = [_parse_part(no, blk) for no, blk in _part_blocks(body)]
    blank = [p for p in parts if not p["sr"]]
    for p in blank:
        _from_text(p, agr_title if len(parts) == 1 else "", agr_title)
    if len(parts) > 1:                          # a street only the title names belongs to no one part: keep it on all
        known = {r for p in parts for r in p["roads"]}
        for p in blank:
            p["roads"] += [r for r in _streets(agr_title, agr_title) if r not in known]
    if blank:
        warnings.append(f"The ad's location table is blank for {', '.join(p['label'] for p in blank)}. Numbers, route and "
                        "streets were taken from the part name, description and title. Check them.")
    if not parts:
        # Quirk seen in E06804: projects are listed under Special Comments, with no Part lines.
        for ln in special.splitlines():
            m = re.match(r"\s*MPMS\s*#?\s*(\d{5,6})\s*:\s*(.*)$", ln)
            if m:
                srm = re.search(r"SR\s?0*(\d{1,4})", m.group(2))
                parts.append({
                    "label": f"MPMS {m.group(1)}", "county": "", "sr": srm.group(1) if srm else "", "section": "",
                    "name": m.group(2).strip(), "mpms": [m.group(1)], "child_mpms": [], "roads": [], "townships": [],
                    "mileposts": [], "description": ln.strip(), "designer": "", "design_agreements": [],
                    "quote": ln.strip(),
                })
    if not parts:
        # One project described in the Services text (usual for Turnpike ads).
        para = " ".join(scope.split())[:900]
        whole0 = agr_title + "\n" + scope
        parts.append({
            "label": "Project", "county": "", "sr": "", "section": "", "name": agr_title, "mpms": _mpms(scope),
            "child_mpms": [], "roads": _uniq(_roads(whole0) + _routes(whole0)), "townships": _townships(scope), "mileposts": [],
            "description": para, "designer": "", "design_agreements": [], "quote": agr_title,
        })
        cty = re.search(r"\b([A-Z][a-z]+) County\b", scope)
        if cty:
            parts[0]["county"] = cty.group(1) + " County"
        warnings.append("This ad has no Part lines. One project was made from the Services text. Check it.")

    whole = agr_title + "\n" + scope
    mileposts = _uniq(re.findall(r"(?:Milepost|MP)\s*([A-Z]?\d{1,3}(?:\.\d{1,2})?)", whole))
    structures = _uniq(re.findall(r"\b(?:Bridge\s+)?([A-Z]{2}-\d{3})\b", whole) + re.findall(r"\bCounty Bridge \d+\b", whole))
    contracts = _uniq(re.findall(r"\bT-\d{3}\.\d{2}[A-Z]\d{3}-\d-\d{2}\b", whole))
    if owner == "PTC" and parts:
        parts[0]["mileposts"] = mileposts
        if not mileposts:
            warnings.append("Turnpike ad with no milepost found. Add the milepost range by hand.")

    rows, dquote = _designer(text)
    for row in rows:
        for p in parts:
            if not row["mpms"] or row["mpms"] in p["mpms"]:
                p["designer"] = row["quote"] if row["mpms"] else dquote.splitlines()[0]
                p["design_agreements"] = _uniq(p["design_agreements"] + row["agreements"])
                if row["kind"] != "agreement":
                    p["designer_kind"] = row["kind"]
    if not rows:
        warnings.append("No designer line was found in the ad. Who designed the project is not known from the ad.")
    elif rows[0]["kind"] == "not named":
        warnings.append("The ad mentions a designer but does not name one.")
    for p in parts:
        if p.get("warning"):
            warnings.append(f"{p['label']}: {p.pop('warning')}")

    qa = ""
    q = list(re.finditer(r"^Questions and Responses\s*$", text, re.M))
    if q:
        tail = text[q[-1].end():]
        stop = re.search(r"^Contact Information\s*$", tail, re.M)
        qa = (tail[: stop.start()] if stop else tail).strip()
        qa = re.sub(r"^New\s*\n", "", qa).strip()
    contact = ""
    c = re.search(r"^Contact Information\s*$.*?^Org\s*$\s*(.*?)\n(.*?)\n(.*?)\n", text, re.M | re.S)
    if c:
        contact = ", ".join(x.strip() for x in c.groups() if x.strip())

    design_build = bool(re.search(r"design-build", text, re.I))
    return {
        "source": {
            "file": filename, "sha256": hashlib.sha256(data).hexdigest(), "pages": pages,
            "read_on": date.today().isoformat(), "guest_copy": guest,
        },
        "owner": owner,
        "agreement": agreement,
        "agreement_quote": " ".join(agr_line.group(0).split()) if agr_line else "",
        "title": agr_title or title,
        "ad_heading": title,
        "org": org["value"],
        "agreement_type": _field(text, "Agreement Type")["value"],
        "services_requested": _field(text, "Services Requested")["value"],
        "soi_deadline": _field(text, "SOI Deadline")["value"],
        "status": _field(text, "Status")["value"],
        "special_comments": "" if special.lower().startswith("there are no special comments") else special,
        "services": _services(title + "\n" + scope),
        "design_build_mentioned": design_build,
        "parts": parts,
        "designer_quote": dquote,
        "structures": structures,
        "ptc_contracts": contracts,
        "qa": qa,
        "contact": contact,
        "warnings": warnings,
        "text": text,
    }
