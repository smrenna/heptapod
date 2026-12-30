"""
# object_keys.py is a part of the HEPTAPOD package.
# Copyright (C) 2025 HEPTAPOD authors (see AUTHORS for details).
# HEPTAPOD is licensed under the GNU GPL v3 or later, see LICENSE for details.
# Please respect the MCnet Guidelines, see GUIDELINES for details.

Which objects an event of a one-collection JSONL file holds, for the tools
that read one collection per file (FilterByDeltaRTool,
ResonanceReconstructionTool): data.particles or data.jets.

A file with both is the form NanoAODToJSONLTool writes (leptons and photons
in data.particles, jets in data.jets). Those tools used to take
data.particles from it without a word, so its jets were never read; a file
with neither (data.electrons, written by hand in the 2026-12-30 LPC run) was
refused without saying how to make one.
"""
from typing import Any, Dict, List

RECIPE = (
    "Make one file per collection with the selection tools: "
    "GetHardestNTool(n_hardest=2, pdgids=[11, -11]) for the two leading "
    "electrons (data.particles), GetHardestNJetsTool(n_hardest=100) for all the "
    "jets (data.jets); then FilterByDeltaRTool([leptons, jets], "
    "delta_r_threshold=0.4, filter_mode='remove_second', apply_to_arrays=[1]) to "
    "drop the jets that are the electrons, and GetHardestNJetsTool(n_hardest=2) on "
    "the cleaned jets.")


class ObjectKeyError(ValueError):
    """An event whose collection cannot be told: error, reason, suggestion."""

    def __init__(self, error: str, reason: str, suggestion: str = RECIPE):
        super().__init__(reason)
        self.error, self.reason, self.suggestion = error, reason, suggestion


def event_objects(event: Dict[str, Any], where: str) -> List[Dict[str, Any]]:
    """The event's data.particles or data.jets; ObjectKeyError when it has
    both or neither. `where` names the file and event for the message."""
    data = event.get("data")
    if not isinstance(data, dict):
        raise ObjectKeyError("Invalid Format", f"{where} has no 'data'.")
    has_particles, has_jets = "particles" in data, "jets" in data
    if has_particles and has_jets:
        raise ObjectKeyError(
            "Two collections in one file",
            f"{where} has both data.particles and data.jets, as "
            "NanoAODToJSONLTool writes them (leptons and photons, and jets). This "
            "tool reads one collection per file, and from this one it would take "
            "the particles and never the jets.")
    if has_particles:
        return data["particles"]
    if has_jets:
        return data["jets"]
    keys = ", ".join(f"data.{k}" for k in sorted(data)) or "nothing"
    raise ObjectKeyError(
        "No collection to read",
        f"{where} has neither data.particles nor data.jets (it has {keys}).")
