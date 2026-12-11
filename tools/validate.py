"""Repeatable checks for a zone guide.  Everything here is deterministic: run it after every change.

    python3 -I tools/validate.py <zone> <map_dir> [--site site/<zone>] [--browser]
                                 [--baseline <old routes.json>] [--spotcheck] [--json report.json]

Layers (see docs/PIPELINE.md):
  C  config lint        the zone file is complete and self-consistent
  D  data checks        the map really supports what the config claims
  G  graph checks       every place is reachable, routes are symmetric and sane
  O  output checks      the built pages and routes.json agree with each other   (needs --site)
  B  browser smoke      the page loads, picking two places highlights a route    (needs --browser)
  R  regression diff    what changed in routes.json against an earlier build     (needs --baseline)
  S  spot-check card    in-game checks only a person can do                       (--spotcheck)

Exit status 1 if any ERROR.  WARN means "look at it"; INFO is context.
"""
import os, sys, re, json, math, hashlib, collections, glob

args = sys.argv[1:]
if len(args) < 2:
    sys.exit(__doc__)
zone, map_dir = args[0], args[1]
opt = {}
i = 2
while i < len(args):
    a = args[i]
    if a in ('--site', '--baseline', '--json'): opt[a] = args[i + 1]; i += 2
    else: opt[a] = True; i += 1
os.environ.update(EQ_ZONE=zone, EQ_MAP_DIR=map_dir)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import io, contextlib
with contextlib.redirect_stdout(io.StringIO()):          # the route module prints build diagnostics
    from config import Z
    import model as M
    import route as R
import numpy as np
from scipy.spatial import cKDTree

RES = []        # (severity, code, message)
def say(sev, code, msg): RES.append((sev, code, msg))
def err(c, m): say('ERROR', c, m)
def warn(c, m): say('WARN', c, m)
def info(c, m): say('INFO', c, m)
get = lambda n, d=None: getattr(Z, n, d)

LV = [l for l, _ in Z.LEVELS]
rooms = [r for r in R.ROOMS if r['kind'] == 'room']
pieces = [r for r in R.ROOMS if r['kind'] == 'corridor']
features = [r for r in R.ROOMS if r['kind'] == 'feature']
places = rooms + features
FG = get('FLOOR_GRAPHS', {}) or {}
SPLIT = set(FG)
FOLD = get('FOLD_LEVELS', {}) or {}
SKY = set(get('SKY_LEVELS', ()))

# ------------------------------------------------------------------ C: config lint
def lint():
    for f in [Z.FILE_PREFIX + '.txt']:
        if not os.path.exists(os.path.join(map_dir, f)): err('C1', f'map file {f} not found in {map_dir}')
    if len(set(LV)) != len(LV): err('C2', 'duplicate LEVELS')
    if set(Z.FLOOR_ORDER) != set(LV): err('C2', f'FLOOR_ORDER and LEVELS differ: {sorted(set(Z.FLOOR_ORDER) ^ set(LV))}')
    for nm in ('FLOOR_NAMES', 'ROUTE_NAMES'):
        miss = [l for l in LV if l not in getattr(Z, nm) and l not in SKY]
        if miss: err('C2', f'{nm} lacks levels {miss}')
    for nm in ('MINOR_LEVELS', 'SKY_LEVELS'):
        bad = [l for l in get(nm, ()) if l not in LV]
        if bad: err('C2', f'{nm} names unknown levels {bad}')
    for a, b in FOLD.items():
        if a not in LV or b not in LV: err('C2', f'FOLD_LEVELS {a}->{b} names an unknown level')
    if list(Z.FLOOR_ORDER) != sorted(Z.FLOOR_ORDER, reverse=True): warn('C2', 'FLOOR_ORDER is not top-to-bottom by height')
    # rooms: every configured label exists in the map; duplicates are visible
    labels = collections.Counter(M.clean if False else Z.clean_label(p['t']) for p in M.labs)
    for k in Z.ROOM_LABELS:
        n = labels.get(k, 0)
        if n == 0: err('C3', f'ROOM_LABELS key "{k}" matches no label in the map (typo or different spelling?)')
        elif n > 1: info('C3', f'room label "{k}" appears {n} times (floor suffix is added)')
    byname = {r['name']: r for r in R.ROOMS if r['kind'] != 'feature'}
    for p in get('PORTALS', []):
        for k in ('from_room', 'to_room'):
            if p[k] not in {r['name'] for r in rooms}: err('C4', f'portal {p["id"]}: {k} "{p[k]}" is not a room')
    names = [r['name'] for r in places]
    for n, c in collections.Counter(names).items():
        if c > 1: err('C4', f'two places are both called "{n}"')
    # a room's level must exist and its point should sit near that level's walls
    for r in rooms:
        if r['lv'] not in LV: err('C5', f'room "{r["name"]}" is on unknown level {r["lv"]}'); continue
        pts = WALLS.get(r['lv'])
        if pts is None: warn('C5', f'room "{r["name"]}": level {r["lv"]} has no walls'); continue
        d = pts.query((r['x'], r['y']))[0]
        if d > 60: warn('C5', f'room "{r["name"]}" is {d:.0f} units from any wall on {R.zl(r["lv"])} (label floating? see room_level())')
    # divided floors
    for lv, g in FG.items():
        if lv not in LV: err('C6', f'FLOOR_GRAPHS level {lv} not in LEVELS'); continue
        on = {r['name'] for r in R.ROOMS if r['lv'] == lv and r['kind'] != 'feature'}
        used = set()
        for a, b, via in g['edges']:
            for n in (a, b):
                if n not in on: err('C6', f'{R.zl(lv)}: edge names "{n}", which is not a room or corridor piece on that level')
            used |= {a, b}
            for v in via:
                if WALLS.get(lv) is not None and WALLS[lv].query(v)[0] > 80: warn('C6', f'{R.zl(lv)}: via point {v} is far (>80) from any wall')
        for p in pieces:
            if p['lv'] == lv and p['name'] not in used: err('C6', f'{R.zl(lv)}: corridor piece "{p["name"]}" is in no edge')
        # connectivity of the floor graph
        import networkx as nx
        H = nx.Graph(); H.add_edges_from((a, b) for a, b, _ in g['edges'])
        comps = list(nx.connected_components(H))
        if len(comps) > 1: err('C6', f'{R.zl(lv)}: floor graph is split into {len(comps)} parts: ' + ' | '.join(', '.join(sorted(c)[:3]) + ('…' if len(c) > 3 else '') for c in comps))
        # every piece grouped; two-link corridors folded
        groups = get('CORRIDOR_GROUPS', {})
        grp = {p['name']: groups.get(p['name']) for p in pieces if p['lv'] == lv}
        for n, v in grp.items():
            if v is None: warn('C7', f'{R.zl(lv)}: piece "{n}" has no CORRIDOR_GROUPS entry (becomes its own corridor box)')
        feat = collections.defaultdict(set)      # corridor group -> distinct neighbours (other groups / rooms / ramps)
        owner = lambda n: grp.get(n, n) if n in grp else n
        for a, b, _ in g['edges']:
            oa, ob = owner(a), owner(b)
            if oa != ob: feat[oa].add(ob); feat[ob].add(oa)
        roomnames = {r['name'] for r in rooms if r['lv'] == lv}
        for at in g.get('attach', []): feat[owner(at[1])].add('ramp:' + str(at[0]))
        for (a_, b_) in R.within:      # ramp ends attached to pieces automatically
            if a_[0] == 's' and b_[0] == 'r' and R.ROOMS[b_[1]]['lv'] == lv:
                feat[owner(R.ROOMS[b_[1]]['name'])].add('ramp:' + a_[1])
        for gname, nb in feat.items():
            if gname not in roomnames and len(nb) <= 2:
                warn('C7', f'{R.zl(lv)}: corridor "{gname}" has only {len(nb)} link(s) (rooms, corridors, ramps): a pass-through with nothing to decide, fold it into its neighbours')
        box = get('ROOM_BOX', {})
        rl = [r for r in rooms if r['lv'] == lv]
        for r in rl:
            bb = box.get(r['name'])
            if not bb: warn('C8', f'{R.zl(lv)}: room "{r["name"]}" has no ROOM_BOX (thumbnail falls back to a 120-unit square)'); continue
            if not (bb[0] <= r['x'] <= bb[1] and bb[2] <= r['y'] <= bb[3]): err('C8', f'ROOM_BOX of "{r["name"]}" does not contain its own label point')
            n_in = sum(1 for l in R.geo[lv] if bb[0] <= l[0] <= bb[1] and bb[2] <= l[1] <= bb[3])
            if n_in < 4: warn('C8', f'ROOM_BOX of "{r["name"]}" holds only {n_in} wall segments: wrong rectangle?')
        for a in rl:
            for b in rl:
                if a['id'] < b['id'] and a['name'] in box and b['name'] in box:
                    A, B = box[a['name']], box[b['name']]
                    ov = max(0, min(A[1], B[1]) - max(A[0], B[0])) * max(0, min(A[3], B[3]) - max(A[2], B[2]))
                    if ov > 0.25 * min((A[1]-A[0])*(A[3]-A[2]), (B[1]-B[0])*(B[3]-B[2])): warn('C8', f'ROOM_BOX of "{a["name"]}" and "{b["name"]}" overlap heavily')
        uo = get('UNIT_ORDER', {}).get(lv)
        if uo:
            unknown = [n for n in uo if n not in roomnames and n not in set(grp.values())]
            if unknown: warn('C9', f'UNIT_ORDER[{lv}] lists unknown boxes {unknown}')

# ------------------------------------------------------------------ D: data checks
WALLS = {}
for lv, ls in R.geo.items():
    pts = [(l[0], l[1]) for l in ls] + [(l[3], l[4]) for l in ls] + [((l[0]+l[3])/2, (l[1]+l[4])/2) for l in ls]
    if pts: WALLS[lv] = cKDTree(np.array(pts))

def data():
    nflat = len(M.flat)
    un = [l for l in M.flat if R.flat_level((l[2] + l[5]) / 2) is None]
    pct = 100 * len(un) / max(1, nflat)
    (warn if pct > 2 else info)('D1', f'{len(un)} of {nflat} flat segments ({pct:.1f}%) belong to no declared level')
    hist = collections.Counter(round((l[2] + l[5]) / 2) for l in un)
    for z, n in sorted(hist.items(), key=lambda kv: -kv[1])[:5]:
        if n >= 12: warn('D1', f'{n} unassigned flat segments at z={z}: an undeclared floor? (add to LEVELS or flat_level())')
    for lv in LV:
        n = len(R.geo.get(lv, []))
        if n < 8: warn('D2', f'level {R.zl(lv)} has only {n} wall segments')
    info('D3', f'{len(M.groups)} stairs/ramps, {len(M.terrain)} terrain slope clusters')
    def gap(a, b): return max(max(b[0]-a[2], a[0]-b[2]), max(b[1]-a[3], a[1]-b[3]), 0)
    for c in M.terrain:
        if c['zhi'] - c['zlo'] > 10 and (c['lo'] is None or c['hi'] is None):
            near = min(R.STAIRS, key=lambda g: gap(c['bbox'], g['bbox']))
            if gap(c['bbox'], near['bbox']) < 15:
                warn('D3', f'sloped cluster z {c["zlo"]:.0f}..{c["zhi"]:.0f} at x {c["bbox"][0]:.0f}..{c["bbox"][2]:.0f}, y {c["bbox"][1]:.0f}..{c["bbox"][3]:.0f} continues {near["id"]}: '
                           f'a chained flight, so the real landing may be at its far end, not at {near["id"]}\'s own head (check the plot; use FLOOR_GRAPHS attach)')
                continue
            warn('D3', f'sloped cluster z {c["zlo"]:.0f}..{c["zhi"]:.0f} at x {c["bbox"][0]:.0f}..{c["bbox"][2]:.0f}, y {c["bbox"][1]:.0f}..{c["bbox"][3]:.0f} reaches no declared level on '
                       f'{"its low" if c["lo"] is None else "its high"} end: a ramp whose landing is not in LEVELS?')
    for g in R.STAIRS:
        for kind, pts, lv in (('foot', g['feet'], g['lo']), ('head', g['heads'], g['hi'])):
            for p in pts:
                if lv in WALLS:
                    d = WALLS[lv].query(p)[0]
                    if d > 45: warn('D4', f'{g["id"]} {kind} at ({p[0]:.0f},{p[1]:.0f}) is {d:.0f} units from any wall on {R.zl(lv)}: dangling ramp end?')
    linked = collections.Counter()
    for g in R.STAIRS: linked[FOLD.get(g['lo'], g['lo'])] += 1; linked[FOLD.get(g['hi'], g['hi'])] += 1
    for p in get('PORTALS', []):
        for k in ('from_room', 'to_room'):
            r = [x for x in rooms if x['name'] == p[k]]
            if r: linked[r[0]['lv']] += 1
    for lv in LV:
        if lv not in linked and lv not in SKY and lv not in FOLD: err('D5', f'level {R.zl(lv)} has no ramp or portal: unreachable (declare it SKY_LEVELS if that is real)')
    for lv in SKY:
        if lv in linked: warn('D5', f'SKY level {R.zl(lv)} is linked to something; it should not be in SKY_LEVELS')

# ------------------------------------------------------------------ G: graph checks
def graph():
    ids = [r['id'] for r in places]
    unreach = [(a, b) for a in ids for b in ids if a != b and R.route(a, b) is None]
    if unreach:
        err('G1', f'{len(unreach)} ordered pairs of places have no route')
        import networkx as nx
        for c in nx.connected_components(R.G):
            nm = sorted(R.ROOMS[n[1]]['name'] for n in c if n[0] == 'r' and R.ROOMS[n[1]]['kind'] != 'corridor')
            if nm: info('G1', f'component of {len(nm)}: ' + ', '.join(nm[:8]) + ('…' if len(nm) > 8 else ''))
    else: info('G1', f'all {len(ids)*(len(ids)-1)} ordered pairs of {len(ids)} places are routable')
    bad = sym = huge = detour = 0; dpairs = []
    for a in ids:
        for b in ids:
            if a >= b: continue
            r1, r2 = R.route(a, b), R.route(b, a)
            if not r1 or not r2: continue
            if abs(r1['dist'] - r2['dist']) > 1: sym += 1
            s1 = [(s['id']) for s in r1['steps'] if s['k'] in ('stair', 'portal')]
            s2 = [(s['id']) for s in r2['steps'] if s['k'] in ('stair', 'portal')]
            if s1 != s2[::-1]: sym += 1
            for s in r1['steps']:
                if s['k'] == 'walk':
                    if not s.get('to'): bad += 1
                    if sum(l for _, l in s['legs']) > 700: huge += 1
            A, B = R.ROOMS[a], R.ROOMS[b]
            if A['lv'] == B['lv'] and not r1['stairs']:
                st = math.dist((A['x'], A['y']), (B['x'], B['y']))
                if st > 30 and r1['dist'] > 2.5 * st + 60: detour += 1; dpairs.append(f'{A["name"]} -> {B["name"]} ({r1["dist"]} vs {st:.0f} straight)')
    if sym: err('G2', f'{sym} place pairs have asymmetric routes (distance or ramps differ when reversed)')
    if bad: err('G3', f'{bad} walk steps with no destination name')
    if huge: warn('G3', f'{huge} walk steps longer than 700 units: a missing intermediate place?')
    if detour: warn('G4', f'{detour} same-floor pairs whose route is >2.5x the straight line (a bad via point or attach, or a real detour): ' + '; '.join(dpairs[:3]))

# ------------------------------------------------------------------ O: output checks
def output(site):
    need = ['index.html', 'routes.json', 'cheatsheet.html']
    for f in need:
        if not os.path.exists(os.path.join(site, f)): err('O1', f'{site}/{f} is missing: build first'); return None
    html = open(os.path.join(site, 'index.html'), encoding='utf-8').read()
    raw = open(os.path.join(site, 'routes.json'), encoding='utf-8').read()
    routes = json.loads(raw)
    cheat = open(os.path.join(site, 'cheatsheet.html'), encoding='utf-8').read()
    ver = re.search(r'routes\.json\?v=([0-9a-f]+)', html)
    if not ver: warn('O2', 'index.html fetches routes.json without a version: a cached copy can mismatch the page')
    elif ver.group(1) != hashlib.md5(raw.encode()).hexdigest()[:10]: err('O2', 'index.html names a different routes.json version than the one on disk')
    units = set(re.findall(r'class="bx[^"]*"[^>]*data-u="([^"]+)"', html)) or set(re.findall(r'data-u="([^"]+)"', html))
    edge_ids = set(re.findall(r'id="e-([^"]+)"', html))
    bad_units = bad_edges = 0
    for k, d in routes.items():
        for u in d.get('f', []):
            if u not in units: bad_units += 1
        for s in d.get('s', []):
            if s['id'] not in edge_ids and not s['id'].startswith('l-'): bad_edges += 1      # internal ramps of a folded landing have no line
    if bad_units: err('O3', f'{bad_units} route entries name diagram boxes that do not exist (stale routes.json or key mismatch)')
    n = len(routes)
    info('O3', f'{n} routes, {len(units)} diagram boxes, {len(edge_ids)} link lines')
    shown = re.sub(r'<(script|style)\b.*?</\1>', '', html, flags=re.S)      # only text a reader can see
    for w in ('undefined', 'NaN', '>None<', 'None.', ' None '):
        if w in shown: err('O4', f'index.html shows the text "{w.strip()}"')
        if w in raw: err('O4', f'routes.json contains the text "{w.strip()}"')
    for r in places:
        if r['name'] not in html and r['name'].replace("'", '&#x27;') not in html: err('O5', f'place "{r["name"]}" is not in index.html')
        if r['name'] not in cheat and r['name'].replace("'", '&#x27;') not in cheat: warn('O5', f'place "{r["name"]}" is not in cheatsheet.html')
    ids = [r['id'] for r in places]
    expect = {f'R{a}|R{b}' for a in ids for b in ids if a != b}
    missing = expect - set(routes)
    if missing: err('O6', f'{len(missing)} place-to-place routes missing from routes.json, e.g. {sorted(missing)[:3]}')
    return routes

# ------------------------------------------------------------------ B: browser smoke
def browser(site):
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        warn('B0', 'playwright not installed: browser smoke test skipped'); return
    import http.server, threading, functools
    H = functools.partial(http.server.SimpleHTTPRequestHandler, directory=site); H.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    with sync_playwright() as p:
        b = p.chromium.launch()
        for page_name in ('index.html', 'cheatsheet.html'):
            for w in (1300, 420):
                pg = b.new_page(viewport={'width': w, 'height': 900}); errs = []
                pg.on('pageerror', lambda e: errs.append(str(e))); pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
                pg.goto(f'http://127.0.0.1:{port}/{page_name}'); pg.wait_for_timeout(700)
                if errs: err('B1', f'{page_name} @{w}px: console errors: {errs[:2]}')
                if page_name == 'index.html':
                    inputs = pg.locator('.cbi')
                    if inputs.count() >= 2:
                        first, last = places[0]['name'], places[-1]['name']
                        for idx, nm in ((0, first), (1, last)):
                            inputs.nth(idx).click(); inputs.nth(idx).fill(nm[:12]); pg.keyboard.press('Enter')
                        pg.wait_for_timeout(300)
                        n_on = pg.evaluate("document.querySelectorAll('svg.diag .bx.on, svg.diag .bx.src, svg.diag .bx.dst').length")
                        if n_on < 2: err('B2', f'index.html @{w}px: picking "{first}" then "{last}" highlights {n_on} boxes')
                        wide = pg.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
                        if wide: warn('B3', f'index.html @{w}px scrolls sideways')
                    else: err('B2', 'index.html has no From/To pickers')
                pg.close()
        b.close()

# ------------------------------------------------------------------ R: regression diff
def regress(old_path, routes):
    old = json.load(open(old_path))
    if routes is None: return
    add, rem = set(routes) - set(old), set(old) - set(routes)
    chg = [k for k in set(old) & set(routes) if old[k].get('s') != routes[k].get('s') or old[k].get('h') != routes[k].get('h')]
    stair_chg = [k for k in chg if [s['id'] for s in old[k].get('s', []) if not s['id'].startswith('l-')] != [s['id'] for s in routes[k].get('s', []) if not s['id'].startswith('l-')]]
    info('R1', f'vs baseline: {len(add)} routes added, {len(rem)} removed, {len(chg)} with different text/steps, {len(stair_chg)} using different ramps')
    if stair_chg: warn('R1', f'{len(stair_chg)} routes now use different ramps (a changed path, not just wording): explain each in the commit message, e.g. {sorted(stair_chg)[:3]}')

# ------------------------------------------------------------------ S: spot-check card
def spotcheck():
    print('\n## In-game spot-check card (deterministic targets, human verdicts)\n')
    print('Stand at each point with `/way <Y>, <X>, <Z>`, then check `/loc` against the map and the stated heading.\n')
    print('| # | what | /way | expected |\n|---|------|------|----------|')
    k = 0
    chosen = []
    seen = set()
    for g in R.STAIRS:                       # first ramp of each distinct level pair
        key = (g['lo'], g['hi'])
        if key in seen: continue
        seen.add(key); chosen.append(g)
    for g in chosen[:6]:
        k += 1; f, h = g['feet'][0], g['heads'][0]
        print(f'| {k} | {g["id"]} foot ({R.zl(g["lo"])}) | `/way {round(f[1])}, {round(f[0])}, {round(g["zlo"] if "zlo" in g else g["lo"])}` | bottom of a ramp up to {R.zl(g["hi"])} |')
        k += 1
        print(f'| {k} | {g["id"]} head ({R.zl(g["hi"])}) | `/way {round(h[1])}, {round(h[0])}, {g["hi"]}` | top of the same ramp, on {R.zl(g["hi"])} |')
    for r in rooms[:4]:
        k += 1; print(f'| {k} | room "{r["name"]}" | `/way {round(r["y"])}, {round(r["x"])}, {r["lv"]}` | label point of that room |')
    if rooms:
        a, b = rooms[0], rooms[min(3, len(rooms) - 1)]
        r = R.route(a['id'], b['id'])
        if r and r['steps'] and r['steps'][0]['k'] == 'walk' and r['steps'][0]['legs']:
            print(f'\nHeading check: leaving "{a["name"]}" for "{b["name"]}", the first leg is **{r["steps"][0]["legs"][0][0]}**: confirm with your character facing that way.')
    print('\nRecord the result in the zone file (e.g. `VERIFIED = {"S1": True, ...}`) before the page text says anything about being verified.')

# ------------------------------------------------------------------ run
lint(); data(); graph()
routes = output(opt['--site']) if '--site' in opt else None
if '--browser' in opt and '--site' in opt: browser(opt['--site'])
if '--baseline' in opt: regress(opt['--baseline'], routes)
# Reviewed findings the zone file accepts, each with a reason: WAIVERS = [(code, text that must appear in the message, why)]
for i_, (sev, code, msg) in enumerate(RES):
    for wc, wt, why in get('WAIVERS', []):
        if sev == 'WARN' and code == wc and wt in msg: RES[i_] = ('INFO', code, f'(waived: {why}) {msg}'); break
order = {'ERROR': 0, 'WARN': 1, 'INFO': 2}
for sev, code, msg in sorted(RES, key=lambda r: (order[r[0]], r[1])): print(f'{sev:5} {code:3} {msg}')
n = collections.Counter(s for s, _, _ in RES)
print(f'\n{n["ERROR"]} error(s), {n["WARN"]} warning(s), {n["INFO"]} note(s)')
if '--json' in opt: json.dump([dict(severity=s, code=c, message=m) for s, c, m in RES], open(opt['--json'], 'w'), indent=1)
if '--spotcheck' in opt: spotcheck()
sys.exit(1 if n['ERROR'] else 0)
