"""Unit tests for ValidateProcess helpers (toolgrad loops 15/17).

The full _run needs a MadGraph install, so here we unit-test the pure logic:
the colour-flow consistency check (a coloured parent decaying to an all-colourless
final state — compiles but won't shower) and the command-card builder.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.mg5.validate_process import _colour_inconsistent_decays as cic


def test_flags_gluino_to_colourless():
    # gluino (coloured) -> W + chargino (both colour singlets): impossible flow
    bad = cic("generate p p > go go, (go > w+ x1-), (go > w- x1+)")
    assert len(bad) == 2


def test_ok_gluino_with_quarks():
    # gluino -> q q~ + neutralino has coloured products: fine
    assert cic("generate p p > go go, (go > q q~ n1)") == []
    assert cic("generate p p > go go, (go > j j n1)") == []


def test_ok_colourless_parent():
    # chargino -> W + neutralino: colourless parent, not flagged
    assert cic("generate p p > x1+ n2, (x1+ > w+ n1), (n2 > z n1)") == []


def test_ok_squark_to_b():
    # stop -> b + chargino: b is coloured, fine
    assert cic("generate p p > t1 t1~, (t1 > b x1+)") == []


def test_ok_neutralino_to_photon_gravitino():
    # n1 -> photon + gravitino: colourless parent and products, fine
    assert cic("(n1 > a G)") == []


def test_q_and_j_recognised_as_coloured():
    # 'q' (generic quark) and 'j' (jet) are coloured multiparticles
    assert cic("(go > q q~ n1)") == []
    assert cic("(go > j j n1)") == []


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); print(f"[ok] {name}")
    print("all validate_process tests passed")


# --- Sandbox-relative model paths ------------------------------------------ #
# MG5 runs in a temporary directory, so 'import model inputs/model' fails
# with "Path inputs/model is not a valid pathname"; the tool makes the path
# absolute first.

def _vp(base, model):
    from tools.mg5.validate_process import ValidateProcessTool
    return ValidateProcessTool(mg5_path="/nonexistent", base_directory=str(base),
                               process="generate mu- > e- ve~ vm", model=model)


def test_relative_model_path_made_absolute(tmp_path):
    (tmp_path / "inputs" / "model").mkdir(parents=True)
    card = _vp(tmp_path, "inputs/model")._build_card("/x/PROC")
    assert card.splitlines()[0] == f"import model {tmp_path / 'inputs' / 'model'}"


def test_relative_model_path_keeps_restriction(tmp_path):
    (tmp_path / "work" / "sm_ufo").mkdir(parents=True)
    card = _vp(tmp_path, "work/sm_ufo-no_b_mass")._build_card("/x/PROC")
    assert card.splitlines()[0] == f"import model {tmp_path / 'work' / 'sm_ufo'}-no_b_mass"


def test_stock_and_absolute_models_unchanged(tmp_path):
    assert _vp(tmp_path, "sm")._build_card("/x/P").splitlines()[0] == "import model sm"
    assert _vp(tmp_path, "sm-no_b_mass")._build_card("/x/P").splitlines()[0] == "import model sm-no_b_mass"
    assert _vp(tmp_path, "/abs/ufo")._build_card("/x/P").splitlines()[0] == "import model /abs/ufo"


# --- An antiparticle written X~ where the model names it otherwise ---------- #
# test_files/logs/mg5_2_9_18_antiname.txt is the output of MG5_aMC 2.9.18 for
# 'generate p p > S1m13 S1m13~' with the converted LO_LQ_S1_runningPtclWidth
# UFO, recorded on cmslpcgenmc on 2026-12-29. One edit: the scratch
# directory's path was replaced by /work/scratch_antiname. The UFO names the
# antiparticle S1m13*; MG5 reports the name in lower case.

import json as _json
import stat as _stat
import sys as _sys
from pathlib import Path as _Path

_ANTI_LOG = _Path(__file__).parent / "test_files" / "logs" / "mg5_2_9_18_antiname.txt"
# The entries as the UFO writes them, cut to the fields the lookup reads.
_PARTICLES = """from object_library import all_particles, Particle
u = Particle(pdg_code = 2,
             name = 'u',
             antiname = 'u~',
             texname = 'u')
u__tilde__ = u.anti()
S1m13 = Particle(pdg_code = 9000005,
                 name = 'S1m13',
                 antiname = 'S1m13*',
                 texname = 'S1m13',
                 antitexname = 'S1m13*')
S1m13__star__ = S1m13.anti()
"""


def _lq_model(root):
    model = root / "models" / "LQ"
    model.mkdir(parents=True)
    (model / "particles.py").write_text(_PARTICLES)
    return model


def test_unknown_antiparticle_names_the_models_antiname(tmp_path):
    from tools.mg5.mg5 import _classify_mg5_log
    model = _lq_model(tmp_path)
    found = _classify_mg5_log(str(_ANTI_LOG), str(model))
    assert found["error"] == "Unknown Particle in Process"
    assert found["did_you_mean"] == {"s1m13~": "S1m13*"}
    assert found["suggestion"].startswith(
        "This model's particles.py names the antiparticle of S1m13 'S1m13*', not 's1m13~'")
    # Without the model, or for a name the model writes X~, no hint.
    assert "did_you_mean" not in _classify_mg5_log(str(_ANTI_LOG))
    (model / "particles.py").write_text(_PARTICLES.replace("'S1m13*'", "'S1m13~'"))
    assert "did_you_mean" not in _classify_mg5_log(str(_ANTI_LOG), str(model))


_FAKE_MG5 = """#!{python}
import sys
sys.stdout.write(open({log!r}).read())
"""


def test_tool_reports_the_antiname(tmp_path):
    from tools.mg5.validate_process import ValidateProcessTool
    root = tmp_path / "MG5_fake"
    (root / "bin").mkdir(parents=True)
    exe = root / "bin" / "mg5_aMC"
    exe.write_text(_FAKE_MG5.format(python=_sys.executable, log=str(_ANTI_LOG)))
    exe.chmod(exe.stat().st_mode | _stat.S_IEXEC)
    base = tmp_path / "workspace"
    _lq_model(base)
    tool = ValidateProcessTool(mg5_path=str(root), base_directory=str(base))
    out = _json.loads(tool.execute(process="generate p p > S1m13 S1m13~", model="models/LQ"))
    assert out["valid"] is False and out["did_you_mean"] == {"s1m13~": "S1m13*"}, out
    # A restriction suffix still finds the model's particles.py.
    out = _json.loads(tool.execute(process="generate p p > S1m13 S1m13~", model="models/LQ-full"))
    assert out["did_you_mean"] == {"s1m13~": "S1m13*"}, out
