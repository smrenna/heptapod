#!/usr/bin/env python3
"""
# test_fetch_model.py is a part of the HEPTAPOD package.
# Copyright (C) 2026 HEPTAPOD authors (see AUTHORS for details).
# HEPTAPOD is licensed under the GNU GPL v3 or later, see LICENSE for details.
# Please respect the MCnet Guidelines, see GUIDELINES for details.

Tests for FetchCMSModelTool.

Offline: the download (`fetch_model._download`) is patched to return archives
built here, so no network is needed. The archives are small synthetic UFOs, not
a copy of a published model.

Run with:
    python test_fetch_model.py
"""

import io
import json
import os
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve()
REPO_ROOT = SCRIPT_PATH.parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

import tools.gridpack.fetch_model as fm  # noqa: E402
from tools.gridpack.fetch_model import (  # noqa: E402
    CMS_MODEL_URL,
    RECORD_NAME,
    FetchCMSModelTool,
    FetchError,
    _archive_kind,
)

PARTICLES = """\
from object_library import all_particles, Particle
import parameters as Param

ghA = Particle(pdg_code = 9000001, name = 'ghA', antiname = 'ghA~', spin = -1,
               color = 1, mass = Param.ZERO, width = Param.ZERO, texname = 'ghA',
               antitexname = 'ghA~', charge = 0, GhostNumber = 1)

e__minus__ = Particle(pdg_code = 11, name = 'e-', antiname = 'e+', spin = 2,
                      color = 1, mass = Param.Me, width = Param.ZERO,
                      texname = 'e-', antitexname = 'e+', charge = -1,
                      GhostNumber = 0)

Lq = Particle(pdg_code = 9000005,
              name = 'Lq',
              antiname = 'Lq*',
              spin = 1,
              color = 3,
              mass = Param.MLq,
              width = Param.WLq,
              texname = 'Lq',
              antitexname = 'Lq*',
              charge = -1/3,
              GhostNumber = 0)
Lq__star__ = Lq.anti()
"""

PARAMETERS = """\
from object_library import all_parameters, Parameter

MLq = Parameter(name = 'MLq',
                nature = 'external',
                type = 'real',
                value = 650.,
                texname = 'M',
                lhablock = 'LQPARAM',
                lhacode = [ 1 ])

yR12 = Parameter(name = 'yR12', nature = 'external', type = 'real',
                 value = 0., texname = 'y', lhablock = 'YUKR', lhacode = [ 1, 2 ])

yR11 = Parameter(name = 'yR11', nature = 'external', type = 'real',
                 value = 0.1, texname = 'y', lhablock = 'YUKR', lhacode = [ 1, 1 ])

WLq = Parameter(name = 'WLq', nature = 'external', type = 'real',
                value = 1., texname = 'W', lhablock = 'DECAY', lhacode = [ 9000005 ])

g2 = Parameter(name = 'g2', nature = 'internal', type = 'real',
               value = 'yR11**2', texname = 'g')
"""

NAME = "Toy_LQ.tar.gz"


def _tar(files, extra=None, kind="w:gz"):
    """files: {path: text}; extra: callable(tarfile) adding odd members."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=kind) as tf:
        for path, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(path)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        if extra:
            extra(tf)
    return buf.getvalue()


def _toy_files(top="Toy_LQ"):
    return {f"{top}/particles.py": PARTICLES,
            f"{top}/parameters.py": PARAMETERS,
            f"{top}/restrict_default.dat": "BLOCK YUKR\n 1 1 0.1\n",
            f"{top}/restrict_yR11_0pt5.dat": "BLOCK YUKR\n 1 1 0.5\n"}


class _Serve:
    """Stand-in for fm._download: one payload per URL, or an exception."""

    def __init__(self, payloads):
        self.payloads = payloads
        self.urls = []

    def __call__(self, url, timeout=None, max_bytes=None):
        self.urls.append(url)
        out = self.payloads.get(url[len(CMS_MODEL_URL):])
        if isinstance(out, Exception):
            raise out
        if out is None:
            raise FetchError(f"HTTP 404 Not Found for {url}", not_found=True)
        return out


def _run(base, serve, **kw):
    saved = fm._download
    fm._download = serve
    try:
        out = FetchCMSModelTool(base_directory=str(base), **{
            k: kw.pop(k) for k in list(kw) if k == "genproductions_path"}).execute(**kw)
    finally:
        fm._download = saved
    try:
        return json.loads(out)
    except ValueError:
        return out


def _tree(base):
    return sorted(str(p.relative_to(base)) for p in Path(base).rglob("*"))


def test_archive_kind():
    assert _archive_kind(_tar(_toy_files())) == "tar"
    assert _archive_kind(_tar(_toy_files(), kind="w")) == "tar"
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("a/b", "x")
    assert _archive_kind(zbuf.getvalue()) == "zip"
    assert _archive_kind(b"<!DOCTYPE html><html>login</html>") is None
    print("[OK] test_archive_kind")


def test_fetch_and_describe(tmp_path):
    serve = _Serve({NAME: _tar(_toy_files())})
    r = _run(tmp_path, serve, archive=NAME)
    assert r["status"] == "ok", r
    assert serve.urls == [CMS_MODEL_URL + NAME]
    (m,) = r["models"]
    assert m["ufo_dir"] == os.path.join("models", "Toy_LQ")
    assert m["import_name"] == "Toy_LQ"
    assert m["restrictions"] == ["default", "yR11_0pt5"]
    assert "Toy_LQ-full" in m["note"]
    # The ghost and the SM electron are left out; the antiparticle is not
    # listed twice.
    assert m["new_states"] == [{"name": "Lq", "antiname": "Lq*", "pdg": 9000005,
                                "mass": "MLq", "width": "WLq"}]
    blocks = m["external_parameters"]
    assert blocks["YUKR"] == [{"index": [1, 1], "name": "yR11", "default": 0.1},
                              {"index": [1, 2], "name": "yR12", "default": 0.0}]
    assert blocks["LQPARAM"] == [{"index": [1], "name": "MLq", "default": 650.0}]
    assert "g2" not in json.dumps(blocks)          # internal: not settable
    rec = json.loads((tmp_path / "models" / "Toy_LQ" / RECORD_NAME).read_text())
    assert rec["archive"] == NAME and rec["url"] == CMS_MODEL_URL + NAME
    assert len(rec["sha256"]) == 64
    assert not [p for p in (tmp_path / "models").iterdir() if p.name.startswith(".")]
    print("[OK] test_fetch_and_describe")


def test_same_archive_again_is_not_unpacked(tmp_path):
    serve = _Serve({NAME: _tar(_toy_files())})
    assert _run(tmp_path, serve, archive=NAME)["status"] == "ok"
    marker = tmp_path / "models" / "Toy_LQ" / "particles.py"
    marker.write_text(PARTICLES + "\n# edited\n")
    r = _run(tmp_path, serve, archive=NAME)
    assert r["status"] == "ok" and r["already_fetched"] == [NAME], r
    assert marker.read_text().endswith("# edited\n")    # left as it was
    print("[OK] test_same_archive_again_is_not_unpacked")


def test_refusals_write_nothing(tmp_path):
    (tmp_path / "models" / "Toy_LQ").mkdir(parents=True)
    (tmp_path / "models" / "Toy_LQ" / "mine.txt").write_text("keep")
    before = _tree(tmp_path)

    def symlink(tf):
        info = tarfile.TarInfo("Toy_LQ/link")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tf.addfile(info)

    good = _tar(_toy_files())
    cases = [
        ({}, {}, "exactly one"),
        ({"archive": NAME, "extramodels_card": "x.dat"}, {}, "exactly one"),
        ({"archive": "https://example.org/Toy_LQ.tar.gz"}, {}, "bare archive"),
        ({"archive": "Toy_LQ.py"}, {}, "bare archive"),
        ({"archive": NAME, "dest_dir": "../elsewhere"}, {NAME: good}, "outside"),
        ({"archive": NAME}, {}, "not published"),
        ({"archive": NAME}, {NAME: FetchError("could not reach x: timed out")},
         "Download failed"),
        ({"archive": NAME}, {NAME: b"<html><body>Sign in</body></html>"},
         "not an archive"),
        ({"archive": NAME}, {NAME: _tar({"../escape/particles.py": "x"})}, "outside"),
        ({"archive": NAME}, {NAME: _tar(_toy_files(), extra=symlink)},
         "not a plain file"),
        ({"archive": NAME}, {NAME: _tar({"Toy_LQ/readme": "x"})}, "No UFO"),
        ({"archive": NAME}, {NAME: _tar(dict(_toy_files(), **{"loose.txt": "x"}))},
         "top level"),
        # A directory of that name that this tool did not unpack.
        ({"archive": NAME}, {NAME: good}, "already exists"),
    ]
    for args, payloads, expect in cases:
        out = _run(tmp_path, _Serve(payloads), **args)
        assert isinstance(out, str) and expect.lower() in out.lower(), (args, out)
        assert _tree(tmp_path) == before, (args, _tree(tmp_path))
    assert (tmp_path / "models" / "Toy_LQ" / "mine.txt").read_text() == "keep"
    print("[OK] test_refusals_write_nothing")


def test_extramodels_card(tmp_path):
    other = "Toy_Two.zip"
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        for path, text in _toy_files("Toy_Two").items():
            zf.writestr(path, text)
    serve = _Serve({NAME: _tar(_toy_files()), other: zbuf.getvalue()})

    base = tmp_path / "base"
    genprod = tmp_path / "genproductions"
    card_dir = genprod / "bin" / "MadGraph5_aMCatNLO" / "cards" / "Toy"
    card_dir.mkdir(parents=True)
    base.mkdir()
    card = card_dir / "Toy_extramodels.dat"
    card.write_text(f"# models\n{NAME}\n\n{other}  # second\n")

    # Outside base_directory and with no genproductions_path: refused.
    out = _run(base, serve, extramodels_card=str(card))
    assert isinstance(out, str) and "outside" in out, out
    assert _tree(base) == []

    r = _run(base, serve, extramodels_card=str(card),
             genproductions_path=str(genprod))
    assert r["status"] == "ok", r
    assert [m["import_name"] for m in r["models"]] == ["Toy_LQ", "Toy_Two"]
    assert (base / "models" / "Toy_Two" / RECORD_NAME).is_file()

    (base / "empty_extramodels.dat").write_text("# nothing\n")
    out = _run(base, serve, extramodels_card="empty_extramodels.dat")
    assert isinstance(out, str) and "names no archive" in out, out
    print("[OK] test_extramodels_card")


def test_nested_ufo_has_no_import_name(tmp_path):
    files = {f"Pack/{k}": v for k, v in _toy_files().items()}
    r = _run(tmp_path, _Serve({NAME: _tar(files)}), archive=NAME)
    (m,) = r["models"]
    assert m["ufo_dir"] == os.path.join("models", "Pack", "Toy_LQ")
    assert m["import_name"] is None and "top level" in m["note"]
    print("[OK] test_nested_ufo_has_no_import_name")


def main():
    simple = [test_archive_kind]
    tmp_tests = [test_fetch_and_describe,
                 test_same_archive_again_is_not_unpacked,
                 test_refusals_write_nothing,
                 test_extramodels_card,
                 test_nested_ufo_has_no_import_name]
    print("=" * 70)
    print("  FetchCMSModelTool test suite")
    print("=" * 70)
    ok = True
    for test in simple:
        try:
            test()
        except Exception as e:
            print(f"[FAIL] {test.__name__}: {e!r}")
            ok = False
    for test in tmp_tests:
        with tempfile.TemporaryDirectory() as d:
            try:
                test(Path(d).resolve())
            except Exception as e:
                print(f"[FAIL] {test.__name__}: {e!r}")
                ok = False
    print("=" * 70)
    print("Test suite completed successfully! [OK]" if ok
          else "Test suite completed with failures! [FAIL]")
    print("=" * 70)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
