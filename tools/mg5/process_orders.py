"""
# process_orders.py is a part of the HEPTAPOD package.
# Copyright (C) 2025 HEPTAPOD authors (see AUTHORS for details).
# HEPTAPOD is licensed under the GNU GPL v3 or later, see LICENSE for details.
# Please respect the MCnet Guidelines, see GUIDELINES for details.

Where MG5 puts the coupling orders of a decay-chain process line, and which
orders it chose itself.

MG5_aMC 2.9.18 (madgraph_interface.extract_decay_chain_process) reads a
decay-chain line piece by piece. The production is the text before the first
comma; each decay is the text up to the next comma or closing parenthesis. Two
of its rules move an order away from where it was written:

  * A one-step decay in parentheses, `(A > b c)`, has its parentheses removed,
    so text written after them belongs to it: in
    `p p > S1m13 S1m13*, (S1m13 > u e-), (S1m13* > u~ e+) QCD=2` the QCD=2
    restricts the decay S1m13* > u~ e+ only, and the production is generated
    with the orders MG5 picks itself (the lowest WEIGHTED).
  * After a decay chain in parentheses that has its own decays,
    `(t > b w+, w+ > e+ ve)`, the text up to the next comma is dropped.

Orders after `@N` are the whole process's and are not moved. Checked on LPC
with MG5 2.9.18 on 2026-12-30 (tools/mg5/test_files/logs/
mg5_2_9_18_order_placement.txt):
`p p > t t~, (t > b w+), (t~ > b~ w-) QCD=0` gives "Trying process:
t~ > b~ w- QCD=0" and generates the production at WEIGHTED<=2; with
`(t~ > b~ w-, w- > e- ve~) QCD=0` no process gets QCD=0.
"""
import os
import re
from typing import Any, Dict, List, Optional

# An MG5 coupling-order constraint: QCD=2, QED<=2, NP==1, NP>0, QCD^2<=4.
_ORDER_RE = re.compile(r"(?<![\w^])([A-Za-z]\w*)(\^2)?\s*(==|<=|>=|=|<|>)\s*(-?\d+)")
_LEAD_RE = re.compile(r"^\s*(generate|add\s+process)\s+", re.I)
_PROC_NUMBER_RE = re.compile(r"@\s*\d+")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _split(line: str):
    """(lead, body, tail): `generate `/`add process `, the process text, and
    the rest from `@N` on (orders there are the whole process's). A comment
    is dropped."""
    text = line.split("#")[0].rstrip()
    lead = _LEAD_RE.match(text)
    lead_text = lead.group(0) if lead else ""
    text = text[len(lead_text):]
    m = _PROC_NUMBER_RE.search(text)
    cut = m.start() if m else len(text)
    return lead_text, text[:cut], text[cut:]


def _scan(body: str) -> List[Dict[str, Any]]:
    """Each group of orders written after a closing parenthesis, with the
    spans they occupy in `body`."""
    found = []
    stack: List[int] = []
    for i, ch in enumerate(body):
        if ch == "(":
            stack.append(i)
            continue
        if ch != ")" or not stack:
            continue
        start = stack.pop()
        # Only a top-level decay, where a decay starts (after a comma): an
        # order after it was meant for the production or the whole process.
        if stack or body[:start].rstrip()[-1:] != ",":
            continue
        rest = body[i + 1:]
        stop = min([k for k in (rest.find(","), rest.find(")")) if k >= 0] or [len(rest)])
        matches = list(_ORDER_RE.finditer(rest[:stop]))
        if not matches:
            continue
        group = " ".join(body[start + 1:i].split())
        found.append({
            "orders": [m.group(0).replace(" ", "") for m in matches],
            "after": f"({group})",
            "applies_to": None if "," in group else group,
            "spans": [(i + 1 + m.start(), i + 1 + m.end()) for m in matches],
        })
    return found


def misplaced_orders(line: str) -> List[Dict[str, Any]]:
    """The coupling orders a decay-chain line writes after the closing
    parenthesis of a top-level decay: [{"orders": [...], "after": "(...)", "applies_to": decay or
    None}]. applies_to is the decay MG5 gives them to, None when it drops
    them. [] for a line without such orders."""
    return [{k: v for k, v in f.items() if k != "spans"}
            for f in _scan(_split(line)[1])]


def corrected_line(line: str) -> Optional[str]:
    """The line with each order written after a closing parenthesis moved to
    the production, before the first comma. None when nothing moves."""
    lead, body, tail = _split(line)
    found = _scan(body)
    if not found:
        return None
    spans = sorted(s for f in found for s in f["spans"])
    kept, last = [], 0
    for a, b in spans:
        kept.append(body[last:a])
        last = b
    kept.append(body[last:])
    text = "".join(kept)
    comma = text.index(",")
    moved = " ".join(o for f in found for o in f["orders"])
    new = f"{text[:comma].rstrip()} {moved}{text[comma:]}"
    new = re.sub(r"\s+([,)])", r"\1", " ".join(new.split()))
    return " ".join(f"{lead}{new} {tail}".split())


def production_orders(line: str) -> List[str]:
    """The names of the orders that bound the production: those before the
    first comma, and those after `@N` (the whole process's)."""
    _, body, tail = _split(line)
    core = body.split(",")[0]
    return sorted({m.group(1).upper() for m in _ORDER_RE.finditer(core + " " + tail)})


def model_orders(model_dir: Optional[str]) -> List[str]:
    """The coupling orders a UFO's coupling_orders.py defines; [] when it
    cannot be read."""
    if not model_dir:
        return []
    try:
        with open(os.path.join(model_dir, "coupling_orders.py"), errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    return sorted({n.upper() for n in re.findall(
        r"CouplingOrder\(\s*name\s*=\s*['\"](\w+)['\"]", text)})


def unbounded_note(lines: List[str], model_dir: Optional[str]) -> Optional[Dict[str, Any]]:
    """When a production names some orders and leaves others of the model
    free: {"production_orders_unbounded": [...], "unbounded_note": ...}."""
    known = model_orders(model_dir)
    free = set()
    for ln in lines:
        bounded = production_orders(ln)
        if bounded and known:
            free.update(o for o in known if o not in bounded)
    if not free:
        return None
    names = ", ".join(sorted(free))
    example = "NP" if "NP" in free else sorted(free)[0]
    return {"production_orders_unbounded": sorted(free),
            "unbounded_note": (
                f"The production bounds some coupling orders and leaves {names} "
                "free: MG5 then keeps every diagram with any power of them. To "
                "leave out diagrams with a coupling (a t-channel exchange in pair "
                f"production), bound its order too (e.g. {example}=0) and compare "
                "the diagram counts in subprocesses.")}


def describe(line: str) -> Optional[str]:
    """What MG5 does with the orders of `line` written after a parenthesis,
    as one sentence per group. None when there are none."""
    found = misplaced_orders(line)
    if not found:
        return None
    parts = []
    for f in found:
        orders = " ".join(f["orders"])
        if f["applies_to"]:
            parts.append(
                f"`{orders}` follows `{f['after']}`: MG5 removes the parentheses of a "
                f"one-step decay, so it applies {orders} to the decay "
                f"`{f['applies_to']}` only")
        else:
            parts.append(
                f"`{orders}` follows `{f['after']}`, a decay chain with its own "
                f"decays: MG5 drops the text after its parenthesis, so {orders} "
                "applies to nothing")
    return (f"In `{' '.join(line.split())}`, " + "; ".join(parts) + ". The production "
            "gets no coupling order from it: MG5 picks the lowest WEIGHTED order "
            "itself, which keeps every diagram whose couplings add up to that weight.")


ADVICE = (
    "Write an order meant for the production right after it, before the first "
    "comma (`p p > X X~ QCD=2, (X > a b), ...`), or one for the whole process "
    "after `@N` (`... @1 QCD=2`); one meant for a decay goes inside its "
    "parentheses (`(X > a b QCD=0)`). A bound on one order leaves the others "
    "free: QCD=2 alone still allows diagrams with a new-physics coupling (a "
    "t-channel exchange in pair production); bound that order too (NP=0) to "
    "exclude them."
)


def order_report(log_text: str, limit: int = 40) -> Dict[str, Any]:
    """The subprocesses MG5's log reports with their diagram counts, and the
    WEIGHTED orders MG5 chose itself for the production. Reads its
    "Trying coupling order WEIGHTED<=N: WEIGTHED IS ..." (MG5's spelling),
    "Trying process: ..." and "Process has N diagrams" lines."""
    subprocesses = []
    chosen: Dict[str, Dict[str, Any]] = {}
    definition = None
    pending = None
    for raw in _ANSI_RE.sub("", log_text or "").splitlines():
        ln = raw.strip()
        if ln.startswith("INFO:"):
            ln = ln[5:].strip()
        m = re.match(r"Trying coupling order (WEIGHTED<=\d+):\s*WEIG\w*\s+IS\s+(.+)$", ln, re.I)
        if m:
            definition = m.group(2).strip()
            continue
        m = re.match(r"Trying process:\s*(.+)$", ln)
        if m:
            pending = " ".join(m.group(1).split())
            continue
        m = re.match(r"Process has (\d+) diagrams?", ln)
        if m and pending:
            subprocesses.append({"process": pending, "diagrams": int(m.group(1))})
            w = re.search(r"WEIGHTED<=\d+", pending)
            if w and "@" in pending:
                entry = chosen.setdefault(w.group(0), {"weighted": w.group(0),
                                                       "definition": definition,
                                                       "processes": 0})
                entry["processes"] += 1
            pending = None
    out: Dict[str, Any] = {"subprocesses": subprocesses[:limit]}
    if len(subprocesses) > limit:
        out["subprocesses_not_listed"] = len(subprocesses) - limit
    if chosen:
        out["orders_chosen_by_mg5"] = list(chosen.values())
        out["orders_note"] = "; ".join(
            f"MG5 chose {c['weighted']} for {c['processes']} production "
            f"subprocess(es) itself, with WEIGHTED = {c['definition'] or '?'}: it "
            "keeps every diagram whose orders add up to at most that, whatever "
            "couplings make it up" for c in chosen.values()) + (
            ". To leave out diagrams with a coupling (a t-channel exchange in pair "
            "production), bound its order on the production (e.g. NP=0) and "
            "compare the diagram counts.")
    return out
