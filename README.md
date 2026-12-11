# Furniture Collector data

Data updates for the Furniture Collector RuneScape plugin. The plugin ships with its furniture, plans, materials and trophies built from the RuneScape Wiki. When it starts, if the player has allowed HTTP access, it reads `updates/<its version>.jsonl` from this repository. When the wiki's data has changed since that version shipped, the file holds the whole fresh data, so players get new pieces, fixed ids and shop prices between plugin releases.

The files are plain data (JSON lines). The plugin only reads them; nothing here is run in the game.

## What's here

| Path | What it is |
|---|---|
| `bases/<version>.json` | The data each released version shipped with, as JSON. |
| `updates/<version>.jsonl` | What the plugin fetches. A header line, then, when a fresh build differs from that version's base, the whole data, one record a line. When it doesn't, only the header (`"same": true`). |
| `snapshot/game_cache.json.gz` | What the build reads from the RuneScape client's cache, saved from a PC that has one, since GitHub doesn't: every item's and scenery's name, the house's unlock tables, and each house scenery's config and model size. |
| `tools/` | The plugin's generator (`build_data.py` and its helpers) and `build_updates.py`, copied from the plugin's `tools/`. |
| `.github/workflows/update-data.yml` | Rebuilds from the wiki every Tuesday, on demand from the Actions tab, and whenever `snapshot/`, `bases/` or `tools/` change on `main`. Commits `updates/` if anything changed. |

Run the commands below from this folder. They write their Lua output to `build/`, which git ignores.

## Updating the game cache snapshot

The snapshot only changes when the game does: new furniture, models or unlocks. Pieces the wiki adds after the snapshot was taken still reach players, but with only the wiki's ids, no model size for the preview, and no Marketplace or override flags. After a game update that adds furniture, refresh it from a PC with the RuneScape client:

1. Open the game once, so its cache has the update.
2. `python tools/build_data.py --write-snapshot snapshot/game_cache.json.gz --out build/furniture_data.lua`
   (add `--game-cache DIR` if the cache isn't in `C:\ProgramData\Jagex`).
3. Commit `snapshot/game_cache.json.gz` and push. The push runs the workflow, which publishes updates built with the new snapshot.

The snapshot is written the same way each time, so an unchanged cache makes no change to commit.

## Releasing a new plugin version

1. In the plugin, build its data with the generator, writing the JSON in the same run:
   `python tools/build_data.py --json-out <this folder>/bases/<version>.json`
   Ship the `src/furniture_data.lua` from that run, with `updates.VERSION` in `src/updates.lua` set to the version (the plugin's tests check it against `plugin.json`).
2. If the generator changed, copy the plugin's `tools/*.py` and `tools/plan_varbits.txt` into `tools/` here.
3. Commit `bases/<version>.json` (and `tools/`) and push. The workflow creates `updates/<version>.jsonl`.

A version's base can be deleted once nobody runs that version.

If the update format changes (`FORMAT` in `build_updates.py` and in the plugin's `src/updates.lua`), older plugin versions ignore the new files and keep their built-in data. The same goes for the snapshot's format (`SNAPSHOT_FORMAT` in `tools/game_cache.py`): a snapshot in another format stops the build rather than giving it wrong answers.

## Safety

- A build with under 80% of a base's furniture or plans counts as a failed download, so no update is published.
- If the wiki can't be reached, the build fails and nothing is published.
- The plugin only uses an update whose `base` is its own version and whose `format` it knows. It reads the whole file and checks every record before using any of it: a cut-off file, an unreadable line, or a record pointing past its table means it keeps the data it shipped with.

## Credits

The data comes from the [RuneScape Wiki](https://runescape.wiki/) under [CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/). Model sizes, corrected ids and unlock flags come from the RuneScape client's cache.
