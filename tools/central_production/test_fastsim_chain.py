#!/usr/bin/env python3
"""
# test_fastsim_chain.py is a part of the HEPTAPOD package.
# Copyright (C) 2026 HEPTAPOD authors (see AUTHORS for details).
# HEPTAPOD is licensed under the GNU GPL v3 or later, see LICENSE for details.
# Please respect the MCnet Guidelines, see GUIDELINES for details.

A FastSim production from a gridpack: MCMChainTool(run_period, fastsim=True)
-> CMSDriverChainTool, with and without pileup, cut at GEN and refused at
GEN-SIM.

McM is replaced by the get_setup scripts of the 2022EE FastSim LHE chain the
tool walks for run_period="2022EE", lhe=True, fastsim=True
(SUS-Run3Summer22EENanoAODv12-00016 and its ancestors), recorded from McM's
public API on 2026-12-28 and not edited. No network, no CMSSW, no HTCondor.

Run with:
    python test_fastsim_chain.py
"""

import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

import tools.central_production.mcm_chain as mcm
from tools.central_production.mcm_chain import MCMChainTool
from tools.central_production.cmsdriver_chain import CMSDriverChainTool

FIXTURES = Path(__file__).resolve().parent / "tests" / "fixtures"
SETUPS = {
    "SUS-Run3Summer22EEFSwmLHEPremix-00001": "sus_fs_wmlhepremix_setup.sh",
    "SUS-Run3Summer22EEMiniAODv4-00016": "sus_fs_mini_setup.sh",
    "SUS-Run3Summer22EENanoAODv12-00016": "sus_fs_nano_setup.sh",
}
# NanoAOD reads a finished sample's MiniAOD from DBS; McM's requests/produces
# names the request that made it. MiniAOD reads the first step's local file.
PRODUCED_BY = {
    "/DYto2L-4Jets_MLL-50_TuneCP5_13p6TeV_madgraphMLM-pythia8/"
    "Run3Summer22EEMiniAODv4-FS22_130X_mcRun3_2022_realistic_postEE_v6-v3/MINIAODSIM":
        "SUS-Run3Summer22EEMiniAODv4-00016",
}
FIRST_STEP = "LHE,GEN,SIM,RECOBEFMIX,DIGI,DATAMIX,L1,DIGI2RAW,L1Reco,RECO"
# A gridpack fragment as GenFragmentTool writes one; the tarball's name gives
# its arch (el8, as the chain's first step), and it is not opened.
FRAGMENT = """import FWCore.ParameterSet.Config as cms
externalLHEProducer = cms.EDProducer("ExternalLHEProducer",
    args = cms.vstring('/cvmfs/cms.cern.ch/phys_generator/gridpacks/X_el8_amd64_gcc10_CMSSW_12_4_8_tarball.tar.xz'),
    nEvents = cms.untracked.uint32(5000),
    numberOfParameters = cms.uint32(1),
    outputFile = cms.string('cmsgrid_final.lhe'),
    scriptName = cms.FileInPath('GeneratorInterface/LHEInterface/data/run_generic_tarball_cvmfs.sh'))
"""


def _offline_mcm():
    """Swap McM's two lookups for the recorded answers; returns the restorer."""
    saved = (mcm._mcm_get_setup, mcm._dataset_mcm_prepid)
    mcm._mcm_get_setup = lambda prepid, timeout=30.0: (FIXTURES / SETUPS[prepid]).read_text()
    mcm._dataset_mcm_prepid = lambda dataset: PRODUCED_BY.get(dataset)

    def restore():
        mcm._mcm_get_setup, mcm._dataset_mcm_prepid = saved
    return restore


def _chain(tmp_path: Path):
    (tmp_path / "fragments").mkdir(exist_ok=True)
    (tmp_path / "fragments" / "X_cff.py").write_text(FRAGMENT)
    restore = _offline_mcm()
    try:
        return json.loads(MCMChainTool(base_directory=str(tmp_path)).execute(
            run_period="2022EE", fragment_path="fragments/X_cff.py", fastsim=True))
    finally:
        restore()


def test_fastsim_chain_from_mcm(tmp_path: Path):
    c = _chain(tmp_path)
    assert c["status"] == "ok", c
    assert (c["run_period"], c["lhe"], c["fastsim"]) == ("2022EE", True, True)
    assert c["example_request"] == mcm.RUN_PERIODS["2022EE"]["lhe_fastsim"]
    assert c["chain_prepids"] == list(SETUPS), c["chain_prepids"]
    assert not c.get("warnings"), c.get("warnings")
    first = c["steps"][0]
    assert first["step"] == FIRST_STEP
    assert first["flags"]["fast"] is True and first["era"] == "Run3_FastSim"
    assert first["cmssw_release"] == "CMSSW_12_4_16"
    assert first["scram_arch"] == mcm.RUN_PERIODS["2022EE"]["first_step_scram_arch"]
    assert "Summer22FS" in first["pileup_input"]       # the FastSim premix library
    assert [s["step"] for s in c["steps"][1:]] == ["PAT", "NANO"]
    print("[OK] test_fastsim_chain_from_mcm")


def test_fastsim_refusals(tmp_path: Path):
    def run(**kw):
        return json.loads(MCMChainTool(base_directory=str(tmp_path)).execute(**kw))
    r = run(run_period="2023", lhe=True, fastsim=True)
    assert r["status"] == "error" and "No FastSim campaign for 2023" in r["reason"], r
    assert "2022 and 2022EE" in r["reason"], r
    r = run(request_prepid="SUS-Run3Summer22EENanoAODv12-00016", fastsim=True)
    assert r["status"] == "error" and "fastsim chooses a run_period" in r["reason"], r
    print("[OK] test_fastsim_refusals")


def test_fastsim_cmsdriver_no_pileup(tmp_path: Path):
    c = _chain(tmp_path)
    W = str(tmp_path)
    d = json.loads(CMSDriverChainTool(base_directory=W).execute(
        chain_file=c["chain_file"], prefix="X", events=250,
        fragment_path="fragments/X_cff.py", work_dir="chain", pileup="none"))
    assert d["status"] == "ok", d
    assert d["fastsim"] is True and d["n_steps"] == 3
    assert [x["fileout"] for x in d["cfgs"]] == ["X_AOD.root", "X_MiniAOD.root", "X_NanoAOD.root"]
    assert [x["cmssw_release"] for x in d["cfgs"]] == ["CMSSW_12_4_16", "CMSSW_13_0_13", "CMSSW_13_0_13"]
    script = (tmp_path / "chain" / "make_cfgs.sh").read_text()
    first = script.split("# step 1: AOD", 1)[1].split("# step 2", 1)[0]
    # McM's own no-pileup FastSim request (SUS-Run3Summer22FSDR-00007) has
    # this step list and --pileup NoPileUp, no premix modifier, no library.
    assert "--step LHE,GEN,SIM,RECOBEFMIX,DIGI,L1,DIGI2RAW,L1Reco,RECO" in first
    assert "--pileup NoPileUp" in first and "--fast" in first
    assert "--era Run3_FastSim" in first
    assert "DATAMIX" not in script and "premix_stage2" not in script
    assert "pileup_input" not in script and "Neutrino_E-10_gun" not in script
    assert "--procModifiers siPixelQualityRawToDigi" in first   # not a pileup setting
    assert script.count("--fast") == 3                           # MiniAOD and NanoAOD too
    assert "-n 250" in first
    assert len(d["job_submit"]["steps"]) == 3
    assert d["job_submit"]["output_files"] == ["X_NanoAOD.root"]
    print("[OK] test_fastsim_cmsdriver_no_pileup")


def test_fastsim_cmsdriver_premix_kept(tmp_path: Path):
    c = _chain(tmp_path)
    d = json.loads(CMSDriverChainTool(base_directory=str(tmp_path)).execute(
        chain_file=c["chain_file"], prefix="X", fragment_path="fragments/X_cff.py",
        work_dir="chain", pileup="premix"))
    assert d["status"] == "ok", d
    script = (tmp_path / "chain" / "make_cfgs.sh").read_text()
    assert f"--step {FIRST_STEP}" in script
    assert "premix_stage2" in script and "--datamix PreMix" in script
    assert "Neutrino_E-10_gun/Run3Summer21PrePremix-Summer22FS" in script
    print("[OK] test_fastsim_cmsdriver_premix_kept")


def test_fastsim_final_tiers(tmp_path: Path):
    c = _chain(tmp_path)
    W = str(tmp_path)
    r = CMSDriverChainTool(base_directory=W).execute(
        chain_file=c["chain_file"], fragment_path="fragments/X_cff.py",
        final_tier="GEN-SIM", pileup="none")
    assert "No GEN-SIM step" in r and "(FastSim)" in r, r
    assert not (tmp_path / "make_cfgs.sh").exists()

    # GEN: the generator part of the first step only, without its premix flags
    # (a --pileup_input without DATAMIX would be read as classic mixing).
    for pileup in ("premix", "none"):
        g = json.loads(CMSDriverChainTool(base_directory=W).execute(
            chain_file=c["chain_file"], fragment_path="fragments/X_cff.py",
            final_tier="GEN", pileup=pileup, work_dir=f"gen_{pileup}"))
        assert g["status"] == "ok", g
        assert [x["fileout"] for x in g["cfgs"]] == ["chain_GEN.root"]
        script = (tmp_path / f"gen_{pileup}" / "make_cfgs.sh").read_text()
        assert "--step LHE,GEN " in script, script
        for gone in ("pileup_input", "premix_stage2", "--datamix", "Neutrino_E-10_gun"):
            assert gone not in script, (pileup, gone)
    print("[OK] test_fastsim_final_tiers")


def main():
    ok = True
    for t in (test_fastsim_chain_from_mcm, test_fastsim_refusals,
              test_fastsim_cmsdriver_no_pileup, test_fastsim_cmsdriver_premix_kept,
              test_fastsim_final_tiers):
        try:
            with tempfile.TemporaryDirectory() as tmp:
                t(Path(tmp))
        except Exception as e:  # noqa: BLE001
            print(f"[FAIL] {t.__name__}: {type(e).__name__}: {e}")
            ok = False
    print("Test suite completed successfully! [OK]" if ok
          else "Test suite completed with failures! [FAIL]")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
