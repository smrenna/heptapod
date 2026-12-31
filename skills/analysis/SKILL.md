---
name: analysis
bundle: analysis
description: Reconstruct a resonance mass from reco-level events with heptapod's analysis tools, compare the pairings, plot and check the result — NanoAODToJSONLTool (flat NanoAOD to JSONL), CutflowTool, GetHardestNTool, GetHardestNJetsTool, FilterByDeltaRTool (lepton-jet overlap removal), ResonanceReconstructionTool (pairing leading, min_delta_r or balanced; summary m1, m2, both), CalculateInvariantMassTool (the truth mass), NormalizedHistogramTool and RecastLinterTool. Use whenever the user asks for an invariant mass, a mass peak or resolution, a pair-produced X X~ → (l j)(l j) reconstruction (a leptoquark pair, ...), which pairing works best, a mass histogram or summary.json for a plot, a cut flow on JSONL, or a RecastLinter check. Also use proactively before comparing pairings or writing a summary or plot — m1 means something different for each pairing, NanoAOD's jets include the leptons, and RecastLinter's paths are on the tool server.
---

# A resonance mass from reco-level events

The tools work on JSONL events, one collection per file. The chain below is
for X X~ → (l j)(l j), e.g. a leptoquark pair, from flat NanoAOD; other
signatures change the selections in steps 3 and 4, not the shape of the chain.

## 1. The chain

1. `NanoAODToJSONLTool(input_files=[all jobs], output_path=ev.jsonl,
   gen_output_path=gen.jsonl)`. For a condor production, `input_files` is
   the `files` list in `CondorJobStatusTool(job_dir=...)`'s `outputs`. The
   reco leptons and photons are also listed in `data.particles` with an
   integer `id`; jets stay in `data.jets`. `gen.jsonl` holds `GenPart` as
   `data.particles`.
2. `CutflowTool(events_path=ev.jsonl, cuts=[...])` for the cut flow.
   `ApplySelectionTool` reads generator records and Delphes ROOT, not this
   JSONL. Cutflow writes no filtered file. Events without two leptons and two
   jets fail in step 5 and are counted in `n_events_failed`.
3. `GetHardestNTool(n_hardest=2, pdgids=[11, -11])`, which gives the leptons.
4. `GetHardestNJetsTool(n_hardest=100)`, which makes a jets-only file;
   `FilterByDeltaRTool([leptons, jets], delta_r_threshold=0.4,
   filter_mode="remove_second", apply_to_arrays=[1])`; then
   `GetHardestNJetsTool(n_hardest=2)` on the cleaned jets.
5. `ResonanceReconstructionTool([leptons, jets], template="two_body_symmetric",
   pairing=..., reference_mass=..., hist_range=[lo, hi], hist_bins=N)` with
   `pairing` `"leading"`, `"min_delta_r"`, or `"balanced"` (with
   `min_delta_r=0.4`). An event needs two leptons and two jets: with two
   arrays and `min_delta_r`, all three pairings reconstruct the same events.
   `objects_per_event` says how many events had 2, 3 or 4 objects.
6. Truth: `CalculateInvariantMassTool(input_file=gen.jsonl, pdgids=[X],
   particle_indices=[-1], reference_mass=...)`, whose `summary` is computed
   the same way as step 5's.

## 2. Compare the pairings on `summary.both`

Step 5's `summary` has `m1`, `m2` and `both` (m1 and m2 pooled), each with
`n`, `median`, `width_68` and, with `reference_mass`, `fraction_in_window`.
Compare pairings on `both`, never on `m1` alone: `m1` is a different
candidate in each pairing. For `leading` and `min_delta_r` it is the one
holding the leading lepton, so it sits high; for `balanced` m1 and m2 are
alike by construction. In the 2026-12-30 LPC run (1 TeV S1 → e u, 10 000
FastSim events) an agent reported each pairing's `m1`:

| Pairing | `m1` median | `m1` within 10% | `both` median | `both` within 10% |
|---|---|---|---|---|
| `leading` | 1067 GeV | 38% | 958 GeV | 31% |
| `min_delta_r` | 957 GeV | 33% | 847 GeV | 30% |
| `balanced` | 975 GeV | 56% | 976 GeV | 58% |

`m1` overstated `leading` and `min_delta_r`, whose second candidates are
worse. The ranking, `balanced` first, held here; it need not elsewhere. Also
compare `n_events_successful`: a pairing that reconstructs other events is
not compared on the same sample.

## 3. Plot from the histograms, not from the summary numbers

A plot of medians and widths per pairing hides the shape. Pass the same
`hist_range` and `hist_bins` to every pairing; each entry of `histograms` then
has the same `bins`, with `counts` and `not_filled` (events without a
candidate, not in the counts). The pooled distribution of a pairing is its
`m1` and `m2` counts added bin by bin. CalculateInvariantMassTool gives no
histogram: draw the truth as a line at its `summary.median`.

When the plot is made on another machine than the tool server (the laptop,
with the tools served from LPC), the summary file is all that travels: copy
the `bins` and `counts` into it, and make the plot from that file alone.

## 4. RecastLinterTool

Its paths are relative to the tool server's base directory, which is on LPC
when the tools are served from there, not the directory you write plots in.
Give it as `histogram_path` the `output_path` of `NormalizedHistogramTool` (or
a HEPData-style YAML/JSON with `dependent_variables`), with
`raw_selected_total` the sum of its `raw_counts` (`n_entries` also counts
values outside the range): then it checks the normalisation. A summary JSON of
your own is neither and is not read. Report every `warn` in its `checks`. In
the 2026-12-30 run, `histogram_path="plots/summary.json"`, a laptop file, gave
`histogram 'plots/summary.json' not found; cannot check normalization.`, and
the final report did not mention it.

## Quiet failures

Seen at LPC on a 1 TeV S1 → e u sample of 10 000 events:

- **NanoAOD's jets include the electrons.** Without step 4, the two "leading
  jets" are often the electrons themselves. `min_delta_r` then pairs each
  electron with its own jet: the median was 49 GeV, against 979 GeV with the
  jets cleaned (`balanced`, 2026-12-25).
- **One collection per file.** `FilterByDeltaRTool` and
  `ResonanceReconstructionTool` refuse a file with both `data.particles` and
  `data.jets`, such as NanoAODToJSONLTool's `ev.jsonl`, and a file with
  neither; the refusal gives the recipe of steps 3 and 4. Before 2026-12-30
  they read `data.particles` and took the leptons for the jets without a word.
- **Use the last generator copy.** NanoAOD rounds the hard-process copy's
  mass: index 0 gave 395 distinct masses in 10 000 events, the last copy
  (`[-1]`) 9656.
- **Two objects are one pair, not two candidates.** Before 2026-12-30
  `balanced` filled `m1` from an event's only pair: 21 events with no
  electron and two jets gave m1 = m(jj). Such an event now has no candidate.
