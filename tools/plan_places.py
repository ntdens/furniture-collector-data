"""Where a plan is got, for plans bought from a shop with a fixed place: plans[p].place.

place = { x, z, plane, at (where, as the shop's infobox says), who (the shop's owner) }: the owner
NPC's map pin on its wiki page ({{NPC map|...}} in |map = or |map1 = ...), in game tile coordinates
(the wiki's y is the game's z). The plugin shows it on a PrettyMap, when that's installed.
Shops with no owner pin (interfaces such as the Cosmetic Item Shop's owner on a beach event, or
reward screens) still get one when the owner has a pin.
Boss drops get the entrance of their dungeon (the {{Map}} on the dungeon's page), and the Unferth's
house drops get Unferth's pin; clues, safecracking and events get none.
"""
import re

# Shops whose plans come from an interface, not a place you go.
NOT_A_PLACE = {"Leagues Reward Shop", "Cosmetic Item Shop"}


def _links(text):
    return re.findall(r"\[\[([^\]|#]+)", text or "")


def _pins(text):
    """Every {{NPC map}} pin on a page: [(x, z, plane, mapID)], in the order they appear."""
    pins = []
    for m in re.finditer(r"\|\s*map\d*\s*=([^\n]*)", text or ""):
        line = m.group(1)
        xy = re.search(r"x\s*[:=]\s*(\d+)\s*[,|]\s*y\s*[:=]\s*(\d+)", line)
        if not xy:
            xy = re.search(r"(?<![\w=:])(\d{3,5})\s*,\s*(\d{3,5})(?!\d)", line)
        if not xy:
            continue
        plane = re.search(r"plane\s*[:=]\s*(\d)", line)
        mapid = re.search(r"mapID\s*[:=]\s*(-?\d+)", line, re.I)
        pins.append((int(xy.group(1)), int(xy.group(2)), int(plane.group(1)) if plane else 0,
                     int(mapid.group(1)) if mapid else -1))
    return pins


# Drop sources with a fixed place: (text in the source, wiki page, "at" text, take a {{Map}} or an NPC pin).
# The first match wins, so a source naming both dungeons gets the God Wars Dungeon.
DROP_PLACES = [
    ("God Wars Dungeon", "God Wars Dungeon", "God Wars Dungeon entrance, Trollheim", "map"),
    ("Heart of Gielinor", "Heart of Gielinor", "Heart of Gielinor entrance, Kharidian Desert", "map"),
    ("Unferth's house", "Unferth", "Unferth's house, Burthorpe", "npc"),
]


def _map_pin(text):
    """The first {{Map|...|x=|y=}} on a page (a place's own map, not an NPC's): (x, z, plane)."""
    for m in re.finditer(r"\{\{Map\|([^}]*)\}\}", text or ""):
        x = re.search(r"\bx\s*=\s*(\d+)", m.group(1))
        y = re.search(r"\by\s*=\s*(\d+)", m.group(1))
        if x and y:
            plane = re.search(r"\bplane\s*=\s*(\d)", m.group(1))
            return int(x.group(1)), int(y.group(1)), int(plane.group(1)) if plane else 0
    return None


def _drop_places(b, plans, cache_dir):
    """Sets plans[p]["place"] for drops from a fixed place. Returns how many."""
    found, count = {}, 0
    for p in plans:
        if p.get("method") != "Drop" or not p.get("source"):
            continue
        hit = next((d for d in DROP_PLACES if d[0] in p["source"]), None)
        if not hit:
            continue
        if hit[1] not in found:
            try:
                text = b.wikitext(hit[1], cache_dir)
            except Exception:
                text = ""
            if hit[3] == "map":
                pin = _map_pin(text)
            else:
                pins = _pins(text)
                pin = next((q for q in pins if q[3] == -1), None)
                pin = pin and (pin[0], pin[1], 0)
            found[hit[1]] = pin and {"x": pin[0], "z": pin[1], "plane": pin[2], "at": hit[2]}
        if found[hit[1]]:
            p["place"] = dict(found[hit[1]])
            count += 1
    print("  drop places: %d plans (no pin: %s)" % (count, ", ".join(k for k, v in found.items() if not v) or "none"))
    return count


def add(b, plans, cache_dir):
    """b: the build_data module. Sets plans[p]["place"] where the plan's shop has a pin."""
    sources = sorted({p["source"] for p in plans if p.get("method") == "Purchase" and p.get("source")}
                     - NOT_A_PLACE)
    shops = {r["page_name"]: r for r in b.bucket_by_pages("infobox_shop", ["location", "owner"], sources, cache_dir)}
    places, missing = {}, []
    for src in sources:
        shop = shops.get(src)
        if not shop:
            missing.append(src)
            continue
        owners = _links(shop.get("owner"))
        pin = None
        for owner in owners[:2]:
            try:
                pins = _pins(b.wikitext(owner, cache_dir))
            except Exception:
                pins = []
            # The main map first (mapID -1), else the first pin.
            pin = next((p for p in pins if p[3] == -1), pins[0] if pins else None)
            if pin:
                break
        if not pin:
            missing.append(src)
            continue
        places[src] = {"x": pin[0], "z": pin[1], "plane": pin[2],
                       "at": b.plain(shop.get("location") or "") or None, "who": owners[0] if owners else None}
    count = 0
    for p in plans:
        place = places.get(p.get("source")) if p.get("method") == "Purchase" else None
        if place:
            p["place"] = {k: v for k, v in place.items() if v is not None}
            count += 1
    _drop_places(b, plans, cache_dir)
    print("  plan places: %d plans at %d shops (no pin: %s)" % (count, len(places), ", ".join(missing) or "none"))
