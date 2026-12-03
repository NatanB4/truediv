# How TrueDiv was built

[Português](como-foi-feito.md)

TrueDiv was *vibe coded*. AI agents wrote the code. The owner, a Path of Exile 2 player, defined the product, its rules, and what could ship. An AI tech lead split up the work, coordinated separate implementers, and brought their changes together.

## How the work was organized

Each task had a Git worktree and acceptance criteria. A progress file tracked the status of each part, and the owner's decisions were dated. An independent reviewer gave the final review on each change. The process capped review at two rounds per part. A newly discovered issue became a separate task with a fresh reviewer.

The integration procedure required running the full local test suite on the exact commit slated for `main`. During periods when GitHub CI was disabled for app changes, those local checks took place before merging.

## Rules for interacting with the game

Capture is passive by default. The project prohibits reading or injecting game process memory and moving the mouse. The only key the app can send is the inventory key, after player confirmation, on detection of a map exit and while the game is focused. If the inventory is already open, the app reads the grid without sending a key. It closes only the inventory it opened. [Contributor rules](../AGENTS.md)

The reader uses catalog artwork and deterministic image matching. The exceptions use lightweight methods that run on the CPU. Stack digits use kNN with local examples to compare digit shapes. For unique items, MobileNetV2 and lightweight classifiers trained on synthetic variations of catalog icons narrow the candidate list. Correlation with the icon still makes the final decision. [Contributor rules](../AGENTS.md) · [Architecture](arquitetura.md)

## How changes were checked

Tests start from acceptance criteria. An assertion should fail before the fix and pass after it. Contract tests cover communication between the overlay and engine. Regression tests cover cases such as re-entering the same map and calculating totals for a period. The pre-commit hook runs ESLint and Prettier for the overlay and Ruff for Python on staged files. [Command contract](../tools/command_fields_test.mjs) · [Period totals](../tests/test_period_totals.py) · [Hook](../overlay/.husky/pre-commit)

During publication prep, the syntax trees of the Python engine modules in `truediv/` were compared with those on `main`, ignoring docstrings. The comparison verified that the editorial cleanup preserved the executable code.

## How the reader was measured

The internal target is **99% accuracy on cells containing catalog items**. Empty cells are excluded, and item identification and quantity are scored separately. The gate fails closed. Missing measurements, incomplete results, and cases still awaiting review prevent a pass. [Reader target and limits](../README.md#known-limits)

Each blind test set is frozen before evaluation and scored once. It then becomes development data. The next blind test requires fresh data. Reader changes require evidence, a gate check, and the owner's approval. TrueDiv is experimental, still misreads items, and makes no guaranteed accuracy claim. Further validation of reading time and stash reading were deferred. [Known limits](../README.md#known-limits)

## Data and numbers

Player screenshots and data stay out of Git. Agents test the app with synthetic data. The support bundle is generated locally and masks paths and secrets in logs. Sharing a labeled crop requires consent and is off by default. [Privacy and network](../README.md#privacy-and-network) · [Support bundle](../truediv/support_bundle.py) · [Synthetic grids](../tests/synthetic_grids.py)

An item without a quote stays out of the total and retains an uncertainty indicator. In the UI, `~` means estimated and `?` means incomplete. The engine applies the profit rule, loot value minus entry cost, and the overlay displays the values it receives. Related writes for a reading use a single transaction, and files such as the support bundle are written by atomic replacement. [Profit indicators](../README.md#what-firm--and--mean) · [Map model](../truediv/run_model.py) · [Reading writes](../truediv/engine_late.py)

## How the code was opened

The public tree was prepared from an inclusion manifest. The export was scanned for secrets, personal data, and names. An independent audit reviewed the resulting copy, and findings were fixed in the source. The public repository starts with a reviewed tree and a fresh history.
