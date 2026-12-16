# fab_rules_chip06.py -- the three rules the fab's Calibre DRC flagged on A01 in chip 06, as the
# fab defines them, run flat on a GDS. Exit 0 iff all three are clean.
#
#   klayout -b -r fab_rules_chip06.py [-rd gds=<file.gds>] [-rd cell=<name>]
#   python3 fab_rules_chip06.py [<file.gds> [<cell>]]          (needs the klayout module)
#   default: gds/chip_top.gds of this repo, its top cell
#
#   MIMTM.10  no Via3 may touch the M4 bottom plate of a MIM; the plate connects ONLY through
#             Via4.  Checked as: Via3 interacting (M4 interacting FuseTop 117/5)  -> must be empty
#   MSLOT.9d  the M5 top plate must cover the whole MIM.  Checked as: MIM 75/0 NOT M5 -> empty
#   LU.4a     every PCOMP (COMP & Pplus) point in an n-well within 50 um of an N-tap
#             (COMP & Nplus) in the SAME well.  Checked per merged n-well as:
#             PCOMP NOT (N-taps sized by 50 um) -> empty.  Region.sized() grows by an
#             octagon, which reaches slightly less far than a circle on the diagonals, so this
#             can only over-report, never miss.
#
# Fixed 2026-12-16: MIMTM.10 / MSLOT.9d in phase5/ib_conv_v1.tcl (4 instances via
# DIV2_QUAD_v1), LU.4a by a second N-tap for CP_v1's PMOS well in phase5/route_chip.py.
# On the pre-fix GDS (sha 33d93855...) this reports 8 / 4 (44.736 um2) / 1.
import os, sys
try:
    import pya as db                     # klayout -b -r (and the pip klayout package)
except ImportError:
    import klayout.db as db
if sys.argv and sys.argv[0].endswith(".py"):   # python3 fab_rules_chip06.py [gds [cell]]
    ARGS = sys.argv[1:]
else:                                    # klayout -b -r: -rd gds=... / -rd cell=... are globals
    ARGS = [globals().get("gds"), globals().get("cell")]

here = os.path.dirname(os.path.abspath(__file__))
gds = ARGS[0] if ARGS and ARGS[0] else os.path.join(here, "..", "..", "..", "gds", "chip_top.gds")
L = db.Layout(); L.read(gds)
top = L.cell(ARGS[1]) if len(ARGS) > 1 and ARGS[1] else L.top_cell()
u = L.dbu

def R(l, d=0):
    i = L.find_layer(l, d)
    return db.Region(top.begin_shapes_rec(i)).merged() if i is not None else db.Region()

bad = 0
m4, v3, fuse, mim, m5 = R(46), R(40), R(117, 5), R(75), R(81)
hit = v3.interacting(m4.interacting(fuse))
print("MIMTM.10  Via3 on a FuseTop M4 plate : %d" % hit.count(),
      [str(p.bbox().to_dtype(u)) for p in hit.each()][:8])
bad += hit.count()

nc = mim - m5
print("MSLOT.9d  MIM NOT M5                 : %d shapes, %.3f um2" % (nc.count(), nc.area() * u * u))
bad += nc.count()

comp, nplus, pplus, nwell = R(22), R(32), R(31), R(21)
pcomp, ntap = comp & pplus, comp & nplus
far_wells = []
for w in nwell.each():
    W = db.Region(w)
    p = pcomp & W
    if p.is_empty():
        continue
    far = p - (ntap & W).sized(int(round(50.0 / u)))
    if not far.is_empty():
        far_wells.append((W.bbox().to_dtype(u), far.bbox().to_dtype(u), (ntap & W).count()))
print("LU.4a     n-wells with PCOMP > 50 um from a same-well N-tap : %d" % len(far_wells))
for wb, fb, n in far_wells[:8]:
    print("          well %s  far PCOMP %s  N-taps %d" % (wb, fb, n))
bad += len(far_wells)

print("%s  (%s, cell %s)" % ("PASS" if bad == 0 else "FAIL", gds, top.name))
sys.exit(0 if bad == 0 else 1)
