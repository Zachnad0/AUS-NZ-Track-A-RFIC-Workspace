#!/usr/bin/env python3
# io_comp_check.py -- IO rule, checked on GEOMETRY: no COMP (diffusion) on the PAD-side net of
# any analog signal pin.
#
# Bailey #211 (chip-06 fab DRC, IO.* markers, 2026-12-17): devices directly connected to the
# CP_OUT and ISS pads. What the fab flags is a pad net reaching diffusion -- a drain, a diode,
# a tap -- without a series element in between. A gate (poly) or a poly resistor terminal is
# fine; a contact onto COMP is not. This floods each pad's net from its DEF pin label down
# through every via and contact and fails if the net holds any COMP.
#
# Connectivity is built so that a resistor STOPS the flood, exactly as LVS sees it:
#   poly     = 30/0 NOT 110/5   (ppolyf_u / ppolyf_u_1k body under the resistor marker)
#   metal m  = M<m> NOT 110/1<m> (rm1..rm5 metal resistors: rm2 ties, the inductor's rm5)
# COMP is cut by poly (a channel is not a conductor, so source and drain stay separate), COMP
# is never connected to poly (a gate is not a contact), and wells/substrate are not
# conductors here, so the flood is the pad's own metal-and-contact island.
#
# PINS: the seven io_type analog pins in info.yaml plus REF_IN (the one CMOS signal input) --
# the eight non-supply signal pads. Supplies are excluded: they are SUPPOSED to touch COMP.
#
# Run: klayout -b -r team_src/magic/analysis/io_comp_check.py [-rd gds=<file>]
#  or: python3 team_src/magic/analysis/io_comp_check.py [gds]      (pip klayout)
# Exit 0 = PASS, 1 = FAIL. Writes nothing.
import os
import sys

try:
    import pya as db
except ImportError:
    import klayout.db as db

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
if sys.argv[0].endswith(".py") and len(sys.argv) > 1:
    GDS = sys.argv[1]
else:
    GDS = globals().get("gds") or os.path.join(REPO, "gds", "chip_top.gds")

PINS = ("IBIAS", "ISS", "VTUNE", "CP_OUT", "Q_N", "I_N", "Q_P", "REF_IN")
DIE = 605.0

L = db.Layout()
L.read(GDS)
top = L.top_cell()
u = L.dbu


l2n = db.LayoutToNetlist(db.RecursiveShapeIterator(L, top, []))
_raw = {}


def raw(l, d):
    """Deep (hierarchical) region of one GDS layer, owned by l2n."""
    if (l, d) not in _raw:
        i = L.find_layer(l, d)
        if i is None:
            i = L.insert_layer(db.LayerInfo(l, d))
        _raw[(l, d)] = l2n.make_layer(i, "L%d_%d" % (l, d))
    return _raw[(l, d)]


def mk(name, r):
    l2n.register(r, name)
    l2n.connect(r)
    return r


comp = mk("comp", raw(22, 0) - raw(30, 0))      # split at every gate: S and D are separate
poly = mk("poly", raw(30, 0) - raw(110, 5))
cont = mk("cont", raw(33, 0) & raw(33, 0))
metal = [None] + [mk("m%d" % m, raw(*lay) - raw(110, 10 + m))
                  for m, lay in enumerate(((34, 0), (36, 0), (42, 0), (46, 0), (81, 0)), 1)]
vias = [mk("v%d" % k, raw(*lay) & raw(*lay)) for k, lay in enumerate(((35, 0), (38, 0), (40, 0), (41, 0)), 1)]
l2n.connect(cont, comp)
l2n.connect(cont, poly)
l2n.connect(cont, metal[1])
for k, v in enumerate(vias, 1):
    l2n.connect(metal[k], v)
    l2n.connect(v, metal[k + 1])
l2n.extract_netlist()

# DEF pin labels: top-cell 36/10 texts within 1 um of the die edge
seeds = {}
_it = top.shapes(L.layer(36, 10)).each()
for s in _it:
    if not s.is_text() or s.text.string not in PINS:
        continue
    x, y = s.text.x * u, s.text.y * u
    if min(x, y, DIE - x, DIE - y) <= 1.0:
        seeds[s.text.string] = db.DPoint(x, y)

ok = True
print("== IO rule: no COMP on a pad-side net (%s) ==" % GDS)
for pin in PINS:
    if pin not in seeds:
        print("%-7s FAIL  no DEF pin label at the die edge" % pin)
        ok = False
        continue
    net = l2n.probe_net(metal[2], seeds[pin])
    if net is None:
        print("%-7s FAIL  label at %s is not on M2" % (pin, seeds[pin]))
        ok = False
        continue
    rc = l2n.shapes_of_net(net, comp, True)
    rp = l2n.shapes_of_net(net, poly, True)
    rk = l2n.shapes_of_net(net, cont, True)
    a_comp = rc.area() * u * u
    good = rc.is_empty()
    ok &= good
    where = ""
    if not good:
        bb = rc.bbox().to_dtype(u)
        where = "  COMP bbox %s" % bb
    print("%-7s %s  COMP %.3f um2 (%d shapes), poly %d, contacts %d%s"
          % (pin, "PASS" if good else "FAIL", a_comp, rc.count(), rp.count(), rk.count(), where))
print("RESULT: %s" % ("PASS" if ok else "FAIL"))
sys.exit(0 if ok else 1)
