# SPDX-License-Identifier: Apache-2.0
"""Open a procedures pack with the current pyEfis and fix-gateway readers and
hash everything they return (CRSVAR1, AER-9632). Run once per pack; equal
digests mean the readers behave the same on both. See README.md."""
import sys, hashlib, sqlite3, logging, types
sys.path[:0] = [sys.argv[2] + '/pyEfis/src', sys.argv[2] + '/fix-gateway/src']   # the two checkouts
logging.disable(logging.CRITICAL)
from pyefis.flightplan.procedures import ProcedureIndex
from pyefis.flightplan import proc_load
from pyefis.common import pack_reader
from fixgw.plugins.flightplan import procedures_pack as pp
from fixgw.plugins.flightplan.engine import FLAG_FAF, FLAG_MAP, SEGKIND_APPROACH
pack = sys.argv[1]
h = hashlib.sha256(); g = hashlib.sha256()
n = {'procs': 0, 'assembled': 0, 'load_errors': 0, 'fgw': 0}
con = pack_reader.open_pack(pack, ("procedures", "transitions", "legs"), ("procedures",), name="diff")
h.update(repr(con is not None).encode())
idx = ProcedureIndex(pack)
assert idx.ready
raw = sqlite3.connect(pack)
airports = [a for (a,) in raw.execute("SELECT DISTINCT airport FROM procedures ORDER BY airport")]
dbcyc = raw.execute("SELECT cycle FROM procedures LIMIT 1").fetchone()[0]
for ap in airports:
    procs = idx.procedures_at(ap)
    h.update(repr(procs).encode())
    h.update(repr(idx.runways_at(ap)).encode())
    for proc in procs:
        n['procs'] += 1
        for t in idx.transitions_for(proc.id):
            h.update(repr(t).encode()); h.update(repr(idx.legs_for(t.id)).encode())
        tchoices = proc_load.transition_choices(idx, proc) or [None]
        rchoices = proc_load.runway_choices(idx, proc) if proc.kind != 'approach' else [None]
        for tr in tchoices[:3]:
            for rw in (rchoices or [None])[:2]:
                try:
                    segs = proc_load.assemble(idx, proc, tr, rw, magvar=7.8)
                    h.update(repr(segs).encode()); n['assembled'] += 1
                except proc_load.ProcedureLoadError as e:
                    h.update(repr(e).encode()); n['load_errors'] += 1
        if proc.kind != 'approach':
            continue
        # fix-gateway: the approach's common route as a loaded flight plan
        tid = raw.execute("SELECT id FROM transitions WHERE proc_id = ? AND ident IS NULL", (proc.id,)).fetchone()
        if not tid: continue
        legs = raw.execute("SELECT fix_id, fix_lat, fix_lon, flags FROM legs WHERE transition_id = ? "
                           "AND fix_id IS NOT NULL ORDER BY seq", tid).fetchall()
        route = [types.SimpleNamespace(id=f, lat=la, lon=lo, flags=fl) for f, la, lo, fl in legs]
        seg = types.SimpleNamespace(kind=SEGKIND_APPROACH, pid=proc.ident, first=1, last=len(route))
        found = pp.look_up(pack, route, [seg], dbcyc)
        g.update(repr(found).encode()); n['fgw'] += 1
print(n, 'pyefis', h.hexdigest(), 'fixgw', g.hexdigest())
