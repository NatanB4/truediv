# How TrueDiv was built

English | [Português](como-foi-feito.md) | [日本語](how-it-was-built.ja.md)

TrueDiv was *vibe coded*. AI agents wrote the code. I play Path of Exile 2
and defined the product, the capture rules, and what could ship.
I used one AI as tech lead and others as implementers.

The first commit was on November 23, 2026. v1.0.0 shipped on December 3, 2026.
The private development repository had about 925 commits.
The public repository starts with a fresh history.
The suite has 5,344 Python tests and 1,202 overlay tests run with Node.

## Decisions I made

- **Passive capture.** I prohibited reading or injecting game memory and
  moving the mouse to keep capture passive by default. The inventory key
  is the only permitted key. The app sends it after the player confirms the key
  and when it detects a map exit. It checks game focus before every keypress.
  If the inventory is already open, the app reads the grid directly.
  It closes only the inventory it opened. [Contributor rules](../AGENTS.md)
- **Item recognition.** I chose to match catalog artwork by image
  correlation. I prohibited training models to recognize items and
  approved each exception separately.
  - **November 23.** I approved a lightweight kNN classifier with local
    examples to compare the shapes of stack digits.
  - **November 24–25.** I approved CPU-only MobileNetV2 in ONNX, with
    classifier heads trained on synthetic variations of catalog icons.
    The model shortlists unique items. Confirmation requires correlation
    with the icon. [Contributor rules](../AGENTS.md) · [Architecture](arquitetura.md)
- **November 25. One use per blind test set.** I decided to freeze each set before measuring it. After measurement, it becomes development data. I required fresh data to keep the next test blind.
- **November 26. Opt-in crop sharing.** I approved collection to improve the reader, with explicit consent and off by default. Each upload contains only the labeled cell as raw 64×64 RGB pixels, with an anonymous ID generated using HMAC. I required a strict schema and import into quarantine.
- **November 27. Inventory key suggestion.** I authorized read-only access to the game's configuration file on disk to find the configured key. The app suggests the key once. Confirming or dismissing it clears the suggestion for future launches.
- **Internal target of 99%.** I required evidence, a passing gate, and my approval for reader changes. The gate fails closed so incomplete measurements block approval.
- **Missing price quote.** I kept the item out of the total to avoid treating a missing price as zero. I kept the uncertainty indicators (`~` and `?`).
- **Player data.** I kept player data out of Git and gave agents synthetic data so they could test without exposing player captures.
- **Licenses before opening the code.** I had asked for the same visual
  effect as another tracker. The audit found a verbatim copy without a
  license. The effect was rewritten in a clean room from the requirement.
  I included third-party notices and the FFmpeg source code (LGPL) in the
  installer and the release.
- **Release scope.** I limited the release to the landing page and the repository. I left the video for later.

### December 3 — Competitor study

I only learned that similar tools existed near the end of development. TrueDiv was designed before I knew about them. When I found them, I studied what they do to see if any technique could improve my reader.

- I turned the techniques into prototypes behind flags and ran A/B tests on my development sets.
- I approved only the change with no measured cost. Quantity stays pending when digit templates are missing.
- I left crop deduplication out. Duplicates accounted for 0.08%, and processing time stayed the same.
- I left out the margin over the runner-up item. It added cases for review without a measured gain.
- I implemented the prototypes without copying code from these tools.

I compared the approaches used by MrW Overlay and Juice Journal (both open source, MIT) and Juice Tools (web-based, closed source), without running the tools or measuring their accuracy. I found shared techniques such as caching by pixel hash. MrW Overlay and TrueDiv use normalized correlation.

| Area | What I saw in the study | What I implemented in TrueDiv |
| --- | --- | --- |
| Image input | The player uploads a screenshot to the Juice Tools web service at the end of the session. | The app reads the inventory on map exit (the automatic key only after the player confirms it). Reading runs offline on the PC. The network is used for prices and the catalog and, only if the player opts in, for price suggestions and crop uploads. |
| Items spanning multiple cells | MrW Overlay rejects the parts. Juice Journal does not reconstruct the item. | A divider classifier and a global solver reconstruct the item. |
| Unique items | Outside the tracker scope in MrW Overlay and Juice Journal. | Lightweight shortlisting and confirmation by correlation with the icon. |
| Profit | Not assessed. | Net profit per map (loot value minus entry cost), p25/p50/p75, and Div/h in the map and across the session. |
| Uncertainty | Not assessed. | Unpriced items stay out of the total and are flagged. Uncertain quantities stay pending for review. |
| Accuracy validation | Not assessed. | A gate that fails closed, single-use blind tests, and an internal target of 99%. |

#### Technical decisions in the reader

- **Items spanning multiple cells.** I use logistic regression on the 103 boundaries between neighboring
  cells, with about 30 cheap pixel features (color, gradient, center line, and artwork continuity). A
  global solver picks valid-size rectangles that best explain the whole grid's boundaries, preserving large items that cell-by-cell decisions can break up.
- **Unique items.** I calibrate catalog icon scale by item size to match how the game draws it.
  I use normalized cross-correlation (NCC) at half resolution, with ±1 px shifts, masking sockets
  and the liquid in 1×2 flasks. The lightweight model shortlists candidates. Confirmation requires
  NCC and can be vetoed by a second source of evidence. For 1×1 items, a currency icon that ties or
  beats the unique's NCC vetoes it. This reduces the risk of runes, tablets, or fragments that resemble rings and amulets inflating profit.
- **Currency cascade.** I use the expanded reader on 1×1 items the first currency reader left unrecognized,
  including unique candidates for the veto. I require a minimum NCC and a margin over the best equipment
  or unique icon to reject lookalikes. An earlier benchmark on the native development set recorded 69/69 currency items, zero false positives, and 12–16 ms per cell.
- **Similar silhouettes.** I compare color and contours inside the icon to distinguish nearly identical shapes.
- **Stack digits.** I use templates and shape-based kNN with real labeled examples. I distinguish a number
  read successfully, no digit, and an uncertain reading. With no digit, quantity is 1. For stackable
  items, uncertainty or incomplete templates leave quantity pending. I leave ambiguous readings out of profit for review.
- **Exact cache.** I use 128-bit BLAKE2b over the pixels each result depends on, in a bounded, thread-safe
  LRU. Most of the grid stays the same between the hideout and the return from a map, so I reuse
  results identical to those I'd get by recalculating them.
- **Tooltip.** I reuse hidden items from the last complete read if no real change was detected in their
  cells and no item straddles the edge of the covered area. Without that evidence, the overlay asks the player to move the mouse off the items.
- **Passive reading.** I compare thumbnails of the 12×5 grid, with 4×4 pixels per cell, to detect item or stack changes before running a full read.

## How I orchestrated the AIs

I used Claude Code as tech lead, Codex and Claude subagents as
implementers, and Gemini/Antigravity for specific tasks. The tech lead
split up work, wrote contracts, delegated, reviewed, and integrated changes.
It wrote code only when I asked.

I chose the model and effort level by risk. I used the cheapest model for
searches, a mid-tier model for mechanical tasks, and the strongest model
for bugs and reviews. The reviewer used a model at least as strong as
the implementer's. I assigned one owner per file and one Git worktree
per part.

The reviewer was independent. It received only the code and formed its own
judgment. I capped review at two rounds per part. A new finding opened
a new part with a different reviewer. For longer workstreams, I formed
teams and put one reviewer in charge of the cycle. The reviewer sent the
change back to the implementer until it met the completion criteria.

Before merging, I required the full local suite to run on the exact hash
going into `main`. A file lock allowed one heavy process at a time.
That kept the CPU available for measurements and test runs.
After deployment, I checked the pricing server.

I tracked each part in a progress file that a dashboard read. The file
recorded status, blockers, decisions, and validation. Reports were short
and followed a fixed format with **numbered decisions I could answer with
yes or no**. Autonomous overnight runs had limits to prevent competing
processes and end loops that produced no results. In **game mode**, the
agents worked without opening windows or stealing focus while I played.

I kept approval of installer, license, and repository changes for myself.
Agent messages served only as progress records. If a permission was
denied, the agents respected that decision.

## How I structured the prompts

I organized instructions in layers. The same global development rules
applied to every AI. Everyone on the project read the same `AGENTS.md`.
The `CLAUDE.md` file imported it and added the tech lead role.
The task contract completed the instructions.

I wrote each contract in the same format.

1. Objective.
2. Where to read, with references to the files to consult directly.
3. Acceptance criterion in given, when, then format.
4. What was forbidden.
5. Validation commands.
6. Delivery in N lines.

The criterion came before the code. I required a test derived from it
that failed on the assertion before it passed with the change.

I wrote the global rules as **“Do not”** rules. Each came from a real
error found in production or an audit. These were some of the requirements.

- Keep the outcome of technical failures pending confirmation from the partner.
- Keep `NaN` and `Infinity` out of JSON.
- Keep TLS verification enabled.
- Write files using atomic replacement.
- Use an explicit time zone.
- Inject the clock in tests for expiration.

I used portable skills with one `SKILL.md` per skill and test cases.
The same file worked in Claude Code, Codex, and Antigravity.
The tech lead passed the full applicable skill to the implementer.
They covered AI coordination, accuracy measurement with blind tests,
double labeling and Wilson's lower bound, “clueless user” QA, PR review,
design review, and reporting.

I started reviews with `git diff --stat` and asked for relevant log
excerpts. When the context got too large, I handed the state file to
a fresh agent. I required checks on URLs, data, and claims.
Anything still awaiting a check was marked **“unverified”**.

## What went wrong and what I learned

- One blind test fell short of the target. I recorded the measured result.
- Sandboxed implementers could neither commit nor acquire the measurement
  lock. I handed those steps to the tech lead.
- The copied visual effect surfaced only in the license audit.
  I turned that lesson into a rule.
- GitHub CI was off for a period. I used the local suite on the exact
  hash as the pre-merge check.

## How changes were checked

I used contract tests between the overlay and the engine. Regression
tests covered cases such as re-entering the same map and period totals.
The pre-commit hook runs ESLint and Prettier for the overlay and Ruff
for Python on staged files.
[Command contract](../tools/command_fields_test.mjs) · [Period totals](../tests/test_period_totals.py) · [Hook](../overlay/.husky/pre-commit)

While preparing to publish, I compared the syntax trees of the Python engine
modules (`truediv/`) with those on `main`, ignoring docstrings.
The comparison verified that the editorial changes preserved executable code.

## How I measured the reader

I applied the target to cells with catalog items. Empty cells are excluded.
I measured item identification and quantity accuracy separately. Missing
measurements, incomplete results, and cases awaiting review block the gate.
[Reader target and limits](../README.md#known-limits)

TrueDiv remains experimental and still misreads items. The target is internal.
I deferred reading-time validation and stash reading.
[Known limits](../README.md#known-limits)

## Data and numbers

I kept support bundle generation on the user's computer. The bundle masks
paths and secrets in logs.
[Privacy and network](../README.md#privacy-and-network) · [Support bundle](../truediv/support_bundle.py) · [Synthetic grids](../tests/synthetic_grids.py)

I used `~` for estimates and `?` for incomplete readings. The engine
calculates loot value minus entry cost. The overlay displays the result
it receives. Writes for a reading share a transaction. Files such as the
support bundle use atomic replacement.
[Profit indicators](../README.md#what-firm--and--mean) · [Map model](../truediv/run_model.py) · [Reading writes](../truediv/engine_late.py)

## How I opened the code

I used an inclusion manifest to prepare the public tree. The export was
scanned for secrets, personal data, and names. I requested an independent
audit of the exported copy and applied the fixes at the source.
