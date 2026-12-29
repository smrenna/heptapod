"""
# fetch_model.py is a part of the HEPTAPOD package.
# Copyright (C) 2026 HEPTAPOD authors (see AUTHORS for details).
# HEPTAPOD is licensed under the GNU GPL v3 or later, see LICENSE for details.
# Please respect the MCnet Guidelines, see GUIDELINES for details.

Fetch a UFO model archive that CMS has published, so it can be read before a
gridpack is built.

genproductions holds no UFOs. A card set names its model archive in
<process_name>_extramodels.dat, and gridpack_generation.sh downloads each name
from the CMS generators web area into its own MG5 install when the build runs.
Until then the model is nowhere on disk, so its parameter names, LHA blocks,
default values and restriction cards -- everything a customizecards needs --
cannot be looked at. This tool downloads the same archive from the same place,
unpacks it under base_directory, and reports what the cards need.
"""

import hashlib
import io
import json
import os
import re
import shutil
import socket
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from orchestral.tools.base.tool import BaseTool
from orchestral.tools.base.field_utils import RuntimeField, StateField

from tools.ufo.evaluate import is_ghost, is_goldstone, parse_parameters
from tools.ufo.parser import parse_particles

SCHEMA_VERSION = "cms-model-fetch-1.0"

# The prefix gridpack_generation.sh puts in front of every _extramodels.dat
# entry (`wget --no-check-certificate <prefix>$model`). It is hard-coded there.
CMS_MODEL_URL = "https://cms-project-generators.web.cern.ch/cms-project-generators/"

RECORD_NAME = "heptapod_model_fetch.json"
MAX_BYTES = 200 * 1024 * 1024
TIMEOUT_S = 120

# An entry is a bare file name: the script pastes it onto the URL prefix.
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
# What the script unpacks: *.zip with unzip, *.tgz with tar z, any *.tar* with
# tar xa.
_SUFFIXES = (".zip", ".tgz", ".tar", ".tar.gz", ".tar.bz2", ".tar.xz")

_SM_PDG = frozenset(list(range(1, 7)) + list(range(11, 17)) + list(range(21, 26)))


class FetchError(Exception):
    """The download failed; `reason` says how. Nothing was written."""

    def __init__(self, reason: str, not_found: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.not_found = not_found


def _download(url: str, timeout: float = TIMEOUT_S, max_bytes: int = MAX_BYTES) -> bytes:
    """GET url into memory. Raises FetchError; tests patch this function."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = resp.read(max_bytes + 1)
    except urllib.error.HTTPError as e:
        raise FetchError(f"HTTP {e.code} {e.reason} for {url}", not_found=(e.code == 404))
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as e:
        raise FetchError(f"could not reach {url}: {getattr(e, 'reason', e)}")
    if len(data) > max_bytes:
        raise FetchError(f"{url} is larger than {max_bytes // (1024 * 1024)} MB")
    return data


def _archive_kind(data: bytes) -> Optional[str]:
    """'zip' or 'tar' from the bytes themselves; None for anything else."""
    if data[:4] == b"PK\x03\x04":
        return "zip"
    if data[:2] == b"\x1f\x8b" or data[:3] == b"BZh" or data[:6] == b"\xfd7zXZ\x00":
        return "tar"
    if data[257:262] == b"ustar":
        return "tar"
    return None


def _members(data: bytes, kind: str) -> Tuple[List[str], List[str], Optional[str]]:
    """(file paths, directory paths, problem). A problem means do not unpack."""
    files: List[str] = []
    dirs: List[str] = []
    try:
        if kind == "zip":
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                for info in zf.infolist():
                    name = info.filename
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        return [], [], f"{name} is a symbolic link"
                    (dirs if name.endswith("/") else files).append(name.rstrip("/"))
        else:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
                for m in tf.getmembers():
                    if m.isdir():
                        dirs.append(m.name.rstrip("/"))
                    elif m.isfile():
                        files.append(m.name)
                    else:
                        return [], [], f"{m.name} is not a plain file or directory"
    except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError) as e:
        return [], [], f"not a readable archive ({e})"
    for name in files + dirs:
        norm = os.path.normpath(name)
        if name.startswith("/") or norm == ".." or norm.startswith(".." + os.sep):
            return [], [], f"member {name!r} would unpack outside its directory"
    return files, dirs, None


def _top_level(paths: List[str]) -> List[str]:
    tops = set()
    for p in paths:
        first = os.path.normpath(p).split(os.sep)[0]
        if first not in ("", "."):
            tops.add(first)
    return sorted(tops)


def _ufo_dirs(files: List[str]) -> List[str]:
    """Directories (archive paths) holding both particles.py and parameters.py."""
    have: Dict[str, set] = {}
    for f in files:
        d, base = os.path.split(os.path.normpath(f))
        have.setdefault(d, set()).add(base)
    return sorted(d for d, names in have.items()
                  if {"particles.py", "parameters.py"} <= names)


def _unpack(data: bytes, kind: str, dest: str) -> None:
    if kind == "zip":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            zf.extractall(dest)
        return
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
        try:
            tf.extractall(dest, filter="data")
        except TypeError:  # Python without extraction filters (< 3.8.17)
            tf.extractall(dest)


def _strip_param(ref: Any) -> Optional[str]:
    if ref is None:
        return None
    s = str(ref)
    return s.split(".", 1)[1] if s.startswith("Param.") else s


def _describe_ufo(ufo_dir: str) -> Dict[str, Any]:
    """What a customizecards author needs from one UFO."""
    blocks: Dict[str, List[Dict[str, Any]]] = {}
    for p in parse_parameters(ufo_dir):
        if p.get("nature") != "external" or not p.get("lhablock"):
            continue
        blocks.setdefault(str(p["lhablock"]).upper(), []).append({
            "index": list(p.get("lhacode") or []),
            "name": p.get("name"),
            "default": p.get("value"),
        })
    for entries in blocks.values():
        entries.sort(key=lambda e: e["index"])

    new_states: List[Dict[str, Any]] = []
    try:
        particles = parse_particles(os.path.join(ufo_dir, "particles.py"))
    except (OSError, SyntaxError):
        particles = []
    for p in particles:
        # The parser folds numbers to Fraction.
        try:
            pdg = int(p.get("pdg_code"))
        except (TypeError, ValueError):
            continue
        if pdg != p.get("pdg_code") or pdg <= 0 or pdg in _SM_PDG:
            continue
        if is_ghost(p) or is_goldstone(p):
            continue
        new_states.append({"name": p.get("name"), "antiname": p.get("antiname"),
                           "pdg": pdg, "mass": _strip_param(p.get("mass")),
                           "width": _strip_param(p.get("width"))})

    restrictions = sorted(f[len("restrict_"):-len(".dat")]
                          for f in os.listdir(ufo_dir)
                          if f.startswith("restrict_") and f.endswith(".dat"))
    return {"new_states": new_states, "external_parameters": blocks,
            "restrictions": restrictions}


def _write_json_atomic(path: str, obj: Dict[str, Any]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


class FetchCMSModelTool(BaseTool):
    """
    Download a UFO model archive from the CMS generators web area -- the one a
    genproductions card set names in its _extramodels.dat -- and unpack it
    under base_directory, so the model can be read before a gridpack is built.

    genproductions holds no UFOs: gridpack_generation.sh fetches each
    _extramodels.dat entry from
    https://cms-project-generators.web.cern.ch/cms-project-generators/ when the
    build runs. This tool fetches the same file from the same place, and
    reports for each UFO in it:

      * ufo_dir (relative to base_directory) -- pass it to InspectUFO for
        couplings and vertices;
      * import_name, the bare name the proc card's `import model` uses
        (gridpack_generation.sh unpacks the archive into MG5's models/, so a
        card never gives a path to a published model);
      * restrictions, the names `import model <import_name>-<restriction>`
        accepts. A restriction card removes every parameter it sets to zero,
        and customizecards cannot turn it back on: pick one that keeps the
        couplings you need, or import the bare name;
      * external_parameters by LHA block, with index, name and default -- the
        terms of `set param_card <block> <index...> <value>`. A parameter the
        cards leave alone keeps its default, and a non-zero default coupling
        stays switched on;
      * new_states: the non-SM particles with PDG id and mass/width parameter.

    Nothing is written to the cards or to genproductions. The archive is only
    unpacked after it has been downloaded and checked (a real archive, no
    member outside its directory). A model directory that already exists is
    not overwritten: if it came from the same archive (same sha256) the call
    reports it again without unpacking; otherwise it is refused.

    Input:
        archive: an archive file name as it appears in _extramodels.dat,
            e.g. LO_LQ_S1_runningPtclWidth.tar.gz.
        extramodels_card: or a <process_name>_extramodels.dat to read the
            names from, under base_directory or the configured genproductions
            checkout.
        dest_dir: where to unpack, relative to base_directory (default
            "models").
    """

    # ======================== Runtime fields ======================== #
    archive: Optional[str] = RuntimeField(
        default=None,
        description="Model archive file name as listed in a card set's "
        "_extramodels.dat, e.g. LO_LQ_S1_runningPtclWidth.tar.gz. A bare "
        "name, not a URL or a path.",
    )
    extramodels_card: Optional[str] = RuntimeField(
        default=None,
        description="Instead of archive: a <process_name>_extramodels.dat to "
        "read the archive names from (one per line, # comments). Relative to "
        "base_directory, or an absolute path under base_directory or the "
        "configured genproductions checkout.",
    )
    dest_dir: str = RuntimeField(
        default="models",
        description="Directory to unpack into, relative to base_directory. "
        "Default 'models'.",
    )
    # ================================================================ #

    # ========================= State fields ========================= #
    base_directory: str = StateField(
        description="Base sandbox directory for file operations"
    )
    genproductions_path: Optional[str] = StateField(
        default=None,
        description="genproductions clone from the toolkit config; an "
        "extramodels_card may be read from under it.",
    )
    # ================================================================ #

    def _setup(self):
        self.base_directory = os.path.abspath(self.base_directory)

    def _inside(self, path: str, roots: List[str]) -> Optional[str]:
        full = os.path.realpath(os.path.join(self.base_directory, path))
        for root in roots:
            r = os.path.realpath(root)
            if full == r or full.startswith(r + os.sep):
                return full
        return None

    def _archive_names(self) -> Tuple[List[str], Optional[str]]:
        if bool(self.archive) == bool(self.extramodels_card):
            return [], "Give exactly one of archive or extramodels_card."
        if self.archive:
            return [self.archive.strip()], None
        roots = [self.base_directory]
        if self.genproductions_path:
            roots.append(os.path.join(self.base_directory, self.genproductions_path))
        card = self._inside(self.extramodels_card, roots)
        if card is None:
            return [], (f"{self.extramodels_card} is outside base_directory and "
                        "the configured genproductions checkout.")
        try:
            with open(card, errors="replace") as fh:
                text = fh.read()
        except OSError as e:
            return [], f"cannot read {card}: {e.strerror}"
        names = [ln.split("#", 1)[0].strip() for ln in text.splitlines()]
        names = [n for n in names if n]
        if not names:
            return [], f"{card} names no archive."
        return names, None

    def _run(self) -> str:
        names, problem = self._archive_names()
        if problem:
            return self.format_error(error="No archive to fetch", reason=problem,
                                     suggestion="Pass archive=<file name from "
                                     "_extramodels.dat>, or extramodels_card=<path>.")
        for name in names:
            if not _NAME_RE.match(name) or not name.endswith(_SUFFIXES):
                return self.format_error(
                    error="Not an _extramodels.dat entry",
                    reason=f"{name!r} is not a bare archive file name ending in "
                           f"{', '.join(_SUFFIXES)}.",
                    context="gridpack_generation.sh pastes each entry onto "
                            f"{CMS_MODEL_URL}; a URL or a path cannot work there.",
                    suggestion="Copy the name exactly as the card set's "
                               "_extramodels.dat lists it.")

        dest = self._inside(self.dest_dir, [self.base_directory])
        if dest is None or dest == os.path.realpath(self.base_directory):
            return self.format_error(
                error="dest_dir outside the work area",
                reason=f"{self.dest_dir!r} is not a directory under base_directory.",
                suggestion="Leave dest_dir out (default 'models').")

        # --- download and check every archive before writing anything -----
        plans = []
        for name in names:
            url = CMS_MODEL_URL + name
            try:
                data = _download(url)
            except FetchError as e:
                return self.format_error(
                    error="Model archive not published" if e.not_found
                    else "Download failed",
                    reason=e.reason,
                    context="Nothing was written.",
                    suggestion=("Check the name against the card set's "
                                "_extramodels.dat; a model not in the CMS web "
                                "area cannot be used through _extramodels.dat."
                                if e.not_found else
                                "Call again; if it keeps failing, stop and report."))
            kind = _archive_kind(data)
            if kind is None:
                head = data[:120].decode("utf-8", "replace").strip()
                return self.format_error(
                    error="Download is not an archive",
                    reason=f"{url} returned {len(data)} bytes starting {head!r}.",
                    context="Nothing was written.",
                    suggestion="Stop and report: the web area answered with "
                               "something other than the model.")
            files, dirs, bad = _members(data, kind)
            if bad:
                return self.format_error(
                    error="Archive refused", reason=f"{name}: {bad}.",
                    context="Nothing was written.")
            ufos = _ufo_dirs(files)
            if not ufos:
                return self.format_error(
                    error="No UFO in the archive",
                    reason=f"{name} has no directory with both particles.py "
                           "and parameters.py.",
                    context="Nothing was written.")
            sha = hashlib.sha256(data).hexdigest()
            tops = _top_level(files + dirs)
            loose = [f for f in files if os.sep not in os.path.normpath(f)]
            if loose:
                return self.format_error(
                    error="Archive refused",
                    reason=f"{name} has files at its top level ({', '.join(loose[:5])}); "
                           "they would be unpacked loose into "
                           f"{self.dest_dir}.",
                    context="Nothing was written.")
            same, clash = [], []
            for t in tops:
                target = os.path.join(dest, t)
                if not os.path.lexists(target):
                    continue
                try:
                    with open(os.path.join(target, RECORD_NAME)) as fh:
                        rec = json.load(fh)
                except (OSError, ValueError):
                    rec = {}
                (same if rec.get("sha256") == sha else clash).append(t)
            if clash:
                return self.format_error(
                    error="Model directory already exists",
                    reason=f"{', '.join(os.path.join(self.dest_dir, t) for t in clash)} "
                           f"exists and did not come from this copy of {name}.",
                    context="Nothing was written or overwritten.",
                    suggestion=f"Pass another dest_dir (e.g. "
                               f"'{self.dest_dir}/cms'), or read the existing "
                               "directory with InspectUFO.")
            plans.append({"name": name, "url": url, "data": data, "kind": kind,
                          "sha256": sha, "tops": tops, "ufos": ufos,
                          "already": bool(same) and len(same) == len(tops)})

        # --- unpack ----------------------------------------------------------
        os.makedirs(dest, exist_ok=True)
        rel_dest = os.path.relpath(dest, os.path.realpath(self.base_directory))
        models = []
        for plan in plans:
            if not plan["already"]:
                stage = os.path.join(dest, f".fetch-{os.getpid()}-{int(time.time())}")
                try:
                    _unpack(plan["data"], plan["kind"], stage)
                    for t in plan["tops"]:
                        os.replace(os.path.join(stage, t), os.path.join(dest, t))
                finally:
                    shutil.rmtree(stage, ignore_errors=True)
                record = {"schema": SCHEMA_VERSION, "archive": plan["name"],
                          "url": plan["url"], "sha256": plan["sha256"],
                          "bytes": len(plan["data"]),
                          "fetched": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                          "host": socket.gethostname()}
                for t in plan["tops"]:
                    _write_json_atomic(os.path.join(dest, t, RECORD_NAME), record)
            for u in plan["ufos"]:
                full = os.path.join(dest, u)
                # gridpack_generation.sh unpacks into MG5's models/, so only a
                # UFO at the archive's top level is importable by bare name.
                top = os.sep not in os.path.normpath(u)
                entry = {"archive": plan["name"],
                         "ufo_dir": os.path.join(rel_dest, u),
                         "import_name": u if top else None}
                entry.update(_describe_ufo(full))
                if not top:
                    entry["note"] = (f"The UFO is at {u} inside the archive, not "
                                     "at its top level: MG5 will not find it "
                                     "by a bare name.")
                elif "default" in entry["restrictions"]:
                    entry["note"] = (f"`import model {u}` applies "
                                     "restrict_default.dat; use "
                                     f"`import model {u}-full` for no restriction.")
                models.append(entry)

        return json.dumps({
            "status": "ok",
            "schema": SCHEMA_VERSION,
            "already_fetched": [p["name"] for p in plans if p["already"]],
            "models": models,
            "how_to_use": (
                "In the proc card, `import model <import_name>` or "
                "`import model <import_name>-<restriction>`, and list the "
                "archive name in <process_name>_extramodels.dat; never a path. "
                "Set parameters in <process_name>_customizecards.dat with "
                "`set param_card <block> <index...> <value>`. A restriction "
                "removes the parameters it sets to zero; every parameter "
                "you do not set keeps the default shown here. Read couplings "
                "and vertices with InspectUFO(ufo_dir=...)."),
        }, indent=2, default=str)
