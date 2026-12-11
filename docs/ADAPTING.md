# Adding another zone

The full procedure, with every step classified (script / AI / human) and the checks that gate it, is in
[PIPELINE.md](PIPELINE.md). The short version:

```bash
tools/fetch_maps.sh                                          # clone Good's maps into data/
python3 -I tools/analyze_levels.py "data/goodurden-maps/Good's Maps" <zone>   # floors, ramps, labels
cp tools/zones/arxmentis.py tools/zones/<zone>.py            # then edit: LEVELS, names, ROOM_LABELS, ...
python3 -I tools/plot_floor.py <zone> <map dir> <level> out.png               # look at a floor (and to divide it)
MAP_DIR=<map dir> ./build.sh <zone>
python3 -I tools/validate.py <zone> <map dir> --site site/<zone> --browser [--baseline old/routes.json] [--spotcheck]
```

Zone-file sections (all in `tools/zones/<zone>.py`): floors (`LEVELS`, `FLOOR_NAMES`, `ROUTE_NAMES`, `FLOOR_ORDER`,
`MINOR_LEVELS`, `SKY_LEVELS`, `FOLD_LEVELS`), links (`STAIR_TOL`, `MERGE_GAP`, `flat_level`), rooms (`ROOM_LABELS`,
`label_kind`, `room_level`, `EXTRA_ROOMS`, `EXTRA_POINTS`, `PORTALS`), divided floors (`CORRIDORS`, `FLOOR_GRAPHS`,
`CORRIDOR_GROUPS`, `ROOM_BOX`, `UNIT_ORDER`; recipe in DESIGN.md), page text, and `WAIVERS` for reviewed validator warnings.

Good's specifics (rooms are `P` labels, outlines have gaps so `STRAIGHT_ROUTES = True`, floating label heights,
imprecise ramp ends) are in [MAP_FORMAT.md](MAP_FORMAT.md) and [LESSONS.md](LESSONS.md). Safe spots and zone-line
coordinates that the map lacks must come from `/loc` numbers in game; never guess them.
