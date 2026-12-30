"""
# test_process_orders.py is a part of the HEPTAPOD package.
# Copyright (C) 2025 HEPTAPOD authors (see AUTHORS for details).
# HEPTAPOD is licensed under the GNU GPL v3 or later, see LICENSE for details.
# Please respect the MCnet Guidelines, see GUIDELINES for details.

Where MG5 puts a decay-chain line's coupling orders, and ValidateProcess's
refusal and report.

The logs in test_files/logs were recorded with MG5_aMC 2.9.18 on cmslpcgenmc
on 2026-12-30; the scratch directory's and MG5's paths were replaced by
/work/... and nothing else was edited.
  mg5_2_9_18_order_placement.txt  `import model sm` and six `generate`
      lines placing QCD=0 on the production, after a one-step decay, after a
      decay chain (with and without @1), after @1, and after a decay without
      parentheses.
  mg5_2_9_18_s1_weighted.txt  the converted LO_LQ_S1_runningPtclWidth UFO,
      `generate p p > S1m13 S1m13*, (S1m13 > u e-), (S1m13* > u~ e+)` and
      output: MG5 picks WEIGHTED<=2 for the production (34 diagrams).
  mg5_2_9_18_s1_np0.txt  the same with NP=0 on the production (10 diagrams).
"""
import json
import re
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.mg5.process_orders import (  # noqa: E402
    corrected_line, describe, misplaced_orders, order_report, production_orders,
    unbounded_note)

LOGS = Path(__file__).parent / "test_files" / "logs"
AGENT_LINE = "generate p p > S1m13 S1m13*, (S1m13 > u e-), (S1m13* > u~ e+) QCD=2"


def _tried(log_text):
    """{generate line: ["Trying process: ..." texts]} from an MG5 log."""
    out, current = {}, None
    for ln in re.sub(r"\x1b\[[0-9;]*m", "", log_text).splitlines():
        if ln.startswith("generate "):
            current = ln.strip()
            out[current] = []
        m = re.search(r"Trying process:\s*(.+?)\s*$", ln)
        if m and current:
            out[current].append(" ".join(m.group(1).split()))
    return out


def test_parser_agrees_with_mg5():
    """For each line of the recorded run: where the parser says QCD=0 goes,
    MG5 put it, and the production got it only when the parser says so."""
    tried = _tried((LOGS / "mg5_2_9_18_order_placement.txt").read_text())
    assert len(tried) == 6, list(tried)
    for line, procs in tried.items():
        found = misplaced_orders(line)
        production = [p for p in procs if "@" in p]
        decays = [p for p in procs if "@" not in p]
        on_production = all("QCD=0" in p for p in production)
        if found:
            assert not any("QCD=0" in p for p in production), line
            assert all("WEIGHTED<=2" in p for p in production), line
            target = found[0]["applies_to"]
            got = [d for d in decays if "QCD=0" in d]
            if target is None:
                assert got == [], (line, got)
            else:
                assert got == [f"{target} QCD=0"], (line, got)
        else:
            # The production got QCD=0, or the line is the paren-less form,
            # whose last decay is its own process (not flagged).
            assert on_production or ", t~ > b~ w- QCD=0" in line, (line, procs)
    flagged = [l for l in tried if misplaced_orders(l)]
    assert flagged == [
        "generate p p > t t~, (t > b w+), (t~ > b~ w-) QCD=0",
        "generate p p > t t~, (t > b w+, w+ > e+ ve), (t~ > b~ w-, w- > e- ve~) QCD=0",
        "generate p p > t t~, (t > b w+, w+ > e+ ve), (t~ > b~ w-, w- > e- ve~) QCD=0 @1",
    ], flagged


def test_corrected_line_moves_orders_to_the_production():
    assert corrected_line(AGENT_LINE) == (
        "generate p p > S1m13 S1m13* QCD=2, (S1m13 > u e-), (S1m13* > u~ e+)")
    assert corrected_line(
        "add process p p > t t~, (t > b w+, w+ > e+ ve), (t~ > b~ w-, w- > e- ve~) "
        "QCD=2 QED=2 NP>0 @1 # comment") == (
        "add process p p > t t~ QCD=2 QED=2 NP>0, (t > b w+, w+ > e+ ve), "
        "(t~ > b~ w-, w- > e- ve~) @1")
    assert corrected_line("p p > t t~, (t > b w+), (t~ > b~ w-) QCD^2<=4") == (
        "p p > t t~ QCD^2<=4, (t > b w+), (t~ > b~ w-)")


def test_orders_where_mg5_keeps_them_pass():
    for line in (
        "generate p p > t t~ QCD=0, (t > b w+), (t~ > b~ w-)",
        "generate p p > t t~, (t > b w+), (t~ > b~ w-) @1 QCD=0",
        "generate p p > s1m13 s1m13* QCD=2 QED=0 NP=0, (s1m13 > u e- NP=1), (s1m13* > u~ e+ NP=1)",
        # inside an outer decay: a question about the decays, not flagged
        "generate p p > t t~, (t > b w+, (w+ > e+ ve) QED=1), t~ > b~ w-",
        "generate p p > e+ e- QED=2",
        "generate p p > t t~, (t > b w+) / z",
    ):
        assert misplaced_orders(line) == [] and describe(line) is None, line
        assert corrected_line(line) is None, line


def test_describe_names_the_decay_or_the_drop():
    text = describe(AGENT_LINE)
    assert "applies QCD=2 to the decay `S1m13* > u~ e+` only" in text, text
    text = describe("p p > t t~, (t > b w+, w+ > e+ ve), (t~ > b~ w-, w- > e- ve~) QCD=0")
    assert "drops the text after its parenthesis, so QCD=0 applies to nothing" in text, text


def test_order_report_from_real_logs():
    free = order_report((LOGS / "mg5_2_9_18_s1_weighted.txt").read_text())
    procs = {p["process"]: p["diagrams"] for p in free["subprocesses"]}
    assert sum(procs.values()) == 34, procs
    # The t-channel lepton exchanges: no QCD diagram connects u c~ to S1 S1*.
    assert procs["u c~ > s1m13 s1m13* WEIGHTED<=2 @1"] == 3
    assert free["orders_chosen_by_mg5"] == [
        {"weighted": "WEIGHTED<=2", "definition": "NP+QCD+2*QED", "processes": 9}]
    assert "NP=0" in free["orders_note"]
    np0 = order_report((LOGS / "mg5_2_9_18_s1_np0.txt").read_text())
    procs = {p["process"]: p["diagrams"] for p in np0["subprocesses"]}
    assert sum(procs.values()) == 10 and procs["u u~ > s1m13 s1m13* NP=0 @1"] == 1, procs
    assert "orders_chosen_by_mg5" not in np0 and "orders_note" not in np0
    short = order_report((LOGS / "mg5_2_9_18_s1_weighted.txt").read_text(), limit=3)
    assert len(short["subprocesses"]) == 3 and short["subprocesses_not_listed"] == 8


_COUPLING_ORDERS = """from object_library import all_orders, CouplingOrder
NP = CouplingOrder(name = 'NP', expansion_order = 99, hierarchy = 1)
QCD = CouplingOrder(name = 'QCD', expansion_order = 99, hierarchy = 1)
QED = CouplingOrder(name = 'QED', expansion_order = 99, hierarchy = 2)
"""  # the orders of LO_LQ_S1_runningPtclWidth/coupling_orders.py


def test_unbounded_orders_are_named(tmp_path):
    (tmp_path / "coupling_orders.py").write_text(_COUPLING_ORDERS)
    moved = corrected_line(AGENT_LINE)
    assert production_orders(moved) == ["QCD"]
    note = unbounded_note([moved], str(tmp_path))
    assert note["production_orders_unbounded"] == ["NP", "QED"], note
    assert "NP=0" in note["unbounded_note"]
    assert production_orders("p p > t t~, (t > b w+) @1 QED=0") == ["QED"]
    # Every order bounded, no order on the production, or no model: nothing.
    full = "generate p p > S1m13 S1m13* QCD=2 QED=0 NP=0, (S1m13 > u e-)"
    assert unbounded_note([full], str(tmp_path)) is None
    assert unbounded_note(["generate p p > S1m13 S1m13*, (S1m13 > u e-)"], str(tmp_path)) is None
    assert unbounded_note([moved], None) is None
    np0 = unbounded_note(["generate p p > S1m13 S1m13* NP=0, (S1m13 > u e-)"], str(tmp_path))
    assert np0["production_orders_unbounded"] == ["QCD", "QED"]
    assert "(e.g. QCD=0)" in np0["unbounded_note"], np0


# --- ValidateProcess --------------------------------------------------------
# A fake MG5: records that it ran, prints a recorded log and makes the
# process directory.
_FAKE_MG5 = """#!{python}
import os, sys
open({ran!r}, "a").write(open(sys.argv[1]).read())
sys.stdout.write(open({log!r}).read())
out = [l.split()[1] for l in open(sys.argv[1]) if l.startswith("output ")][0]
os.makedirs(os.path.join(out, "SubProcesses"))
"""


def _tool(tmp_path, log):
    from tools.mg5.validate_process import ValidateProcessTool
    root = tmp_path / "MG5_fake"
    (root / "bin").mkdir(parents=True)
    ran = tmp_path / "ran"
    exe = root / "bin" / "mg5_aMC"
    exe.write_text(_FAKE_MG5.format(python=sys.executable, ran=str(ran), log=str(log)))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    base = tmp_path / "workspace"
    base.mkdir()
    return ValidateProcessTool(mg5_path=str(root), base_directory=str(base)), ran, base


def test_validate_process_refuses_orders_after_a_decay(tmp_path):
    tool, ran, base = _tool(tmp_path, LOGS / "mg5_2_9_18_s1_weighted.txt")
    out = json.loads(tool.execute(process=AGENT_LINE, model="sm"))
    assert out["valid"] is False and out["error"] == "Coupling Order After A Decay", out
    assert out["orders_moved_to_production"] == (
        "generate p p > S1m13 S1m13* QCD=2, (S1m13 > u e-), (S1m13* > u~ e+)")
    assert "NP=0" in out["suggestion"] and "allow_orders_after_decay=True" in out["suggestion"]
    assert not ran.exists() and list(base.iterdir()) == []
    # With the override MG5 runs, and the answer still says where QCD=2 went.
    out = json.loads(tool.execute(process=AGENT_LINE, model="sm",
                                  allow_orders_after_decay=True))
    assert out["valid"] is True and ran.exists(), out
    assert out["warnings"][0].startswith("allow_orders_after_decay=True"), out


def test_validate_process_reports_the_orders_mg5_chose(tmp_path):
    tool, _, _ = _tool(tmp_path, LOGS / "mg5_2_9_18_s1_weighted.txt")
    out = json.loads(tool.execute(
        process="generate p p > S1m13 S1m13*, (S1m13 > u e-), (S1m13* > u~ e+)", model="sm"))
    assert out["valid"] is True and out["total_diagrams"] == 34, out
    assert out["orders_chosen_by_mg5"][0]["weighted"] == "WEIGHTED<=2"
    assert {"process": "u c~ > s1m13 s1m13* WEIGHTED<=2 @1", "diagrams": 3} in out["subprocesses"]


if __name__ == "__main__":
    import tempfile
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            if fn.__code__.co_argcount:
                with tempfile.TemporaryDirectory() as d:
                    fn(Path(d).resolve())
            else:
                fn()
            print(f"[ok] {name}")
    print("all process_orders tests passed")
