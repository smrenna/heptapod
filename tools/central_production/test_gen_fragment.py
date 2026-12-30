#!/usr/bin/env python3
"""
# test_gen_fragment.py is a part of the HEPTAPOD package.
# Copyright (C) 2026 HEPTAPOD authors (see AUTHORS for details).
# HEPTAPOD is licensed under the GNU GPL v3 or later, see LICENSE for details.
# Please respect the MCnet Guidelines, see GUIDELINES for details.

Tests for GenFragmentTool. McM is replaced by a stand-in; no network.

Run with:
    python test_gen_fragment.py
"""

import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

import tools.central_production.gen_fragment as gf
from tools.central_production.gen_fragment import (
    FragmentError, GenFragmentTool, render_fragment)
from tools.central_production.mcm_chain import fragment_reads_lhe


def test_pythia_alone():
    text = render_fragment(["HardQCD:all = on", "PhaseSpace:pTHatMin = 50."])
    compile(text, "f", "exec")
    assert 'cms.EDFilter("Pythia8ConcurrentGeneratorFilter"' in text
    assert "MCTunesRun3ECM13p6TeV.PythiaCP5Settings_cfi" in text
    assert '"HardQCD:all = on"' in text and "comEnergy = cms.double(13600.0)" in text
    assert '"pythia8PSweightsSettings", "processParameters"' in text
    assert not fragment_reads_lhe(text)
    assert "ProductionFilterSequence = cms.Sequence(generator)" in text
    run2 = render_fragment(["Top:gg2ttbar = on"], com_energy_gev=13000.0, concurrent=False)
    assert "MCTunes2017.PythiaCP5Settings_cfi" in run2
    assert 'cms.EDFilter("Pythia8GeneratorFilter"' in run2
    print("[OK] test_pythia_alone")


def test_gridpack_plain_and_powheg():
    text = render_fragment(gridpack="/abs/gp.tar.xz")
    compile(text, "f", "exec")
    assert fragment_reads_lhe(text)
    assert 'args = cms.vstring("/abs/gp.tar.xz")' in text
    assert 'cms.EDFilter("Pythia8ConcurrentHadronizerFilter"' in text
    # no settings: no processParameters at all (an empty one crashes cmsRun)
    assert "processParameters" not in text
    pw = render_fragment(["POWHEG:nFinal = 2"], gridpack="/abs/pw.tar.xz", lhe_scheme="powheg")
    assert "Pythia8PowhegEmissionVetoSettings_cfi" in pw
    assert '"pythia8PowhegEmissionVetoSettings", "processParameters"' in pw
    for kw, words in ((dict(gridpack="/g", lhe_scheme="powheg"), "POWHEG:nFinal"),
                      (dict(gridpack="/g", lhe_scheme="mlm"), "MLM"),
                      (dict(), "needs pythia8_settings"),
                      (dict(settings=["A = 1"], com_energy_gev=7000.0), "no CP5 tune"),
                      (dict(settings=["A = 1"], filters="x = 1"), "ProductionFilterSequence")):
        try:
            render_fragment(**kw)
        except FragmentError as exc:
            assert words in str(exc) + exc.suggestion, (kw, str(exc))
        else:
            raise AssertionError(f"accepted {kw}")
    print("[OK] test_gridpack_plain_and_powheg")


def test_filters_replace_the_default_sequence():
    filt = ('mufilter = cms.EDFilter("MCParticlePairFilter", ParticleID1 = cms.untracked.vint32(13),\n'
            '    ParticleID2 = cms.untracked.vint32(13))\n'
            'ProductionFilterSequence = cms.Sequence(generator * mufilter)')
    text = render_fragment(["Charmonium:all = on"], filters=filt)
    compile(text, "f", "exec")
    assert text.count("ProductionFilterSequence") == 1
    assert "cms.Sequence(generator * mufilter)" in text
    print("[OK] test_filters_replace_the_default_sequence")


def test_tool_writes_and_fetches():
    official = ('import FWCore.ParameterSet.Config as cms\n'
                'externalLHEProducer = cms.EDProducer("ExternalLHEProducer", args = cms.vstring("/cvmfs/x.tar.xz"))\n'
                'generator = cms.EDFilter("Pythia8ConcurrentHadronizerFilter")\n')

    class _Resp:                       # as McM answers (observed 2026-12-14)
        def __init__(self, text, kind="text/plain"):
            self.text, self.headers = text, {"content-type": kind}
        def raise_for_status(self): pass

    answers = {"TOP-Run3Summer22EEwmLHEGS-00001": _Resp(official),
               "TOP-Run3Summer22EEwmLHEGS-09999": _Resp("<!doctype html><html><title>Exception",
                                                       "text/html; charset=utf-8"),
               "TOP-Run3Summer22EENanoAODv12-00001": _Resp("")}
    original = gf.requests.get
    gf.requests.get = lambda url, timeout=0: answers[url.rsplit("/", 1)[1]]
    try:
        with tempfile.TemporaryDirectory() as d:
            tool = GenFragmentTool(base_directory=d)
            r = json.loads(tool.execute(output_path="frag/qcd_cff.py",
                                        pythia8_settings=["HardQCD:all = on"]))
            assert r["status"] == "ok" and r["lhe"] is False
            assert r["generator"] == "Pythia8ConcurrentGeneratorFilter"
            assert (Path(d) / "frag/qcd_cff.py").read_text() == r["text"]

            # A gridpack under the work area that is not there is refused (run 5
            # wrote a fragment for a tarball no build had made).
            out = tool.execute(output_path="frag/gp_cff.py", gridpack="gp.tar.xz")
            assert out.startswith("Error: Gridpack not found"), out
            assert "Nothing was written" in out
            assert not (Path(d) / "frag/gp_cff.py").exists()
            # Once it exists the fragment is written (untested here).
            (Path(d) / "gp.tar.xz").write_bytes(b"x")
            r = json.loads(tool.execute(output_path="frag/gp_cff.py", gridpack="gp.tar.xz",
                                        untested_gridpack=True))
            assert r["lhe"] is True
            assert json.dumps(str(Path(d) / "gp.tar.xz")) in r["text"]     # anchored, absolute
            assert r["warnings"][0].startswith("untested_gridpack=True")

            r = json.loads(tool.execute(output_path="frag/off_cff.py",
                                        mcm_prepid="TOP-Run3Summer22EEwmLHEGS-00001"))
            assert r["source"].startswith("McM") and r["text"] == official and r["lhe"] is True

            for kw, words in ((dict(mcm_prepid="TOP-Run3Summer22EEwmLHEGS-09999"), "has no request"),
                              (dict(mcm_prepid="TOP-Run3Summer22EENanoAODv12-00001"), "has no fragment"),
                              (dict(mcm_prepid="not-an-id"), "not a McM request id"),
                              (dict(mcm_prepid="TOP-Run3Summer22EEwmLHEGS-00001",
                                    pythia8_settings=["A = 1"]), "Conflicting"),
                              (dict(pythia8_settings=["A = 1"], output_path="../x.py"), "outside")):
                kw.setdefault("output_path", "frag/bad_cff.py")
                out = tool.execute(**kw)
                assert out.startswith("Error") and words in out, (kw, out[:300])
            assert not (Path(d) / "frag/bad_cff.py").exists()
    finally:
        gf.requests.get = original
    print("[OK] test_tool_writes_and_fetches")


def test_settings_checked_against_pythia():
    """Misspelt keys are refused with a suggestion, and so is a particle
    Pythia does not know, with a gridpack too: cmsRun in CMSSW_12_4_16 on LPC
    (2026-12-30) stopped at 'Pythia 8 did not accept "9000005:onMode = off"',
    before Pythia could read the LHE header."""
    with tempfile.TemporaryDirectory() as d:
        tool = GenFragmentTool(base_directory=d)
        out = tool.execute(output_path="f_cff.py",
                           pythia8_settings=["HardQCD:al = on", "PhaseSpace:pTHatMin = 50."])
        assert out.startswith("Error") and "HardQCD:al" in out and "HardQCD:all" in out, out[:400]
        assert not (Path(d) / "f_cff.py").exists()
        out = tool.execute(output_path="f_cff.py", pythia8_settings=["443:onMod = off"])
        assert out.startswith("Error") and "onmod" in out.lower(), out[:300]
        # Pythia names are case-insensitive: not a typo
        r = json.loads(tool.execute(output_path="f_cff.py",
                                    pythia8_settings=["HardQCD:all = on", "PhaseSpace:pTHatmin = 50."]))
        assert r["status"] == "ok" and r["settings_checked_against"].startswith("Pythia 8.")
        # a BSM particle id: an error for Pythia alone and with a gridpack
        out = tool.execute(output_path="g_cff.py", pythia8_settings=["9000005:mayDecay = off"])
        assert out.startswith("Error") and "9000005" in out
        out = tool.execute(output_path="g_cff.py", gridpack="/cvmfs/x/gp.tar.xz",
                           pythia8_settings=["9000005:mayDecay = off"])
        assert out.startswith("Error") and "did not accept" in out, out[:400]
        assert not (Path(d) / "g_cff.py").exists()
    print("[OK] test_settings_checked_against_pythia")


def test_gridpack_must_have_passed_its_test():
    """A local gridpack needs a passing GridpackTestEventsTool record for this file."""
    import os
    import time
    from tools.gridpack_records import append_test_record, identity
    name = "S1_v2_el8_amd64_gcc10_CMSSW_12_4_8_tarball.tar.xz"
    with tempfile.TemporaryDirectory() as d:
        d = str(Path(d).resolve())
        gp = Path(d) / name
        gp.write_bytes(b"x" * 10)
        tool = GenFragmentTool(base_directory=d)
        kw = dict(output_path="frag/gp_cff.py", gridpack=name)

        out = tool.execute(**kw)                              # never tested
        assert out.startswith("Error") and "Gridpack not tested" in out, out[:300]
        assert "no GridpackTestEventsTool run" in out and "untested_gridpack=True" in out
        assert not (Path(d) / "frag").exists()

        rec = dict(identity(str(gp)), scram_arch="el8_amd64_gcc10",
                   cmssw_release="CMSSW_12_4_8", n_events=100)
        append_test_record(d, dict(rec, passed=False, mass_checked=True,
                                   reason="mass check failed: 9000005: median 650.0 GeV"))
        out = tool.execute(**kw)                              # latest test failed
        assert out.startswith("Error") and "FAILED" in out and "650.0" in out, out[:300]
        assert not (Path(d) / "frag").exists()

        append_test_record(d, dict(rec, passed=True, mass_checked=True,
                                   mass_check={"9000005": {"ok": True}}))
        r = json.loads(tool.execute(**kw))                    # now it passed
        assert r["status"] == "ok" and r["gridpack_test"]["passed"] is True, r
        assert r["gridpack_test"]["scram_arch"] == "el8_amd64_gcc10"
        assert not any("expect_mass" in w for w in r.get("warnings", []))

        # Rebuilt under the same name after the test: refused again.
        os.utime(gp, ns=(time.time_ns(), time.time_ns() + 10**9))
        out = tool.execute(**kw)
        assert out.startswith("Error") and "changed after its test" in out, out[:300]
        r = json.loads(tool.execute(untested_gridpack=True, **kw))
        assert r["status"] == "ok" and r["warnings"][0].startswith("untested_gridpack=True: ")

        # Passed without a mass check: written, with a warning.
        append_test_record(d, dict(identity(str(gp)), passed=True, mass_checked=False))
        r = json.loads(tool.execute(**kw))
        assert r["status"] == "ok" and any("expect_mass" in w for w in r["warnings"]), r

        # A symlink to the tested file is the same file.
        os.symlink(gp, Path(d) / "link.tar.xz")
        r = json.loads(tool.execute(output_path="frag/l_cff.py", gridpack="link.tar.xz"))
        assert r["status"] == "ok", r
    print("[OK] test_gridpack_must_have_passed_its_test")


# The 2026-12-30 run's settings, for a gridpack whose S1s MG5 had decayed.
RUN10_SETTINGS = ["9000005:onMode = off", "-9000005:onMode = off",
                  "9000005:onIfMatch = 2 11", "-9000005:onIfMatch = -2 -11"]


def test_negative_ids_are_rewritten():
    """Pythia reads `-6:...` as a comment: readString returns true and nothing
    changes (Pythia 8.306, CMSSW_12_4_16, LPC, 2026-12-30). The tool writes the
    line on the positive id, which sets the antiparticle too."""
    with tempfile.TemporaryDirectory() as d:
        tool = GenFragmentTool(base_directory=d)
        r = json.loads(tool.execute(output_path="f_cff.py", pythia8_settings=[
            "Top:gg2ttbar = on", "-24:onMode = off", "-24:onIfMatch = -11 12"]))
        assert r["status"] == "ok", r
        assert r["pythia8_settings_written"] == [
            "Top:gg2ttbar = on", "24:onMode = off", "24:onIfMatch = 11 -12"], r
        text = (Path(d) / "f_cff.py").read_text()
        assert '"24:onIfMatch = 11 -12"' in text and "-24:" not in text
        assert sum("as a comment" in w for w in r["warnings"]) == 2, r["warnings"]
        assert any("24:onNegIfMatch" in w for w in r["warnings"])
        # A line equal to one already given is dropped.
        r = json.loads(tool.execute(output_path="f_cff.py", pythia8_settings=[
            "Top:gg2ttbar = on", "24:onMode = off", "-24:onMode = off"]))
        assert r["pythia8_settings_written"] == ["Top:gg2ttbar = on", "24:onMode = off"], r
        assert any("was dropped" in w for w in r["warnings"])
        # A channel with a product Pythia's table lacks cannot be conjugated.
        out = tool.execute(output_path="h_cff.py", pythia8_settings=[
            "Top:gg2ttbar = on", "-6:addChannel = 1 0.1 0 -9000005 -11"])
        assert out.startswith("Error") and "-9000005" in out, out[:400]
        assert not (Path(d) / "h_cff.py").exists()
    print("[OK] test_negative_ids_are_rewritten")


def test_decays_of_a_decayed_particle_are_dropped():
    """A gridpack whose S1s MG5 decayed (status 2 in its test events): its
    decay settings are dropped, the record's decayed_in_lhe or, for an older
    record, its mass check saying so."""
    from tools.gridpack_records import append_test_record, identity
    name = "S1_v3_el8_amd64_gcc10_CMSSW_12_4_8_tarball.tar.xz"
    with tempfile.TemporaryDirectory() as d:
        d = str(Path(d).resolve())
        gp = Path(d) / name
        gp.write_bytes(b"x" * 10)
        rec = dict(identity(str(gp)), passed=True, mass_checked=True,
                   mass_check={"9000005": {"expected_gev": 1000.0, "median_gev": 999.98,
                                           "ok": True, "tolerance": 0.02}})
        tool = GenFragmentTool(base_directory=d)
        for record in (dict(rec, decayed_in_lhe=[9000005]), rec):
            append_test_record(d, record)
            r = json.loads(tool.execute(output_path="frag/s1_cff.py", gridpack=name,
                                        pythia8_settings=RUN10_SETTINGS))
            assert r["status"] == "ok", r
            assert r["pythia8_settings_written"] == [], r
            assert "processParameters" not in r["text"]
            assert any(w.startswith("Dropped '9000005:onMode = off', '9000005:onIfMatch = 2 11'")
                       for w in r["warnings"]), r["warnings"]
        # Another particle's settings stay: here an unknown one, so refused.
        out = tool.execute(output_path="frag/s1_cff.py", gridpack=name,
                           pythia8_settings=["9000006:onMode = off"])
        assert out.startswith("Error") and "9000006" in out, out[:300]
        # A known particle the gridpack decays (top): dropped too; a shower
        # setting stays.
        append_test_record(d, dict(rec, decayed_in_lhe=[6, 24]))
        r = json.loads(tool.execute(output_path="frag/t_cff.py", gridpack=name,
                                    pythia8_settings=["6:onMode = off", "24:2:onMode = 0",
                                                      "TimeShower:alphaSvalue = 0.118"]))
        assert r["pythia8_settings_written"] == ["TimeShower:alphaSvalue = 0.118"], r
    print("[OK] test_decays_of_a_decayed_particle_are_dropped")


def main():
    tests = [test_pythia_alone, test_gridpack_plain_and_powheg,
             test_filters_replace_the_default_sequence, test_tool_writes_and_fetches,
             test_settings_checked_against_pythia,
             test_gridpack_must_have_passed_its_test,
             test_negative_ids_are_rewritten,
             test_decays_of_a_decayed_particle_are_dropped]
    ok = True
    for t in tests:
        try:
            t()
        except Exception as e:  # noqa: BLE001
            print(f"[FAIL] {t.__name__}: {type(e).__name__}: {e}")
            ok = False
    print("Test suite completed successfully! [OK]" if ok
          else "Test suite completed with failures! [FAIL]")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
