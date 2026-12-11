"""Builds Furniture Collector's data updates: a fresh build of the data for each released
plugin version whose shipped data it differs from.

    python tools/build_data.py --snapshot snapshot/game_cache.json.gz --out fresh.lua --json-out current.json
    python tools/build_updates.py current.json bases updates

bases/<version>.json is the data that version shipped with (build_data.py's --json-out at
release time). For each one this writes updates/<version>.jsonl, which src/updates.lua in
that version fetches. The file is JSON lines:

    {"format": 1, "base": "0.1.0", "generated": "2026-12-15", "same": false, "furniture": 745, ...}
    {"t": "categories", "v": [...]}       then nails, then one line per record of each table:
    {"t": "furniture", "v": {...}}        furniture, plans, materials, currencies, overrides, placeables

The records refer to each other by index (a piece's plan, a plan's pieces), so an update is the
whole data, not what changed, and the plugin swaps it in whole. When the build is the same as a
version's base, its file is only the header ("same": true), and the plugin keeps what it has.
A file is only rewritten when what it carries changes, so an unchanged week makes no commit.
"""

import datetime
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_data import dumps  # the same JSON text as the bases

FORMAT = 1
TABLES = ["furniture", "plans", "materials", "currencies", "overrides", "placeables"]
LISTS = ["categories", "nails"]
# A build with fewer pieces or plans than this share of a base's is taken for a failed download
# (the wiki down, a bucket query cut short), not the wiki dropping them: nothing is written.
MIN_SHARE = 0.8


def update_lines(current):
    lines = [dumps({"t": name, "v": current.get(name, [])}) for name in LISTS]
    for name in TABLES:
        lines += [dumps({"t": name, "v": record}) for record in current.get(name, [])]
    return lines


def main():
    if len(sys.argv) != 4:
        print(__doc__)
        sys.exit(2)
    current_path, bases_dir, out_dir = sys.argv[1:]
    with open(current_path, encoding="utf-8") as f:
        current = json.load(f)
    os.makedirs(out_dir, exist_ok=True)
    bases = sorted(glob.glob(os.path.join(bases_dir, "*.json")))
    if not bases:
        print("No bases in %s" % bases_dir)
        sys.exit(1)
    counts = {name: len(current.get(name, [])) for name in TABLES}
    for path in bases:
        version = os.path.splitext(os.path.basename(path))[0]
        with open(path, encoding="utf-8") as f:
            base = json.load(f)
        for name in ("furniture", "plans"):
            if counts[name] < MIN_SHARE * len(base.get(name, [])):
                print("%s: the build has %d %s against the base's %d; not writing an update"
                      % (version, counts[name], name, len(base[name])))
                sys.exit(1)
        same = current == base
        lines = [] if same else update_lines(current)
        out = os.path.join(out_dir, version + ".jsonl")
        if os.path.exists(out):
            with open(out, encoding="utf-8") as f:
                old = f.read().split("\n")
            try:
                old_same = json.loads(old[0]).get("same")
            except ValueError:
                old_same = None
            if old_same == same and [l for l in old[1:] if l] == lines:
                print("%s: unchanged (%s)" % (version, "same as the base" if same else "differs from the base"))
                continue
        header = {"format": FORMAT, "base": version, "generated": datetime.date.today().isoformat(), "same": same}
        header.update(counts)
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join([dumps(header)] + lines) + "\n")
        print("%s: %s, %d KB" % (version, "same as the base" if same else "the whole data, it differs from the base",
                                 os.path.getsize(out) // 1024))


if __name__ == "__main__":
    main()
