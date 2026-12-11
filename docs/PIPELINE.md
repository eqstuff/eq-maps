# The zone-guide pipeline

How a new zone goes from a Good's map file to a published guide, step by step, with each step classified by who can do it:

* **D** – deterministic: a script does it, same input, same output. Re-runnable, testable.
* **A** – AI judgement (probabilistic): needs reading a plot, a label list or prose and making a call. Different runs can differ, so every A step ends at a **gate** (a check or a human look).
* **H** – human decision: a taste, game-knowledge or ownership call that nobody else can make (or an in-game fact).

`tools/validate.py` implements the D gates. The skill `eq-zone-guide` (installed in the owner's Claude) drives the whole thing.

## What exists today (evaluation)

**Solid**
* The generic tools are genuinely generic: all zone knowledge sits in `tools/zones/<zone>.py` (about 270 lines for Arx Mentis), so a second zone is mostly data entry plus judgement.
* The build is one command, deterministic, and committed output makes regressions diffable (`routes.json` is the baseline).
* Parsing, level detection, ramp clustering, routing, the page generators and the cheat sheet are all D and need no per-zone code.

**Weak (found while reviewing)**
* Validation was ad hoc: scratch scripts in `/tmp`, console messages (`far-snap nodes`, `sealed rooms`) and eyeballing. None of it was in the repo. Now: `tools/validate.py`.
* Docs drifted: `ADAPTING.md`/`DESIGN.md` still describe the walkable-grid pipeline and Brewall; the working path for Good's maps is `STRAIGHT_ROUTES` plus hand-divided floors. `LESSONS.md` is chronological, not organised by step.
* The most expensive step (dividing multi-room floors into rooms and corridors) is entirely manual and was redone about ten times as the owner's preferences were discovered. Those preferences are now written down as defaults (next section) so the next zone starts from them.
* Some structure that could be derived is typed by hand: `CORRIDOR_GROUPS` (rules are mechanical once the piece graph exists), `ROOM_BOX` (could default from the walls around the label).
* No in-game verification record exists; `/loc` orientation is derived, not verified.

## Defaults learned from the owner (apply unless told otherwise)

1. People think in **places and paths**, not floors: the diagram's boxes are rooms (and corridors that matter), never whole floors where a floor holds several rooms.
2. **All links look the same.** A ramp between floors is just another exit row on the place it starts from; no separate visual language for "between floors".
3. A corridor with **no decision to make** (one way in, one way out, or two links) is not a place: its halves belong to the places it joins. A corridor with a real choice (T-junction, several exits) is a place, and its exits must point in different compass directions.
4. A place that **wraps another** (a ring corridor around a ward) is one place.
5. Landings too small to matter are **folded** into the floor they hang off.
6. Every place is selectable as From/To; searchable points (NPCs, zone lines, safe spots) resolve to their place.
7. Headings to leave by are shown on every link a route uses; locations are `/way` chips (never bare `/loc`).
8. Never claim in-game verification that has not happened.
9. The page must stay usable at 400 px wide with no clipped lines.

## The pipeline

| # | Step | Class | Tool / how | Gate |
|---|------|-------|-----------|------|
| 0 | Choose the zone; confirm it is multi-level enough to be worth it; confirm audience/publishing target | **H** | – | – |
| 1 | Fetch maps (clone Good's repo), locate `<zone>.txt` and `_1.._3` label layers | **D** | `tools/fetch_maps.sh` | files exist, parse (V-C1) |
| 2 | Survey: Z histogram, sloped clusters, label list | **D** | `tools/analyze_levels.py` | – (input to step 3) |
| 3 | Propose floor levels from histogram peaks; merge peaks within ~5; flag jittery/cave bands | **D** to propose, **A** to finalise | script output + reading label names on each floor | V-D1: unassigned segments ≈ 0; every level has walls |
| 4 | Name floors (from room-label prefixes and what connects), order top to bottom, mark landings and sky platforms | **A**, owner may rename (**H**) | – | V-C2 completeness |
| 5 | Ramp/link detection and tuning (`STAIR_TOL`, `MERGE_GAP`, `flat_level` collapse for caves) | **D** detection, **A** tuning | `model.py`; sweep parameters, read warnings | V-D3/D4/D5: no isolated level, no dangling ends, chained flights flagged |
| 6 | Classify labels: room / NPC / zone line / mission marker / noise; build `ROOM_LABELS`, `label_kind` rules | **A** (first pass), **H** confirms the room list | label dump | V-C3 every key exists; V-C5 room near its floor's walls |
| 7 | Fix floating label heights (`room_level`), add unlabeled hubs (`EXTRA_ROOMS`) | **D** detects, **A**/**H** decide | V-C5 output | V-C5 clean |
| 8 | Portals / teleports, safe spots, zone-line coordinates not in the map | **H** (game knowledge, `/loc` numbers) | `PORTALS`, `EXTRA_POINTS` | V-C4 references exist |
| 9 | Decide which floors need division (several rooms joined by corridors) | **A** proposes (D heuristic: ≥3 rooms on a floor), **H** approves | `plot_floor.py` plots | – |
| 10 | Divide a floor: corridor pieces, edges, via points, ramp attaches, room boxes | **A** (reads zoomed plots; the hardest and least reliable step) | `plot_floor.py`, iterate | V-C6/C7/C8 structure; V-G routes sane; plot re-read by a second pass |
| 11 | Group pieces into corridor features; fold pass-through corridors and wrappers | **D** possible (rules above), currently **A** | – | V-C7 warns on ≤2-link corridors |
| 12 | Build | **D** | `./build.sh <zone>` | exit 0 |
| 13 | Write page text: floor notes, intro, limits, source notes | **A**, **H** approves wording | – | no verification claims (checked by review) |
| 14 | Validate | **D** | `tools/validate.py … --site … --browser --baseline …` | 0 errors; every warning fixed or waived with a reason |
| 15 | Visual review at desktop and 400 px; click-through of a few routes | **A** (screenshots) then **H** | headless browser | owner sign-off |
| 16 | In-game spot check of ramps and one heading | **H** | `validate.py --spotcheck` card | recorded in the zone file |
| 17 | Commit, push, publish, add to the site index | **D** | git; Pages workflow | page loads from the published URL |
| 18 | Feedback loop: owner reacts to the live guide | **H**; changes are **A** | – | rerun step 14 after every change |

## Validation layers

| Layer | What it proves | Status |
|-------|----------------|--------|
| C config lint | the zone file is complete and self-consistent (levels, names, order, room labels exist, portals reference real rooms, divided floors connected, every piece in an edge and grouped, rooms have boxes that contain them, no pass-through corridors) | implemented |
| D data checks | the map supports the config: few unassigned segments, no empty levels, ramp ends touch walls, no isolated levels, unmatched slopes that continue a known ramp (chained flights) | implemented |
| G graph checks | every pair of places routable, routes symmetric, no unnamed steps, no huge steps, same-floor detours flagged | implemented |
| O output checks | `routes.json` and `index.html` agree: every route's boxes exist, every place appears, every pair has a route, version hash matches, no `undefined`/`NaN`/`None` text | implemented |
| B browser smoke | pages load without console errors at 1300 px and 420 px, picking two places highlights a route, no sideways scroll | implemented (needs Playwright) |
| R regression diff | what changed in `routes.json` vs a baseline, and how many routes now use different ramps | implemented |
| W waivers | a reviewed warning is recorded in the zone file with a reason, so reruns stay quiet and the reasoning is kept | implemented (`WAIVERS`) |
| S spot-check card | in-game targets (`/way` for ramp feet/heads and rooms, one heading) | card generated; verdicts are **H** |

Gaps not yet automated: comparing a floor's plot with its division visually (still a person or a second AI pass), automatic pixel-diff of screenshots between builds, and an independent source of truth for floor names.

## Where AI judgement is risky, and the guard rails

* **Reading plots to place corridor pieces and via points** (step 10): coordinates are read by eye and can be off by 10–20 units, and gaps in the outlines are ambiguous. Guards: coordinates always come from the gridded plot, `validate.py` checks via points are near walls and boxes contain their rooms, and the owner's game knowledge overrides (the S19 landing was wrong until the owner said the route passes the Stasis Lab).
* **Classifying labels** (step 6): NPCs vs rooms vs markers. Guard: owner confirms the room list; `label_kind` rules are explicit and listed.
* **Writing page text** (step 13): must not claim verification; must describe the data source and limits accurately.

## Findings the validator raised on Arx Mentis (open)

* S13 and S17 appear to be **chained flights** (a sloped cluster continues them), like S19 was. If their real landing is at the far end, routes that use them end in the wrong place. Worth an in-game check.
* Two sloped clusters in the cave (z 113–136 and z 136–154, x ≈ −477…−378) reach no declared level at one end: probably cave terrain, but unconfirmed.

## Automation opportunities (highest payoff first)

1. `suggest_zone.py`: from the survey, write a draft zone file (levels from peaks, floor names from label prefixes, label classification candidates) so steps 3–7 start from a draft instead of a blank file.
2. Derive `CORRIDOR_GROUPS` automatically from the piece graph (rules in default 3/4) and keep the file only for overrides.
3. Default `ROOM_BOX` from the wall segments around a room's label (convex region), so only exceptions are typed.
4. Skeleton-based corridor piece suggestion from the outlines (hard because of gaps; keep the human/AI step but start from a proposal).
5. Screenshot regression between builds.
