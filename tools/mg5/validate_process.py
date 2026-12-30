"""
# validate_process.py is a part of the HEPTAPOD package.
# Copyright (C) 2025 HEPTAPOD authors (see AUTHORS for details).
# HEPTAPOD is licensed under the GNU GPL v3 or later, see LICENSE for details.
# Please respect the MCnet Guidelines, see GUIDELINES for details.
"""
import os
import re
import json
import shutil
import tempfile
import subprocess
from typing import Optional, List

from orchestral.tools.base.tool import BaseTool
from orchestral.tools.base.field_utils import RuntimeField, StateField

# Reuse the heavy lifting already in the MadGraph tool: exec resolution, the
# generate/process error classifier, log distillation, and param_card parsing.
from .mg5 import (
    _resolve_mg5_exec, _classify_mg5_log, _distill_mg5_log, _ANSI_RE,
)
from .process_orders import (
    ADVICE, corrected_line, describe, order_report, unbounded_note)

# "Total: N processes with M diagrams" (the symbolic-stage summary MG5 prints
# after `generate`/`output`). Also the per-subprocess "Process ...: K diagrams".
_DIAG_TOTAL_RE = re.compile(r"(\d+)\s+processes?\s+with\s+(\d+)\s+diagram", re.I)
_PROC_LINE_RE = re.compile(r"^\s*(\d+)\s+processes?", re.I)

# MG5 names of COLOUR-CHARGED particles (quarks, gluon, jet, gluino, squarks).
# Anchored token match so 'b1' but not 'b1' inside another token. Everything
# else (W/Z/photon/Higgs/leptons/neutralinos/charginos/gravitino) is a colour
# singlet. Used to flag a coloured particle decaying to an all-colourless final
# state — physically impossible (colour cannot vanish) and un-showerable.
_COLOURED_TOKEN_RE = re.compile(
    r"^(g|j|p|q|go|[udscbt]|[udscb][lr]|[tb][12])~?$", re.I)


def _colour_inconsistent_decays(process: str) -> list:
    """Find ``(parent > products)`` decays whose parent is colour-charged but
    whose products are all colour singlets — the gluino->W+chargino class that
    compiles (via an off-shell squark) yet leaves unbalanced colour, so Pythia
    cannot construct the colour flow and the shower aborts. Returns a list of the
    offending decay strings. Generic: keys on colour, not any process."""
    bad = []
    for m in re.finditer(r"\(([^()]*?)>([^()]*)\)", process):
        parent = m.group(1).strip().split()
        prods = m.group(2).strip().split()
        if not parent:
            continue
        parent_coloured = any(_COLOURED_TOKEN_RE.match(t) for t in parent)
        prod_coloured = any(_COLOURED_TOKEN_RE.match(t) for t in prods)
        if parent_coloured and prods and not prod_coloured:
            bad.append(m.group(0).strip())
    return bad


class ValidateProcessTool(BaseTool):
    """
    FAST (seconds) symbolic check of a MadGraph process + spectrum WITHOUT
    running event generation. Use this to converge on the right process/decay
    chain and confirm masses BEFORE committing to a multi-minute production run.

    It runs only MadGraph's `import model` + `generate` + `output` (the cheap
    symbolic stage), never `launch`. That stage is exactly where setup errors
    surface — an unknown particle name, a decay with no Feynman diagrams, or a
    typo'd model — so you get the same diagnostics you would otherwise wait
    ~40 minutes for, in seconds. It does NOT compute a cross-section or events
    (use MadGraphFromRunCard for that once this passes).

    It decides nothing about physics: it only reports whether YOUR requested
    process compiles in the model, how many diagrams each subprocess has (0 =
    your decay/process is empty), and the realized BSM spectrum after your
    masses are applied. The choice of process and spectrum remains yours.

    Inputs (runtime):
      - process: the generate line(s), e.g.
        "generate p p > go go, (go > q q~ n1)"  — or multiple lines separated by
        newlines (the first is `generate`, the rest become `add process`).
      - model: the model to import (default "MSSM_SLHA2"); a bare stock name is
        resolved by MG5, or a sandbox-relative UFO path.

    (Masses do not affect whether a process compiles or its diagram count, so
    they are not needed here — confirm the realized spectrum from the
    MadGraphFromRunCard `spectrum_bsm` echo on the actual generation run.)

    A Python 2 UFO, which this MG5 refuses, is checked through a converted
    copy in the call's temporary directory; the model is not changed, and
    model_note says so.

    A coupling order written after the closing parenthesis of a decay
    (`p p > X X~, (X > a b), (X~ > a~ b~) QCD=2`) is refused before MG5 runs:
    MG5 gives it to that decay, or drops it after a decay chain with its own
    decays, and generates the production with orders it picks itself. The
    answer gives the line with the orders moved to the production
    (allow_orders_after_decay=True checks the line as written). When the
    production bounds some of the model's orders, production_orders_unbounded
    names the rest, which MG5 leaves free.

    Output (JSON): {valid, n_subprocesses, total_diagrams, subprocesses
    (each production and decay subprocess MG5 tried, with its diagram count),
    orders_chosen_by_mg5 and orders_note (when MG5 picked the production's
    WEIGHTED order itself), production_orders_unbounded and unbounded_note,
    error/reason/suggestion (on failure),
    distilled_log}.
    """
    # --------------------------- Runtime fields --------------------------- #
    process: str = RuntimeField(
        description="MadGraph generate line(s), e.g. 'generate p p > go go, (go > q q~ n1)'. Multiple lines: first is generate, the rest become add process.")
    model: str = RuntimeField(
        default="MSSM_SLHA2",
        description="Model to import (bare stock name like 'MSSM_SLHA2'/'sm', or a sandbox-relative UFO path).")
    allow_orders_after_decay: bool = RuntimeField(
        default=False,
        description="Check a line that writes a coupling order after a decay's "
        "closing parenthesis as written. MG5 gives such an order to that decay "
        "(or drops it), not to the production. Only when the decay is what you "
        "mean to restrict: leave False.")
    # ---------------------------------------------------------------------- #

    # ---------------------------- State fields ---------------------------- #
    mg5_path: str = StateField(description="Absolute path to top-level MG5_aMC install dir containing bin/mg5_aMC")
    base_directory: str = StateField(default=".", description="Base sandbox root")
    # ---------------------------------------------------------------------- #

    def _setup(self):
        self.base_directory = os.path.abspath(self.base_directory)

    def _model_arg(self) -> str:
        """The model as MG5 should see it.

        MG5 runs in a temporary directory, so a sandbox-relative UFO path
        ('inputs/model') must be made absolute against base_directory or MG5
        reports 'Path inputs/model is not a valid pathname'.  A restriction
        suffix ('inputs/model-no_b_mass') is kept.  Bare stock names and
        absolute paths pass through unchanged.
        """
        model = str(self.model).strip()
        if not model or os.path.isabs(model):
            return model
        base = os.path.abspath(self.base_directory)
        cand = os.path.join(base, model)
        if os.path.isdir(cand):
            return os.path.abspath(cand)
        head, sep, tail = model.rpartition("-")
        if sep and head and os.path.isdir(os.path.join(base, head)):
            return os.path.abspath(os.path.join(base, head)) + "-" + tail
        return model

    def _model_dir(self) -> Optional[str]:
        """The model's UFO directory, for reading its particle names: the
        path _model_arg gives without a restriction suffix, or a stock model
        under mg5_path/models. None when neither is a directory."""
        model = self._model_arg()
        cands = [c for c in (model, model.rpartition("-")[0]) if c]
        if not os.path.isabs(model):
            cands = [os.path.join(str(self.mg5_path), "models", c) for c in cands]
        return next((c for c in cands if os.path.isdir(c)), None)

    def _python3_copy(self, work: str) -> Optional[tuple]:
        """Copy the model into `work` for MG5 to convert, as (the convert
        line, the copy to import, with any restriction suffix). None when the
        model directory is not found.

        MG5 2.9 under Python 3 refuses a Python 2 UFO, and `convert model`
        rewrites the directory it is given, so only a copy in this call's own
        temporary directory is converted; the model itself is not touched."""
        src = self._model_dir()
        if src is None:
            return None
        arg = self._model_arg()
        suffix = ""
        if arg != src and arg.startswith(src + "-"):
            suffix = arg[len(src):]
        elif not os.path.isabs(arg) and "-" in arg and arg.rpartition("-")[0] == os.path.basename(src):
            suffix = "-" + arg.rpartition("-")[2]
        copy = os.path.join(work, "python3_copy", os.path.basename(src))
        shutil.copytree(src, copy, ignore=shutil.ignore_patterns("*.pyc", "*.pyo", "__pycache__"))
        return f"convert model {copy}", copy + suffix

    def _build_card(self, outdir: str, model: Optional[str] = None,
                    first: Optional[List[str]] = None) -> str:
        lines = list(first or []) + [f"import model {model or self._model_arg()}"]
        raw = [l.strip() for l in str(self.process).splitlines() if l.strip()]
        if not raw:
            raw = [str(self.process).strip()]
        for i, pl in enumerate(raw):
            body = re.sub(r"^(generate|add process)\s+", "", pl, flags=re.I)
            lines.append(("generate " if i == 0 else "add process ") + body)
        lines.append(f"output {outdir}")
        return "\n".join(lines) + "\n"

    def _run(self) -> str:
        try:
            self._setup()
        except Exception as e:
            return self.format_error(error="Path Error", reason=str(e))

        try:
            mg5_exec = _resolve_mg5_exec(self.mg5_path)
        except Exception as e:
            return self.format_error(error="Dependency Missing", reason=str(e),
                                     suggestion="Pass a valid mg5_path pointing to MG5_aMC_v*/")

        # Before anything is written: orders MG5 would move off the production.
        raw = [l for l in str(self.process).splitlines() if l.strip()]
        moved = [l for l in raw if describe(l)]
        if moved and not self.allow_orders_after_decay:
            return json.dumps({
                "valid": False,
                "error": "Coupling Order After A Decay",
                "reason": " ".join(describe(l) for l in moved),
                "suggestion": ADVICE + " Or, if the decay is what you mean to "
                              "restrict, call again with allow_orders_after_decay=True.",
                # Only the placement is fixed: QCD=2 on the production still
                # leaves the model's other orders free (see unbounded_note).
                "orders_moved_to_production": "\n".join(corrected_line(l) or l for l in raw),
                "context": "MG5 was not run; nothing was written.",
            }, separators=(",", ":"), ensure_ascii=False)

        work = tempfile.mkdtemp(prefix="validate_", dir=self.base_directory)

        def attempt(tag: str, model: Optional[str] = None, first=None):
            proc_out = os.path.join(work, f"PROC_{tag}")
            card_path = os.path.join(work, f"{tag}_command.txt")
            log_path = os.path.join(work, f"{tag}.log")
            with open(card_path, "w", encoding="utf-8") as f:
                f.write(self._build_card(proc_out, model, first))
            # Importing a model makes Python cache its bytecode in the model's
            # __pycache__ (seen on LPC: two .pyc files from the refused import
            # of a Python 2 model); a check should leave the model as it was.
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            with open(log_path, "w", encoding="utf-8") as logfp:
                completed = subprocess.run(
                    [mg5_exec, card_path], cwd=work, env=env,
                    stdout=logfp, stderr=subprocess.STDOUT, text=True, timeout=300)
            return completed, proc_out, log_path

        try:
            completed, proc_out, log_path = attempt("validate")
            classed = _classify_mg5_log(log_path, self._model_dir())
            model_note = None
            if classed is not None and classed["error"] == "UFO Model Is Python 2":
                copy = self._python3_copy(work)
                if copy is not None:
                    completed, proc_out, log_path = attempt("python3_copy", copy[1], [copy[0]])
                    classed = _classify_mg5_log(log_path, self._model_dir())
                    model_note = (
                        f"The model {self.model} is Python 2, which this MG5 refuses. "
                        "This check converted a copy in its own temporary directory "
                        "and left the model unchanged. GridpackBuild needs nothing: "
                        "genproductions converts the model it downloads "
                        "(gridpack_generation.sh sets auto_convert_model). For "
                        "MadGraphFromRunCard, start the card with `convert model "
                        "<copy>` and import the copy.")

            # A recognized generate/process failure → structured, actionable.
            output_made = os.path.isdir(os.path.join(proc_out, "SubProcesses"))
            if classed is not None or completed.returncode != 0 or not output_made:
                diag = _distill_mg5_log(log_path)
                if classed is not None:
                    return json.dumps({
                        "valid": False,
                        "error": classed["error"],
                        "reason": classed["reason"].replace("the model", f"model '{self.model}'"),
                        "suggestion": classed["suggestion"],
                        **({"did_you_mean": classed["did_you_mean"]}
                           if "did_you_mean" in classed else {}),
                        **({"model_note": model_note} if model_note else {}),
                        "distilled_log": diag,
                    }, separators=(",", ":"), ensure_ascii=False)
                return json.dumps({
                    "valid": False,
                    "error": "Process Did Not Compile",
                    "reason": "MadGraph did not produce a process (no SubProcesses/ "
                              "output) — the generate/output stage failed.",
                    "suggestion": "Read the distilled log; fix the named cause "
                                  "(particle name, coupling order, or syntax) before generating.",
                    **({"model_note": model_note} if model_note else {}),
                    "distilled_log": diag,
                }, separators=(",", ":"), ensure_ascii=False)

            # Success: parse diagram counts + realized spectrum.
            try:
                logtxt = _ANSI_RE.sub("", open(log_path, errors="replace").read())
            except Exception:
                logtxt = ""
            n_sub = total_diag = 0
            m = _DIAG_TOTAL_RE.search(logtxt)
            if m:
                n_sub, total_diag = int(m.group(1)), int(m.group(2))

            result = {
                "valid": True,
                "n_subprocesses": n_sub,
                "total_diagrams": total_diag,
                **order_report(logtxt),
                "note": ("Process compiles. This is a SYMBOLIC check only — no "
                         "events or cross-section. Run MadGraphFromRunCard to "
                         "generate, then confirm its echoed spectrum_bsm matches "
                         "your benchmark point before the full production run."),
            }
            if model_note:
                result["model_note"] = model_note
            if "orders_chosen_by_mg5" not in result:
                result.update(unbounded_note(raw, self._model_dir()) or {})
            warnings = []
            if moved:
                warnings.append("allow_orders_after_decay=True: " + " ".join(
                    describe(l) for l in moved))
            if total_diag == 0:
                warnings.append(
                    "0 diagrams: the process/decay is EMPTY in this model even "
                    "though it parsed — a decay vertex likely does not exist "
                    "(e.g. a third-gen squark decaying to a light quark). Fix the "
                    "decay/process before generating; it will produce no events.")
            # Colour-flow check: compiles but a coloured parent -> all-colourless
            # final state cannot be showered (the gluino->W+chargino class).
            bad = _colour_inconsistent_decays(str(self.process))
            if bad:
                warnings.append(
                    "COLOUR-INCONSISTENT decay(s) " + "; ".join(bad) + ": a coloured "
                    "particle (gluino/squark/quark) is decaying to an all-colourless "
                    "final state. This may compile via an off-shell mediator but the "
                    "LHE will NOT shower (Pythia can't build the colour flow) — you are "
                    "almost certainly missing the quark jets, e.g. write `go > q q~ x1+` "
                    "(3-body) not `go > w+ x1-`.")
            if warnings:
                result["warning"] = warnings[0]
                result["warnings"] = warnings
            return json.dumps(result, separators=(",", ":"), ensure_ascii=False)
        except subprocess.TimeoutExpired:
            return self.format_error(error="Timeout",
                                     reason="symbolic validation exceeded 300s (unusual — a real generate/output is fast)")
        finally:
            shutil.rmtree(work, ignore_errors=True)
