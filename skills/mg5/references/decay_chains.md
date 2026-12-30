# Decay-chain syntax in MadGraph: when each form works

## Decision tree

```
Need a decay chain in MG5?
│
├── 1 level (e.g. h > b bbar)                        → just `generate p p > h, h > b bbar`
├── 2 levels, distinct particles (top + antitop)     → parens per top:
│                                                       `generate p p > t t~,
│                                                          (t > b w+, w+ > l+ vl),
│                                                          (t~ > b~ w-, w- > l- vl~)`
├── 2 levels, identical particles (h > zz, z > 4l)   → comma chain often OK,
│                                                       BUT verify LHE has full final state.
├── 3+ levels                                        → PREFER explicit n-body ME with NP=N
│                                                       (the comma chain often only unfolds 2 levels).
└── Need to factor production from decay,             → MadSpin (post-processing).
    or want easy reweighting,
    or n-body ME blows up combinatorially.
```

## What goes wrong with deep comma chains

For a 3-level cascade with identical intermediates like
```
ta- > mu- phid, phid > Ap Ap, Ap > mu+ mu-
```
MG5 reports "1 processes with 2 diagrams" but the LHE writes only the first two levels:
the two A's appear as `status=1` (final), and the muons that should come from them are missing.
The matrix element is computed correctly internally, but the LHE record is truncated.

This is a known shape of the issue — search the `mg5amcnlo` Launchpad for "decay chain truncated" or
"compute_widths cascade".

## Reliable workaround: explicit n-body ME with order constraint

Count the BSM vertices on the cascade you want. For the cascade above:
- 1 LFV vertex (`tau-mu-phid`)
- 1 `phid-Ap-Ap` vertex
- 2 `Ap-mu-mu` vertices (kinetic mixing carries `NP=1` per vertex via `eps`)

Total: `NP = 4`.

Then write the full final state and constrain:
```
generate ta- > mu- mu- mu- mu+ mu+ NP=4
```

MG5 generates only diagrams with exactly 4 NP-tagged vertices — which uniquely picks out the cascade.
The LHE then contains the full chain (intermediates as `status=2`, all 5 muons as `status=1`).

## When parenthesized chains work

For a 2-level chain with two **distinct** decaying particles, parens isolate them:
```
generate p p > t t~,
  (t > w+ b, w+ > l+ vl),
  (t~ > w- b~, w- > l- vl~)
```

For two **identical** intermediates (e.g. h > z z, then each z > l+l-):
```
generate p p > h > z z, z > l+ l-
```
or
```
generate p p > h, (h > z z, z > l+ l-)
```
both should work in 4.6+. The relevant MG5 docs: <https://cp3.irmp.ucl.ac.be/projects/madgraph/wiki/FAQ-General-6>.

## When MadSpin is the right tool

MadSpin is a separate program that:
- Takes an LHE produced WITHOUT decay chain,
- Decays selected particles in-place,
- Preserves polarization information through the decay (within an approximation).

Use MadSpin when:
- The production is expensive but the decay is cheap, and you want to vary decay channels without re-generating production.
- Some decays are not in the model but you have an analytic shape.
- The matrix element with the explicit final state is too large (combinatorial blowup).

Drawback: MadSpin loses some spin correlations across the production-decay boundary.

Trigger from MG5 card:
```
import model X
generate p p > t t~
output run01
launch
shower=Pythia8
madspin=ON
done
```
The MadSpin card lets you specify `decay t > b w+, w+ > l+ vl` etc.

## Useful order constraints

From MG5 2.9.18's `generate` help and its parser (`madgraph_interface.py`):
"`==` request exactly that number of coupling while `=` is interpreted as
`<=`", and it prints "Interpreting 'NP=4' as 'NP<=4'" when it does.

| Syntax | Meaning |
|---|---|
| `NP=N`           | At most N NP-tagged vertices (`NP=0`: none) |
| `NP==N`          | Exactly N |
| `NP<=N`          | At most N |
| `NP>N`           | More than N |
| `NP^2==N`        | Squared-amplitude order: the interference term with coupling^N |
| `/ z h a`        | No Z, H or photon as a propagator anywhere (s- or t-channel) |
| `$$ z h`         | No Z or H in an s-channel |
| `$ z h`          | No on-shell Z or H in an s-channel |

## Where coupling orders go in a decay chain

MG5 (`extract_decay_chain_process`) reads a decay-chain line piece by piece:
the production is the text before the first comma, each decay the text up to
the next comma or closing parenthesis.

- A one-step decay in parentheses, `(A > b c)`, has them removed, so what
  follows belongs to it: `(t~ > b~ w-) QCD=0` gives "Trying process:
  t~ > b~ w- QCD=0".
- After a decay chain with its own decays, `(t~ > b~ w-, w- > e- ve~) QCD=0`,
  the text up to the next comma is dropped: no process gets QCD=0.
- Orders after `@N` are the whole process's: `... @1 QCD=0` reaches the
  production and every decay.
- With no order on the production MG5 picks the lowest `WEIGHTED` it finds
  ("Trying coupling order WEIGHTED<=2: WEIGTHED IS NP+QCD+2*QED"). A
  new-physics order with hierarchy 1 weighs as much as QCD, so two NP vertices
  (a t-channel exchange in pair production) pass with two QCD ones.

Checked on LPC with MG5 2.9.18 on 2026-12-30 (heptapod's fixtures in
`tools/mg5/test_files/logs/mg5_2_9_18_order_placement.txt`). Diagram counts
for the CMS S1 leptoquark UFO (`LO_LQ_S1_runningPtclWidth`, unrestricted,
default `p`), `p p > S1m13 S1m13*, (S1m13 > u e-), (S1m13* > u~ e+)` with the
production written as:

| Production | Diagrams | `u u~` | `u c~` |
|---|---|---|---|
| `p p > S1m13 S1m13*` (MG5 picks `WEIGHTED<=2`) | 34 | 4 | 3 |
| `p p > S1m13 S1m13* QCD=2` | 34 | 4 | 3 |
| `p p > S1m13 S1m13* NP=0` | 10 | 1 | — |
| `p p > S1m13 S1m13* / e+ e- mu+ mu- ta+ ta- ve vm vt ve~ vm~ vt~` | 10 | 1 | — |
| `p p > S1m13 S1m13* $$ e+ e- mu+ mu- ta+ ta-` | 34 | 4 | 3 |

`u u~` has the s-channel gluon and three lepton exchanges; `u c~` only lepton
exchanges, through Yukawa couplings MG5 keeps because the model has no
`restrict_default.dat`. Setting them to zero in the customizecards zeroes
those subprocesses but leaves them in the matrix element; a restriction card
(`import model <UFO>-<name>`) removes them. With one leaving only yRR(1,1),
`u c~` is gone and `u u~` has 2 diagrams (gluon and electron exchange): a
restriction does not remove a t-channel exchange whose coupling is not zero.

CMS's `S1LQ_TLTL_proc_card.dat` writes `... (top2 > bottom Wboson2, (Wboson2 >
l3 nu3)) QCD=2 QED=2 NP>0 @0`. On its filled copy
(`LQ_Cards/TLTL/ele/L/S1LQ_TLTL_ele_M-500_yukL-0pt01`) MG5 printed "Trying
coupling order WEIGHTED<=4" and all 60 subprocesses it tried were
`WEIGHTED<=4`: the three orders were dropped.

## Useful diagnostic: inspect the diagram set

After `output`, MG5 writes the diagram set to PNG/EPS. To audit which topologies are kept:
```
SubProcesses/P*/diagrams.html        # browse
SubProcesses/P*/matrix.f             # actual amplitude
```
If the diagrams don't match your topology expectation, your order constraint is wrong.
