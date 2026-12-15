English | [Português](README.pt-BR.md) | [日本語](README.ja.md)

# TrueDiv

Free, local **per-map loot and profit tracker** for **Path of Exile 2** on Windows. It reads your inventory from the
screen before and after a map and shows what came in, what it is worth and what is left after the entry cost.

> **This product isn't affiliated with or endorsed by Grinding Gear Games in any way.**

> **Before you use it:** the game has rules for third-party apps, and TrueDiv has not been reviewed or approved by
> Grinding Gear Games (GGG). Read [What it does not do](#what-it-does-not-do) and [Risk](#risk), then decide. The risk
> is yours.

## What it does

- **Loot per map:** compares the inventory grid before you enter with the grid when you return to the Hideout.
- **Profit:** loot value minus the entry cost of the strategy you set up, with tablets split across their uses.
- **Maps, time and deaths** from `Client.txt`. Returning to the same instance is a re-entry: the cost is not charged
  again.
- **Div/h** in maps and in the session, and statistics per session, map and league.
- **Overlay** on top of the game and a **dashboard** with history, drops, costs and settings.
- **When in doubt, it says so.** A unique the reader cannot identify waits for confirmation, and an item without a quote
  stays **out of the total** instead of counting as zero.

## What it does not do

- **It does not read or change game memory, inject code or modify game files.** About the process, it only asks Windows
  whether it is still running and whether its window is focused.
- **It does not use your account:** no login, password, session cookie or account API access.
- **It does not move the mouse, click or play for you.** The only key it can send is the inventory key described below,
  and that is off by default.
- **It does not read the clipboard** in this version.

What it reads on your PC:

| Source | Purpose |
|---|---|
| `Client.txt`, read-only | entering and leaving maps, time and deaths. TrueDiv uses area, loading, death and login-server connection lines |
| The screen, only the inventory grid area | the items. In the Hideout, with the game focused, that area is checked about 10 times per second to notice when you open the inventory |
| Windows registry and common folders, read-only | finding `Client.txt`. You can also pick the file yourself |

### The exception: inventory key

**Off by default.** Without it, TrueDiv only reads the inventory when **you** open it.

If you confirm the key in Settings, TrueDiv will **send it on its own** when you return from a map to the Hideout: once
to open the inventory and once to close what it opened. Only with the game focused and with neither that key nor a
modifier held down. If the inventory is already open, nothing is sent. It only accepts a letter, a digit or F1 to F12.

If the inventory stays unconfirmed after a keypress on two map returns, TrueDiv pauses automatic keypresses.
Open the inventory for a passive read or confirm the key again in Settings to resume.

Scene updates in the Hideout do not interrupt a return reading. If TrueDiv rebuilds its view of
`Client.txt` after seeing the inventory grid during capture, the return stays unread. The next complete
Hideout reading sets a baseline for the next map.

### Risk

- **Automatic key:** GGG's rules do not allow automatically sent keys, and using it may lead to the termination of your
  account. The app shows this warning before you turn it on.
- **Screen and log reading:** GGG has rules about these too. TrueDiv checks the inventory area repeatedly in the Hideout,
  without a key press from you each time. We do not claim that this is allowed.
- **The risk under GGG's rules lies with whoever uses it.**

## Privacy and network

Reading, history and calculations happen **on your PC**. The reader works without internet; quotes depend on it.

### What is stored

In the installed app, under `%APPDATA%\TrueDiv`. Running from source, the engine writes to `data/` inside the clone.

- **Captures:** the image of the grid read on your return is saved to disk and, by default, **kept with no time limit**.
  Under Settings › Data (Configurações › Dados) you can choose a limit or delete them. Capture protection, on by default,
  keeps the limit and session deletion from erasing them: turn it off if you want them erased.
- **Database:** stores map history and inventory counts used in stack review. For a pending stack, enter the number in
  each cell shown from before entering the map or on return. Once all counts for that item are confirmed, only the
  increase counts as loot. Deleting a session also removes its review evidence. The database is not encrypted.
- **Uninstalling does not delete** `%APPDATA%\TrueDiv`. Delete the folder yourself if you want.
- **Problem report:** a file you generate and review. The app does not send it to anyone. The capture log records the
  foreground executable's filename at the start and end of a focus wait, without the path or window title.
  When a grid read times out, the log records frame counts, grid visibility, whether a tooltip appeared, and the result of the close-key check for the final attempt. These diagnostics keep only counts, flags, and the close reason.

### What goes over the network

Connections made by TrueDiv's code:

| When | Where | What is sent |
|---|---|---|
| On start and every 15 min | TrueDiv price server | request for leagues, quotes and community prices of the chosen league |
| On start and periodically | TrueDiv server, `pathofexile.com` (public trade site data), `web.poecdn.com`, `repoe-fork.github.io` and `cdn.poe2db.tw` | request for catalogs and missing icons |
| Only if the server does not provide the currency price range | `web.poecdn.com` and `repoe-fork.github.io` | public request for exchange history and names |
| Only when you suggest a price | TrueDiv server | item, price, kind of suggestion, league and a random id of this installation |
| Only with label sharing **on**, and only for the item you label | TrueDiv server | a 64×64 pixel crop of the cell, item, quantity, catalog version, resolution, reading origin and the random id |

- **Official currency catalog:** missing icons and catalog download failures each retry after 5, 15 and 60 minutes, then daily.
  The same refresh fetches any missing Prospero's Coin icons from RePoE.
  Catalog and icon downloads follow redirects only over HTTPS to the original host.
  Downloaded PNGs for base items, gems, currency and uniques are limited to 1024 pixels per side.
- **Label sharing: optional and off by default.** It only turns on with your consent and you can turn it off at any time.
  The full screenshot, account name or character name is never sent. What was already sent stays on the server.
- **IP address:** every server sees the IP of whoever connects. For labels, the TrueDiv server uses in-memory network
  counters for rate limits and never saves the IP to disk. For price suggestions, it stores a code derived from the IP
  (HMAC), valid for 14 days, so each network counts as one vote.
- **No network:** set `TRUEDIV_PRICE_FEED_URL=off` before starting. The app only uses what is already cached.
- **Third-party library:** the unique reader uses Microsoft's ONNX Runtime. TrueDiv turns off ONNX Runtime
  telemetry before creating its first reader session when the runtime provides that option.
- **Update notice:** the existing price-server request for the league list (`/leagues.json`) can also report the latest TrueDiv version in `latest_app`. The app makes no extra request. Opening the release page is optional and uses your browser.
  If a malformed league index leaves the list empty, the server sends `Cache-Control: no-store` so the next request can get the corrected list.

## Requirements

- Windows 10 or 11 (64-bit x64). Allow 3 GB of free disk space for installation.
- On Windows N, install the Media Feature Pack from Optional features.
- Path of Exile 2 with an accessible `Client.txt` and the inventory visible, in its normal position. The grid is calibrated
  for 1920×1080 and scaled by window height. Stack counts are validated at client heights of 1080, 1440 and 2160 pixels.
  Readings at other heights can produce estimated stack counts.
- The interface is in Portuguese (Brazil), English and Japanese. The Japanese text has not been reviewed by a native
  speaker yet.

## Installation

Get the installer from the [latest release](https://github.com/NatanB4/truediv/releases/latest).

- It installs **per user**, without asking for administrator rights on a new install, and lets you choose the folder.
- The installer is **not code signed**: Windows may show "Windows protected your PC". Only download it from this
  repository's releases page.
- The app does not update itself. The same installer updates in place and keeps your data.

## First run

1. TrueDiv copies the catalog and the reader models to the data folder. On a slow disk, this can take several minutes.
2. It looks for `Client.txt`. If it cannot find it, the dashboard shows how to pick the file.
3. **Confirm your league.** Each league is its own economy; until you confirm, profit is not shown as firm. If the server removes your league from a non-empty list,
   new maps have no valid league until you choose one. Closed maps retain their original prices and league.
4. If you want to deduct entry costs, set up a strategy.
5. In the Hideout, open the inventory with **the mouse away from the items** and **the search box empty**. That reading is
   the **baseline**.
6. Run the map, return to the Hideout and open the inventory again. Loot is the return minus the baseline.

If you enter an unclassified area during a map, TrueDiv shows a pending return and leaves loot for that entry incomplete.
The next inventory reading in a recognized Hideout serves only as the baseline for the next entry.

New item icons can take effect in the Hideout after the return reading. When TrueDiv shows that new icons were downloaded,
open the inventory in the Hideout for a fresh reading before the next entry.

## What firm, `~` and `?` mean

| Mark on profit | Meaning |
|---|---|
| no mark | **Firm:** what was counted was read and has a firm price (for example, a fixed price or a quote with a range within ±15%). A map in progress may still change |
| `~` before the number | **Estimated:** part of the value is an estimate or was left out. E.g. item without a price, unnamed unique, price with a wide range, launch quote without a known range while the league has partial prices or is waiting for its first complete snapshot, unconfirmed league, a warning you dismissed |
| `?` after the number | **Incomplete:** some value is missing and cannot be estimated. E.g. unread item, inventory not read before the map or on return |

On the provisional Div/h, `~` is 5 to 10 minutes of map time, and `—` means too little time.

"Firm" means TrueDiv saw nothing to check. **It is not a guarantee:** the reader may take one item for a similar one
without noticing.

## Troubleshooting

- After you log out inside a map, TrueDiv detects the next login. If your next inventory reading is in the Hideout or a Town before you return to the same instance, TrueDiv holds that reading for character confirmation. Entering a different map first leaves the interrupted entry unread. A fresh reading can serve as that next map’s baseline while TrueDiv continues observing.
- After a game restart, returning to the same map instance in the same league within 30 minutes of the game closing continues the run with one map cost. The next return reading uses a fresh saved inventory baseline if you go directly back to the instance and the currency artwork remains the same. Passing through another area or applying a currency artwork update discards that baseline.

### Client.txt or league missing

- **Epic Games or a custom install.** In the Epic Games Launcher, open the game’s menu from **Library**, choose **Manage**, and open its install folder. For a custom install, open the folder you chose. In TrueDiv, click **Choose file** and select `logs\Client.txt` inside that folder. Open Path of Exile 2 once if it has yet to create the log. [Epic Games support](https://www.epicgames.com/help/c-32735058/c-36403860/a13310297?lang=en-US)
- **League.** Your league appears in the league dialog as soon as the price source lists it. Don’t pick another league to get started. If it appears while you are using TrueDiv, you can open the league dialog from the notice.

### Windows blocks the app or the engine fails to start

- **Windows N.** Open Windows Settings, search for **Optional features**, add **Media Feature Pack**, and restart Windows before reopening TrueDiv. [Microsoft instructions for Windows 10 and 11 N](https://support.microsoft.com/en-us/windows/experience/platform-variants/media-feature-pack-list-for-windows-n-editions)
- **SmartScreen, Smart App Control and antivirus.** The installer and app binaries are unsigned. Download them from the official release page. If SmartScreen gives a warning and offers **More info → Run anyway**, verify the download’s source before choosing to continue. Smart App Control on Windows 11 can block an unsigned app without offering a per-app exception. If antivirus quarantines a file, check its protection history and report a suspected false positive to the vendor. [TrueDiv releases](https://github.com/NatanB4/truediv/releases/latest), [Microsoft’s app and browser protection guide](https://support.microsoft.com/en-gb/windows/security/windows-security/app-browser-control-in-the-windows-security-app), [Smart App Control FAQ](https://support.microsoft.com/en-gb/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions)

### Recover the database or repair app data

When the database will not open, or is missing or zero bytes with backups available, use the recovery banner or **Settings → Backups**. TrueDiv keeps the previous file under a dated name when replacing it. For a database from a newer TrueDiv version, the banner links to the latest release.

To use the terminal instead:

Close TrueDiv. In the examples below, replace `C:\Apps\TrueDiv` with your installation folder and keep the quotes.
Run the line for the operation you need. The commands use `%APPDATA%\TrueDiv` by default. For a custom data folder, add
`--user-data-dir "D:\TrueDiv Data"` with its absolute path.

- `db-status` checks the database and lists restorable copies.
- `restore` restores the most recent compatible copy. You can pass a backup filename to choose a different copy.
- `new-db` saves the current database and prepares an empty one for the next launch.
- `repair` checks and repairs the bundled catalog, icons and models in the data folder.

**Command Prompt (cmd.exe)**

```bat
"C:\Apps\TrueDiv\resources\engine\truediv-engine.exe" db-status
"C:\Apps\TrueDiv\resources\engine\truediv-engine.exe" restore
"C:\Apps\TrueDiv\resources\engine\truediv-engine.exe" new-db
"C:\Apps\TrueDiv\resources\engine\truediv-engine.exe" repair
```

**PowerShell**

```powershell
& 'C:\Apps\TrueDiv\resources\engine\truediv-engine.exe' db-status
& 'C:\Apps\TrueDiv\resources\engine\truediv-engine.exe' restore
& 'C:\Apps\TrueDiv\resources\engine\truediv-engine.exe' new-db
& 'C:\Apps\TrueDiv\resources\engine\truediv-engine.exe' repair
```

## Known limits

- **The reader makes mistakes.** Hard cases: near-identical icons, essence color, gem level in Roman numerals, a cell that
  is dimmed or covered by a text box, and some uniques.
- **Internal reader target:** 99% accuracy on cells containing catalog items. TrueDiv still misreads items and makes no guaranteed accuracy claim.
- **Normal, magic and rare equipment has no quote** here. These do: currency and other exchange items, uniques, tablets and
  valuable gems.
- **Only the inventory counts.** Anything sold or stashed before the return reading does not show up. Going through town
  between readings, or moving items without it reading them, may leave the map incomplete.
- **The price is a quote**, not a sale value. The server collects hourly by default and may be late or down.
- **Game language:** death messages have only been confirmed in real game logs in Portuguese and English. In other
  languages the death count may fail.
- **Not verified:** HDR, color filters, exclusive fullscreen, multiple monitors and every resolution in a real game.
- **Installing, updating and uninstalling** have not been tested end to end on a clean machine yet.
- **The overlay does not show up in screen captures**, on purpose. To allow it, set `TRUEDIV_ALLOW_CAPTURE=1` before
  starting.

## Running from source

You need Windows, [Python](https://www.python.org/) 3.12 or newer and [Node.js](https://nodejs.org/) 22. The `.venv` goes
at the root of the clone.

```powershell
git clone https://github.com/NatanB4/truediv truediv
cd truediv
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
cd overlay
npm ci
npm start
```

To see the interface with simulated data, without the game, in `overlay/`:

```powershell
$env:TRUEDIV_DEMO = '1'; npm start
Remove-Item Env:TRUEDIV_DEMO    # back to normal mode
```

## Testing

At the root:

```powershell
.venv\Scripts\python -m pip install -r requirements-feed.txt -r requirements-dev.txt
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m pytest -m "not timing"
```

In `overlay/`:

```powershell
npm run format:check
npm run lint
npm test
npm run build
```

Tests that require optional fixtures report why they were skipped.

## Offline stash reader

From the repository root with the Python environment active, use a saved stash
screenshot or grid crop and the local catalog. Set `tab` to `normal` (12×12)
or `quad` (24×24). Stack counts remain pending without corroborating evidence.

```python
from pathlib import Path

from truediv.catalog import LocalCatalog
from truediv.stash_reader import StashReader
from truediv.vision import InventoryReader

coins = InventoryReader(LocalCatalog(Path("data/cache")))
result = StashReader(coins, tab="normal").read("stash.png")
print(result.to_dict())
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md). Security issue: follow
[SECURITY.md](SECURITY.md), never a public issue. **Do not post `Client.txt`, databases or uncropped screenshots.**

## Donations

TrueDiv is free. Donating is optional and **gives nothing in return**: no feature, priority, support or advantage.

## Credits

- **[poe.ninja](https://poe.ninja)**: source of the quotes, collected by the project server.
- **[poe2scout](https://poe2scout.com)**: researched as a price source. This version does not query its data.
- **[RePoE](https://repoe-fork.github.io/poe2)**, **[PoE2DB](https://poe2db.tw)** and public data from `pathofexile.com`:
  catalog names and icons.
- Interface fonts, icons and libraries: `overlay/THIRD_PARTY.md`.

Path of Exile, its names, icons and art belong to Grinding Gear Games. TrueDiv is a fan project.

## Built with AI

TrueDiv was *vibe coded*. AI agents wrote the code and the owner made the product decisions.
An AI tech lead coordinated implementation and review. The process included acceptance tests
on the code to be merged, blind tests of the reader, and an audit of the public export.
[How TrueDiv was built](docs/how-it-was-built.md)

## License

GPL-3.0-or-later. See [LICENSE](LICENSE) and the additional permission in `LICENSE-EXCEPTION`. Third-party components and their terms are listed in [THIRD_PARTY.md](overlay/THIRD_PARTY.md).
