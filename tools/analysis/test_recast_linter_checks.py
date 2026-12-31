"""Unit tests for the toolgrad RecastLinter checks (loops 14/17).

Covers the answer-free checks added for recast QA: normalization
self-consistency, cross-section magnitude, plausible yield, and re-surfacing
MadGraph generation warnings. The linter never consults the reference.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.analysis.recast_linter import RecastLinterTool


def _hist(d, name, values):
    os.makedirs(os.path.join(d, "results"), exist_ok=True)
    p = os.path.join(d, "results", name)
    json.dump({"dependent_variables": [{"values": [{"value": v} for v in values]}]}, open(p, "w"))
    return os.path.join("results", name)


def _checks(out):
    return {c["name"]: c for c in json.loads(out)["checks"]}


def test_normalization_consistency_flags_1000x():
    d = tempfile.mkdtemp()
    h = _hist(d, "h.json", [0.00058, 0.0013, 0.0017, 0.0024])  # 1000x too small
    out = RecastLinterTool(histogram_path=h, cross_section_pb=0.02988,
                           n_generated=50000, luminosity_fb=35.9,
                           raw_selected_total=276, base_directory=d)._run()
    c = _checks(out)["normalization_consistency"]
    assert c["status"] == "fail" and "1000" in c["message"] or "pb->fb" in c["message"]


def test_normalization_consistency_passes_correct():
    d = tempfile.mkdtemp()
    h = _hist(d, "h.json", [0.58, 1.3, 1.7, 2.4])
    out = RecastLinterTool(histogram_path=h, cross_section_pb=0.02988,
                           n_generated=50000, luminosity_fb=35.9,
                           raw_selected_total=276, base_directory=d)._run()
    assert _checks(out)["normalization_consistency"]["status"] == "pass"


def test_cross_section_magnitude_warns_tiny():
    d = tempfile.mkdtemp()
    h = _hist(d, "h.json", [1e-6, 2e-6])
    out = RecastLinterTool(histogram_path=h, cross_section_pb=1e-7,
                           n_generated=50000, luminosity_fb=35.9, base_directory=d)._run()
    assert _checks(out)["cross_section_magnitude"]["status"] == "warn"


def test_plausible_yield_warns_tiny_total():
    d = tempfile.mkdtemp()
    h = _hist(d, "h.json", [1.1e-6, 1.8e-6, 1.3e-5])  # normalized, ~0 total
    out = RecastLinterTool(histogram_path=h, cross_section_pb=1e-7,
                           n_generated=50000, luminosity_fb=35.9, base_directory=d)._run()
    assert _checks(out)["plausible_yield"]["status"] == "warn"


def test_generation_warnings_resurfaced():
    d = tempfile.mkdtemp()
    h = _hist(d, "h.json", [0.5, 1.0])
    mg = os.path.join(d, "mg_manifest.json")
    json.dump({"warnings": ["No spectrum was set ... stock/DEFAULT masses"],
               "outputs": {"spectrum_bsm": {"1000021": 1500.0}}}, open(mg, "w"))
    out = RecastLinterTool(histogram_path=h, madgraph_manifest_path="mg_manifest.json",
                           base_directory=d)._run()
    c = _checks(out)["generation_warnings"]
    assert c["status"] == "fail" and "DEFAULT" in c["message"]


def test_no_madgraph_manifest_no_genwarn_check():
    d = tempfile.mkdtemp()
    h = _hist(d, "h.json", [0.5, 1.0])
    out = RecastLinterTool(histogram_path=h, base_directory=d)._run()
    assert "generation_warnings" not in _checks(out)


def test_reads_normalized_histogram_output():
    """NormalizedHistogramTool's own output_path JSON is read (normalized_counts);
    before 2026-12-30 it gave "could not parse" and normalization went unchecked."""
    from tools.analysis.histogram import NormalizedHistogramTool
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "ev.jsonl"), "w") as fh:
        for pt in (120.0, 130.0, 950.0, 400.0):
            fh.write(json.dumps({"data": {"electrons": [
                {"pt": pt, "eta": 0.0, "phi": 0.0, "m": 0.0,
                 "px": pt, "py": 0.0, "pz": 0.0, "E": pt}]}}) + "\n")
    h = json.loads(NormalizedHistogramTool(base_directory=d).execute(
        input_files=["ev.jsonl"], object="electrons", variable="pt", index=0,
        bins=10, range_min=0.0, range_max=1000.0, cross_section_pb=0.003787425,
        luminosity_fb=1.0, n_generated=4, output_path="plots/ele_pt.json"))
    assert h["status"] == "ok" and h["output_path"] == "plots/ele_pt.json", h
    common = dict(histogram_path="plots/ele_pt.json", n_generated=4,
                  luminosity_fb=1.0, raw_selected_total=4, base_directory=d)
    c = _checks(RecastLinterTool(cross_section_pb=0.003787425, **common)._run())
    assert c["normalization_applied"]["status"] == "pass", c
    assert c["normalization_consistency"]["status"] == "pass", c
    # the linter told a cross section 1000x the histogram's: flagged
    c = _checks(RecastLinterTool(cross_section_pb=3.787425, **common)._run())
    assert c["normalization_consistency"]["status"] == "fail", c
    # a summary JSON without either format is still not a histogram
    json.dump({"median": 976.4}, open(os.path.join(d, "plots", "summary.json"), "w"))
    c = _checks(RecastLinterTool(**dict(common, histogram_path="plots/summary.json",
                                        cross_section_pb=0.003787425))._run())
    assert c["normalization_applied"]["status"] == "warn", c
    assert "normalized_counts" in c["normalization_applied"]["message"], c


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); print(f"[ok] {name}")
    print("all recast_linter check tests passed")
