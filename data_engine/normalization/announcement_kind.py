"""Plain-word labels for exchange announcements, to search and read them by.

``describe`` turns NSE's filing language into a kind ("New order or contract"), a shorter text and a
``routine`` flag for paperwork that rarely says anything about the business. The stored text is never
changed, and an unknown subject keeps its own words and is never called routine.
"""

from __future__ import annotations

import re

# First match wins, so narrow patterns come before broad ones. (pattern, label, routine)
_KINDS: list[tuple[str, str, bool]] = [
    (r"newspaper", "Newspaper notice", True),
    (r"trading window", "Trading window for insiders", True),
    (r"(loss|duplicate|lost).*certificate|certificate.*(loss|duplicate|lost)", "Lost share certificate", True),
    (r"depositories and participants|reg(ulation)?\.? ?74", "Routine certificate", True),
    (r"\bes[oa]p|\besos\b|\besps\b|stock option", "Shares for employees", True),
    (r"book closure|record date", "Record date", False),
    (r"analyst|institutional investor|con\.? ?call|earnings call", "Investor meeting or call", False),
    (r"investor presentation", "Investor presentation", False),
    (r"financial result|quarterly result|unaudited result|audited result", "Financial results", False),
    (r"dividend", "Dividend", False),
    (r"bonus|stock split|sub-?division", "Bonus or share split", False),
    (r"buy-?back", "Share buyback", False),
    (r"credit rating|revision in rating", "Credit rating", False),
    (r"bagging|receiving of order|award(ing)? of order|orders?/contracts?|letter of award", "New order or contract", False),
    (r"insolvency|resolution plan|liquidation", "Insolvency", False),
    (r"fraud|default", "Fraud or default", False),
    (r"litigation|dispute|penalt|action\(?s?\)? (initiated|taken)|orders? passed", "Legal or regulator action", False),
    (r"acquisition|merger|demerger|amalgamation|arrangement|sale or disposal|joint venture", "Deal or restructuring", False),
    (r"directors?/kmp", "Change in management or auditor", False),     # one NSE heading for all of them
    (r"auditor", "Change of auditor", False),
    (r"resignation|appointment|cessation|change in (management|director)|key managerial|demise", "Change in management", False),
    (r"rais(ing|e) of funds?|fund rais|allotment|rights issue|preferential|issuance of securities|qualified institution",
     "Raising money", False),
    (r"disruption", "Work disrupted", False),
    (r"commencement|commercial production|capacity addition", "Start or delay of operations", False),
    (r"shareholders? meeting|annual general|extra-?ordinary general|postal ballot|\b[ae]gm\b", "Shareholder meeting", False),
    (r"outcome of board", "Board meeting result", False),
    (r"board meeting", "Board meeting", False),
    (r"spurt|clarification|price movement", "Answer to an exchange query", False),
    (r"press release|media release", "Press release", False),
]
_KINDS_RE = [(re.compile(p, re.I), label, routine) for p, label, routine in _KINDS]
_LEGAL_REF = re.compile(r"\s*\((?:sub-?\s?para|para|reg(?:ulation)?|schedule)[^)]*\)", re.I)
_INFORMED = re.compile(r"^.{0,200}?\bhas (?:informed|submitted to) the exchange\s*(?:about|regarding|that|,)?\s*", re.I)


def describe(subject: str | None, detail: str | None) -> dict:
    """{kind, routine, text}. ``text`` is None when it would only repeat the kind or the subject."""
    subj = _LEGAL_REF.sub("", subject or "").strip()
    text = _LEGAL_REF.sub("", _INFORMED.sub("", detail or "")).strip(" .")
    if len(text) > 1 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1].strip(" .")
    kind, routine = subj or "Announcement", False
    # The subject decides. Only a vague one ("Updates") is read together with the text, and then only
    # for the label: paperwork is called routine by its subject alone.
    for source, from_subject in ((subj, True), (text, False)):
        hit = next(((label, r) for p, label, r in _KINDS_RE if p.search(source)), None)
        if hit and (from_subject or (not hit[1] and re.fullmatch(r"(general )?updates?|", subj, re.I))):
            kind, routine = hit[0], hit[1] and from_subject
            break
    if text:
        text = text[0].upper() + text[1:]
    if text.lower() in (kind.lower(), ""):
        text = ""
    return {"kind": kind, "routine": routine, "text": text or None}
