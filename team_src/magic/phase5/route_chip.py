#!/usr/bin/env python3
# route_chip.py -- add top-level power/signal metal to the PLACED chip_top.gds, write it back.
# Run AFTER chip_merge.py. Iterate: chip_merge -> route_chip -> run_drc / verify_cp / chip_conn.
#
# GND needs NO routing: every block's VSS and vco.GND already extract as VSUBS (substrate) --
# a chip-wide common with no pad. So power routing is just VDDA and VDDD.
#
# LAYER DISCIPLINE (silent-short fix): horizontal buses on M5; vertical risers on M4; a riser
# vias to M5 ONLY at its own target bus. An M5 riser is allowed ONLY inside a verified M5-clear
# corridor AND only where no other M5 bus shares its x (so it crosses only its target bus).
import pya, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import route_lib as R

# --out PATH: the chip_top.gds this pass reads and writes back (it is an in-place pass).
# Defaults to the committed repo path so the recorded invocation is unchanged.
# Repo root: $UPRJ_ROOT if set, else three levels up from this file (team_src/magic/phase5).
REPO = os.environ.get("UPRJ_ROOT") or os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
GDS = os.path.join(REPO, "gds", "chip_top.gds")
if "--out" in sys.argv:
    GDS = sys.argv[sys.argv.index("--out") + 1]
ly = pya.Layout(); ly.read(GDS)
chip = ly.cell("chip_top")
if chip is None:
    raise SystemExit("chip_top not found")

# --- GND ring (M5, 15um) in a 20um margin around the die. Electrically GND is already the
#     substrate common (VSUBS), but that is a HIGH-impedance return for ~26mA across 472um;
#     the ring is a low-Z metal backbone. Channel-budget: the band cannot hold GND15+VDDD12+
#     VDDA3, so GND rides the perimeter margin (top blocks tap up, DIV2 taps down, ibias left).
GY_BOT, GY_TOP, GX_L, GX_R, RW = -10.0, 280.0, -10.0, 482.0, 15.0
R.hwire(chip, ly, 5, GX_L - RW/2, GX_R + RW/2, GY_BOT, w=RW)   # bottom
R.hwire(chip, ly, 5, GX_L - RW/2, GX_R + RW/2, GY_TOP, w=RW)   # top
R.vwire(chip, ly, 5, GY_BOT, GY_TOP, GX_L, w=RW)              # left
R.vwire(chip, ly, 5, GY_BOT, GY_TOP, GX_R, w=RW)              # right

def gnd_tap(tx, ty, tm, direction, w):
    """tap a VSS extent point, escape to M4, run to the M5 GND ring, via4 up onto it."""
    R.via_stack(chip, ly, tm, 4, tx, ty)
    if direction == "down":
        R.vwire(chip, ly, 4, ty, GY_BOT, tx, w=w); R.via1_at(chip, ly, 4, 5, tx, GY_BOT)
    elif direction == "up":
        R.vwire(chip, ly, 4, ty, GY_TOP, tx, w=w); R.via1_at(chip, ly, 4, 5, tx, GY_TOP)
    elif direction == "left":
        R.hwire(chip, ly, 4, tx, GX_L, ty, w=w); R.via1_at(chip, ly, 4, 5, GX_L, ty)
    elif direction == "right":
        R.hwire(chip, ly, 4, tx, GX_R, ty, w=w); R.via1_at(chip, ly, 4, 5, GX_R, ty)

# accessible taps (VSS extents from vss_extent.py), strap sized ~1mA/um for the block's share:
gnd_tap(120.0, 8.0, 2, "down", 23.0)    # DIV2.VSS (22.4 mA) -> bottom ring
gnd_tap(2.0, 209.5, 2, "left", 2.0)     # ibias.VSS (1 mA) reaches x0.7 -> left ring
gnd_tap(233.0, 262.0, 4, "up", 2.0)     # PFD.VSS (0.5 mA) -> top ring


# ============================ PHASE C: the VDDD power path ============================
# item 23. The pad->DIV2 VDDD path was four SINGLE via cuts (22.9 mA/cut, 82x the 0.28
# mA/cut limit) carrying 412 mV of a 706 mV total drop. Everything below replaces those
# with arrays and puts metal in parallel wherever a MEASURED window allows it.
#
# Array pitch 0.63 um = 0.26 via + 0.37 space. The DRM DOES define a large-array spacing --
# V2.2b / V3.2b / V4.2b, "via space in a 4x4 or larger array : 0.36 um" -- so 0.36 is the
# binding number, not 2x the 0.26 minimum. 0.63 is the pitch route_chip already uses for the
# ESD via1 plates, kept for consistency; it clears V*.2b by 0.01.
C_PITCH = 0.63
C_ENC = 0.10            # metal enclosure of a via inside an array plate
C_CLR = 0.56            # centre-to-centre keep-away from a CHILD contact
                        # = 0.13 + 0.30 (60 iu, the B6 generator margin) + 0.13


def c_array(m_lo, m_hi, x1, y1, x2, y2, px=C_PITCH, py=C_PITCH, skip_x=(), plates=()):
    """Via array between adjacent metals m_lo/m_hi filling [x1,x2]x[y1,y2].
    Cut centres are inset by C_ENC + via/2 so the landing plates cover every cut.
    skip_x drops any column within C_CLR of a listed x (child contacts / corridors).
    plates paints a solid landing plate on each listed metal over the whole window."""
    v = R.VIA_SIZE / 2.0
    m = v + C_ENC
    xs = []
    x = x1 + m
    while x <= x2 - m + 1e-9:
        xs.append(round(x, 4))
        x += px
    ys = []
    y = y1 + m
    while y <= y2 - m + 1e-9:
        ys.append(round(y, 4))
        y += py
    xs = [x for x in xs if all(abs(x - t) >= C_CLR for t in skip_x)]
    vl = R.VIA_BETWEEN[m_lo]
    for x in xs:
        for y in ys:
            R.box(chip, ly, vl, x - v, y - v, x + v, y + v)
    for mm in plates:
        R.box(chip, ly, R.METAL[mm], x1, y1, x2, y2)
    return len(xs) * len(ys)


C_CUTS = {}
# ============================ end PHASE C preamble ============================

# --- buses in the clear y[180,205] band (M5), EM-sized ---
BUS = {"VDDA": 199.0, "VDDD": 188.0}
BUS_W = {"VDDA": 3.0, "VDDD": 12.0}
BUS_X = {"VDDA": (60.0, 405.0), "VDDD": (55.0, 236.0)}  # VDDD extended left to feed the DIV2 comb
for net, y in BUS.items():
    x1, x2 = BUS_X[net]
    R.hwire(chip, ly, 5, x1, x2, y, w=BUS_W[net])

# --- ABOVE-band drops: port -> via stack to M4 -> M4 riser DOWN to bus -> via4 to M5 bus ---
DROPS = [
    ("VDDA", 219.48, 231.61, 2, 2.0),   # CP.VDD  M2
    ("VDDA", 74.16, 231.60, 2, 2.0),    # ibias.VDD M2
    ("VDDD", 229.68, 256.76, 4, 2.0),   # PFD.VDD  M4
]
for net, x, y, m, w in DROPS:
    yb = BUS[net]
    R.via_stack(chip, ly, m, 4, x, y)
    R.vwire(chip, ly, 4, y, yb, x, w=w)
    R.via1_at(chip, ly, 4, 5, x, yb)

# --- BELOW-band corridor taps: tap net at an accessible extent point, ride an M5-CLEAR column
#     up to the bus. (tap_x,tap_y,tap_metal, corridor_x, jog_metal, bus, riser_w) ---
def corridor_tap(tx, ty, tm, cx, jm, net, w):
    yb = BUS[net]
    R.via_stack(chip, ly, tm, jm, tx, ty)          # escape to jog layer
    if abs(cx - tx) > 0.01:
        R.hwire(chip, ly, jm, tx, cx, ty, w=w)     # jog to the corridor x on jog layer
    R.via_stack(chip, ly, jm, 5, cx, ty)           # up to M5 in the corridor
    R.vwire(chip, ly, 5, ty, yb, cx, w=w)          # M5 riser up the clear column to the bus

# DIV2.VDD MULTI-POINT tap (EM, item 2): DIV2's VDD are thin 0.28um M4 collectors; a single via
# funnels all 22.4mA -> 80 mA/um. Instead inject at MANY clear M4 columns (3um pitch) so each
# collector segment carries only its local ~3um-span current (~0.28mA -> ~1 mA/um). Each tap: M4
# riser from the collector up its clear column to the VDDD bus, via4 onto the bus.
# PHASE C: the 40 x 0.40 um M4 finger comb (1.43 mA/um, landing by abutment on DIV2's bare
# 0.28 um M4 haul) is REPLACED by a via-array landing on DIV2's two M2/M3 VDD plate bands.
# Band geometry is the B5/B6 generator's own `b2_slab metal3` output, in chip core coords
# (core = DIV2 iu/200 + (65,105)):
#   lower band  y 118.40..123.86   (DIV2 iu 2680..3772)
#   upper band  y 124.14..129.60   (DIV2 iu 3828..4920)
#   bare M4 haul between them      y 123.86..124.14   (0.28 um -- NOT landed on)
# The plate is continuous in x over 59.86..108.72 EXCEPT the CK corridor at x 63.78..66.44,
# which is where chip_top drives VCO_OUTP down through the block (B6 generator invariant 3).
# The only child contacts inside the bands are the B6 stitch columns at x 59.87, 77.87 and
# 108.37; C_CLR keeps every parent cut 60 iu clear of them, and the haul-centreline stitch
# at y 124.0 is outside both bands by construction.
C_LAND_X = [(66.90, 74.60), (79.10, 107.50)]     # inside the plate, clear of 63.78-66.44 and
C_LAND_SKIP = (59.87, 77.87, 108.37)             #   of every child contact column
for bx1, bx2 in C_LAND_X:
    for by1, by2 in ((118.86, 123.40), (124.60, 129.14)):
        C_CUTS["land_v3"] = C_CUTS.get("land_v3", 0) + c_array(
            3, 4, bx1, by1, bx2, by2, px=1.26)
# One parent M4 plate over both bands AND the bare haul between them: same net, so overlapping
# the 0.28 um haul is a bonus connection, not a violation. The same plate continues north as
# the feeder riser -- the comb's 40 x 0.4 um risers at 3 um pitch are gone, so the whole
# channel is free. The only other-net M4 left in it are the two via4 pads of the I/Q M5 hauls
# at x 75.78-76.22 and x 114.78-115.00; C_LAND_X clears both by 0.78 um. Feeder width
# 7.7 + 28.4 = 36.1 um -> 0.63 mA/um, R = 0.09 * 48.3/36.1 = 0.12 ohm.
for bx1, bx2 in C_LAND_X:
    R.box(chip, ly, R.METAL[4], bx1, 118.66, bx2, 177.40)
# M5 plate on top of the feeder, merging into the VDDD bus, with a via4 array into it. M5 is
# measured free over y 172..178 in this channel (the I/Q M5 hauls are down at y 139.8-143.2).
for bx1, bx2 in C_LAND_X:
    R.box(chip, ly, R.METAL[5], bx1, 172.00, bx2, BUS["VDDD"])
    C_CUTS["land_v4"] = C_CUTS.get("land_v4", 0) + c_array(
        4, 5, bx1, 172.40, bx2, 177.20, px=1.26)
# vco.VDD: DEFERRED. The ONLY M5-riser-able column over vco is x[388,394] (OUT_p/OUT_n M5 fill
# x[396,472]; spiral fills x<=366). But vco.VDD's M2 there is a 1.5um wire interleaved with
# other-net active M2 at ~0.14um, so a via pad lands 0.14um off it (M2.2a) and does not merge --
# no clean tap without reopening vco (its VDD has no wider/edge-accessible reach). vco.VDD ISS
# ride to VDDA needs a vco-internal supply pin. Flag for Greg. VDDA stays CP+ibias (2/3).
# R.via_stack(chip, ly, 2, 5, 392.5, 74.3); R.vwire(chip, ly, 5, 74.3, 199.0, 392.5, w=2.0)

# --- die-edge port labels (rung 4c). A top-level label needs top-level metal to land on:
#     paint a small patch on the port's centerline (overlaps the block port -> connects) and
#     drop a text on the metal LABEL datatype (10) so magic reads it as a chip_top port. ---
def port_label(name, x, y, m, patch=True):
    if patch:
        p = 0.30
        R.box(chip, ly, R.METAL[m], x - p, y - p, x + p, y + p)
    lyr = ly.layer(R.METAL[m][0], 10)
    chip.shapes(lyr).insert(pya.DText(name, pya.DTrans(pya.DVector(x, y))))

# VDDA/VDDD land on their own M5 buses (already top-level metal -> no patch).
port_label("VDDA", 200.0, BUS["VDDA"], 5, patch=False)
port_label("VDDD", 180.0, BUS["VDDD"], 5, patch=False)
# GND ring port label. GROUND is ONE electrical net (shared p-substrate), so LVS carries ONE
# ground port = VSSA (bottom ring). The SECOND ground PAD, VSSD (info.yaml pad #11, Bailey's
# power/ground pairing), bonds to the SAME ring at the top edge ~ (200, GY_TOP) -- a second bond
# point, not a second net (separates only bond-wire L). It is not a distinct LVS port; giving it
# its own label would create a netgen port error against the one-net golden. (A1b -> ask Bailey.)
port_label("VSSA", 200.0, GY_BOT, 5, patch=False)   # the ground port (bottom ring)
# block ports: patch on the port centerline (chip coords, port_map.py) + label.
PORT_LABELS = [
    ("IBIAS",  71.30, 223.90, 2),   # ibias.IBIAS
    ("VTUNE",  358.68, 66.70, 1),   # vco.TUNE
    ("ISS",    395.84, 60.33, 2),   # vco.ISS
    ("CP_OUT", 272.25, 215.41, 4),  # CP.CP_OUT
    ("I_P",    235.18, 140.27, 1),  # DIV2.I_P
    ("I_N",    2.18, 140.27, 1),    # DIV2.I_N
    ("Q_P",    235.18, 51.92, 1),   # DIV2.Q_P
    ("Q_N",    2.18, 51.92, 1),     # DIV2.Q_N
    ("REF_IN", 210.28, 257.60, 3),  # PFD.REF
]
for name, x, y, m in PORT_LABELS:
    port_label(name, x, y, m)

# --- signals (rung 4b). SAME-LAYER ESCAPE: extend a pin along its OWN axis out of the block
#     (min width, no via pad, so neighbour spacing stays as-drawn), then via up in open space.
#     Signals M2/M3, power M4/M5, never crossing a same-layer power riser. ---
# UP: PFD.UP M2 pin x[245.4,247.5] (vertical) -> escape UP into the y270.3-272.5 gap (above PFD,
#     below the GND ring); CP.UP M3 pin x282 -> escape UP into the y233-245 CP/PFD gap.
UPX = 246.12                                       # PFD.UP label x (DOWN is at 247.24)
R.vwire(chip, ly, 2, 268.0, 271.0, UPX, w=0.3)     # narrow M2 stub up out of PFD (clear of DOWN)
R.via_stack(chip, ly, 2, 4, UPX, 271.0)            # via up in the open gap (no neighbour here)
R.hwire(chip, ly, 4, UPX, 282.25, 271.0, w=0.6)    # M4 across to x282.25 (right of PFD, clear of risers)
R.vwire(chip, ly, 4, 271.0, 238.0, 282.25, w=0.6)  # M4 down (same net -> its own L corner)
R.via_stack(chip, ly, 3, 4, 282.25, 238.0)         # to M3 at the CP.UP escape (above CP, open)
R.vwire(chip, ly, 3, 238.0, 228.0, 282.25, w=0.28) # extend CP.UP M3 (x282.11-282.39 pin) down onto it

# DOWN: PFD.DOWN M2 pin (label x247.24) up-escape; CP.DOWN M2 (x270-273 @ y214.8) extend RIGHT
# along its own axis into the CP<->vco gap (x283.5-290, free), then rise. M4 riser at x285.
DNX = 247.24
R.vwire(chip, ly, 2, 268.0, 272.0, DNX, w=0.3)     # PFD.DOWN M2 stub up out of PFD (clear of UP)
R.via_stack(chip, ly, 2, 4, DNX, 272.0)
R.hwire(chip, ly, 4, DNX, 285.0, 272.0, w=0.6)     # M4 across at y272 (0.4um clear of UP's y271 M4)
R.vwire(chip, ly, 4, 272.0, 214.8, 285.0, w=0.6)   # M4 down in the CP<->vco gap
R.via_stack(chip, ly, 2, 4, 285.0, 214.8)          # to M2 at the CP.DOWN escape (open gap)
R.hwire(chip, ly, 2, 273.3, 285.0, 214.8, w=0.28)  # extend CP.DOWN M2 right onto the escape

# FB: PFD.FB M2 (230.44,245, PFD bottom edge) -> DIV2.I_P M1 (235.18,140, DIV2 right edge) =
# the I_P net (I_P pad is labelled there). Down the x287 column (right of CP) into the DIV2/vco
# channel. M4 for the long vertical run (power-free column).
R.vwire(chip, ly, 2, 245.3, 240.0, 230.44, w=0.3)  # PFD.FB M2 down out of PFD into the gap
R.hwire(chip, ly, 2, 230.44, 232.5, 240.0, w=0.3)  # jog right in the gap, clear of PFD.VDD's M4 riser@229.68
R.via_stack(chip, ly, 2, 3, 232.5, 240.0)          # -> M3 (whole FB run is M3 here, so it crosses
R.hwire(chip, ly, 3, 232.5, 287.0, 240.0, w=0.6)   #   the UP/DOWN M4 verticals @x282/285 and the
R.vwire(chip, ly, 3, 240.0, 140.0, 287.0, w=0.6)   #   VCO_OUT M4 band lanes on a DIFFERENT layer)
R.via_stack(chip, ly, 3, 4, 287.0, 140.0)          # to M4 for the guard crossing
R.hwire(chip, ly, 4, 287.0, 235.5, 140.27, w=0.6)  # M4 left, OVER the DIV2 x237 VDD guard (M4 vs M1)
R.via_stack(chip, ly, 1, 4, 235.5, 140.27)         # down onto DIV2.I_P M1 (x235.5, before the guard)

# VGP/VGN/IB_DIV2 (analog signals): DEFERRED. The pins are wide (tappable), but ibias.VGP/VGN
# sit INTERIOR to ibias (x48.9 / x82, ~140um from the right edge), so any run to CP crosses
# ibias's dense internal metal (M2 92 / M3 30 / M4 7). Signal H-hops also must avoid the power
# M4 risers and M5 buses (a first VGP cut on M4 shorted to VDDA by crossing ibias.VDD's riser).
# That leaves only M3 over ibias, which its own M3 defeats. Needs channel-only routing with the
# ibias pins escaped to an edge, or block pin escapes -- a dedicated pass. (LAYER PLAN for it:
# power M4/M5, signals M2/M3, route in Band C x189-210 / the y180-205 band, never over a block.)

# VGP: ibias.VGP M2 (x44.9-52.9 @ y222) via up the CLEAR M4 column at x48 to the top margin,
# across, down Band C (x189-210, free) to CP.VGP (x210-262 @ y224-233). No block edit -- the
# M3/M4 column above VGP is clear to the ibias top edge.
R.via_stack(chip, ly, 2, 4, 48.9, 222.1)          # VGP tap up to M4 (no M2 neighbour within 1um)
R.vwire(chip, ly, 4, 222.1, 271.0, 48.9, w=0.6)   # M4 up the clear column, out the ibias top
R.hwire(chip, ly, 4, 48.9, 200.0, 271.0, w=0.6)   # M4 across the top margin to Band C
R.vwire(chip, ly, 4, 271.0, 228.0, 200.0, w=0.6)  # M4 down Band C to CP.VGP's vertical-wire y
R.hwire(chip, ly, 4, 200.0, 205.0, 228.0, w=0.6)  # M4 right into Band C, clear of CP
R.via_stack(chip, ly, 2, 4, 205.0, 228.0)         # down to M2 in Band C (open)
R.hwire(chip, ly, 2, 205.0, 210.5, 228.0, w=0.28)  # extend CP.VGP left-edge vertical (x210.5) left,
#                                                     y228 clear of the CP.VDD M2 rail @ y231.6

# VGN: ibias.VGN M2 (x77.9-85.9 @ y268.6, top edge) via up, DOWN the CLEAR M4 column at x81.92
# into the band, across the band (y200, clear full width), up to CP.VGN bottom (x230.6-234.9 @ y206.3).
R.via_stack(chip, ly, 2, 4, 81.92, 268.6)         # ibias.VGN up to M4 (8um pin, no M2 neighbour)
R.vwire(chip, ly, 4, 268.6, 183.0, 81.92, w=0.6)  # M4 down the clear column to y183 (BELOW the
#                                                    y188 VDDD / y199 VDDA buses + their M4 risers)
R.hwire(chip, ly, 4, 81.92, 232.0, 183.0, w=0.6)  # M4 across at y183, clear of the power risers
R.via_stack(chip, ly, 2, 4, 232.0, 183.0)         # down to M2 (x232 is right of the risers)
R.vwire(chip, ly, 2, 183.0, 206.5, 232.0, w=0.28) # M2 up (crosses the M5 buses on a diff layer) to CP.VGN

# IB_DIV2: DIV2.IBIAS M3 (x142.2, reaches y142.78; column clear above) extend UP out of DIV2 to
# the band; ibias.IB_DIV2 (x96.8-148.5 @ y268.5 top edge) down the clear M4 column; join at y183.
R.vwire(chip, ly, 3, 142.78, 186.0, 142.2, w=0.28)  # extend DIV2.IBIAS M3 up the clear column into band
R.via_stack(chip, ly, 3, 4, 142.2, 186.0)           # to M4 in the band
R.via_stack(chip, ly, 2, 4, 120.0, 268.5)           # ibias.IB_DIV2 up to M4 (wide pin)
R.vwire(chip, ly, 4, 268.5, 186.0, 120.0, w=0.6)    # M4 down the clear column into the band
R.hwire(chip, ly, 4, 120.0, 142.2, 186.0, w=0.6)    # M4 across at y186 (clear of VGN's y183, below y188 bus)

# vco.VDD: M2 wire x390-410. Via up at x405 (M3 column clear y76-179; OUT_p/n M5 and the M4 bar
# are on OTHER layers) and rise M3 straight to the VDDA bus at its x405 right end.
R.via_stack(chip, ly, 2, 3, 405.0, 74.85)         # vco.VDD M2 -> M3
R.vwire(chip, ly, 3, 74.85, 199.0, 405.0, w=0.4)  # M3 up the clear column to the VDDA bus y
R.via_stack(chip, ly, 3, 5, 405.0, 199.0)         # to M5 onto the VDDA bus (BUS_X VDDA ends at 405)

# VCO_OUTP/N: the differential pair. OUT_p/n leads at y95.5 escape UP on their M3 columns
# (clear y95-179; spiral is M5, the underpass bar is M4) to the band, M4 across to the DIV2
# CK/CKB M3 columns (x65 / x130 clear), down onto CK/CKB. Lanes y181 (OUT_p) / y184 (OUT_n).
#
# MOVED 2026-09-18. These x were 401.8 and 398.0, which are vco_v1 local -0.2 and -4.0 um --
# the OLD bus positions, taken (like vco_v1.tcl's own P1x/P2x) from the abstract's 10x-wrong
# port labels. Both sat inside the coil's EAST terminal pad, so at chip level OUT_p and OUT_n
# were the same node, exactly as inside vco_v1. With vco_v1 rebuilt onto the real terminals
# the taps follow: the buses are at vco_v1 local -40.0 (OUT_p, west terminal) and -2.0 (OUT_n,
# east terminal), and vco_v1's bbox-LL (-112,-119.48) is placed at core (290,0), so
# core x = local x + 402 -> 362.0 and 400.0. Derived from the built gds/vco_v1.gds by
# team_src/magic/analysis/vco_tank_proof.py's sibling check, not pasted.
for outnet, xv, xd, ylane in [("OUT_p", 362.0, 65.0, 181.0), ("OUT_n", 400.0, 130.0, 184.0)]:
    R.via_stack(chip, ly, 3, 5, xv, 95.5)             # tap the OUT lead (M5) -> M3
    R.vwire(chip, ly, 3, 95.5, ylane, xv, w=0.4)      # M3 up the clear vco column into the band
    R.via_stack(chip, ly, 3, 4, xv, ylane)            # -> M4 for the long band crossing
    if outnet == "OUT_n":
        # LENGTH-MATCH (item 3), RETUNED 2026-09-18 for the moved taps. Path lengths are
        # (ylane - 95.5) + |xv - xd| + (ylane - 110.0):
        #   OUT_p  85.5 + 297.0 + 71.0 = 453.5 um   (was 86.5 + 336.8 + 71.0 = 494.3)
        #   OUT_n  88.5 + 270.0 + 74.0 = 432.5 um   (was 89.5 + 268.0 + 74.0 = 431.5)
        # so the shortfall is 21.0 um, not the old 62.8. The notch shrinks to match: east 6.0,
        # up 4.5, west 6.0, down 4.5 = +21.0 um exactly -> OUT_n 453.5 um, Delta 0.0 %.
        # Corridor measured clear on M4 over core x399-408, y183-189.5: the only other things
        # there are vco.VDD's M3 column at x405 and this net's own y184 lane, and the notch
        # stays south of the VDDD M5 bus (y182-194 runs only to x236) and well west of the die
        # edge at x423.
        R.hwire(chip, ly, 4, xv, 406.0, ylane, w=0.4)      # east  y184: 400 -> 406    (+6.0)
        R.vwire(chip, ly, 4, ylane, 188.5, 406.0, w=0.4)   # up    x406: 184 -> 188.5  (+4.5)
        R.hwire(chip, ly, 4, xv, 406.0, 188.5, w=0.4)      # west  y188.5: 406 -> 400  (+6.0)
        R.vwire(chip, ly, 4, 188.5, ylane, xv, w=0.4)      # down  x400: 188.5 -> 184  (+4.5)
    R.hwire(chip, ly, 4, xd, xv, ylane, w=0.4)        # M4 across the band (below the y188 bus) to DIV2
    R.via_stack(chip, ly, 3, 4, xd, ylane)            # -> M3 at the DIV2 CK/CKB column
    R.vwire(chip, ly, 3, ylane, 110.0, xd, w=0.4)     # M3 down the clear DIV2 column
    R.via_stack(chip, ly, 2, 3, xd, 109.8)            # -> M2 onto DIV2.CK / CKB

# --- PHASE 8 (a): the matched I/Q quad to the north pads -------------------------------------
# Ported from analysis/phase8_incontext.py, whose five-part in-context gate this geometry
# already passed (plan doc 3l). CORE coordinates here: everything below the frame step is
# core-frame, and the seat translates it. die = core + 200 on both axes.
#
# Escapes are NOT arbitrary -- each one fixes a specific silent short that DRC could not see:
#   * all four escape on M3 VIA-AT-THE-PIN (escl 3). An M1 escape hwire out of Q_N/I_N hits
#     DIV2's M1 frame (M1.2a), and out of I_P/Q_P it runs east across the ib_conv_v1
#     a_8764_6964# bias node and SHORTS the output to it -- invisible to DRC (an overlap
#     leaves no spacing gap) and invisible to a routes-only extract (3l).
#   * the left risers run WEST-TO-EAST (Q_N's riser west of I_N's) so neither escape sweeps
#     across the other's riser. That overlap is DRC-clean and merged I_N into Q_N (3i).
#   * I_P carries novia: its pin is already a full M1-via1-M2-via2-M3-via3-M4 stack, so adding
#     our own via1/via2 trips V1.2a/V2.2a against the pin's. The M3 route lands on the pin's
#     existing M3 instead. Q_N/I_N/Q_P pins are M1-only and take the via stack.
#   * I_P low-jog into the west column, Q_P high-jog into the east column, so no lane crosses
#     a riser (M3.2a).
# JOB B: I_P is OFF the pin list (docs/verification.md 8.10 -- its pad's 875 fF through
# XR_SER_IP's 1 kohm collapses the PFD feedback clock to 11 % swing). DIV2.I_P still reaches
# PFD.FB through the dedicated chip-level FB route above, so only the PAD haul goes.
# Q_P moves N05 -> N04, i.e. onto I_P's old pad x. Every other I/Q pad is unchanged.
IQ_TAP  = {"Q_N": (2.18, 51.92), "I_N": (2.18, 140.27), "Q_P": (235.18, 51.92)}
IQ_PAD  = {"Q_N": -32.5, "I_N": 67.5, "Q_P": 167.5}                 # core x of N02..N04 centres
IQ_PADY = 349.0                                                     # core y of the north pin row
IQ_PLAN = {
    "Q_N": dict(esc=-3.6, jog=None,           lane=290.0),
    "I_N": dict(esc=-2.3, jog=None,           lane=300.0),
    # JOB B: Q_P now lands on I_P's old pad (N05 -> N04), so its lane runs x167.5 -> jog_x.
    # With the jog left at 200.0 that lane SPANS core x192, where CP_OUT's M3 riser threads
    # "between I_P's lane and Q_P's" -- and Q_P merged into CP_OUT (LVS: XCP_v1_0 ... Q_P ...,
    # CP_OUT absent from the port list). Q_P inherits I_P's jog x for the same reason it
    # inherited its pad: the column at x185 is exactly the one I_P vacated.
    "Q_P": dict(esc=+17.0, jog=(185.0, 198.0), lane=316.0),
}

def iq_pts(net, ser_extra):
    tx, ty = IQ_TAP[net]; px = IQ_PAD[net]; pl = IQ_PLAN[net]
    ex = tx + pl["esc"]
    pts = [(tx, ty), (ex, ty)]                       # escape on M3, from the via at the pin
    if pl["jog"] is None:
        pts += [(ex, pl["lane"])]
    else:
        jx, jy = pl["jog"]
        pts += [(ex, jy), (jx, jy), (jx, pl["lane"])]
    if ser_extra > 1e-6:
        pts += R.meander_points(pts[-1][0], px, pl["lane"], ser_extra, 0.4, 3, amp=6.0)[1:]
    else:
        pts += [(px, pl["lane"])]
    return pts

def iq_len(net, ser_extra):
    return R.path_length(iq_pts(net, ser_extra)) + abs(IQ_PADY - IQ_PLAN[net]["lane"])

iq_base = {n: iq_len(n, 0.0) for n in IQ_PAD}
IQ_TARGET = max(iq_base.values())
print("IQ base lengths (core frame): %s" % {n: round(iq_base[n], 2) for n in IQ_PAD})
print("IQ matched target %.3f um (set by %s)" % (IQ_TARGET, max(iq_base, key=iq_base.get)))

iq_final = {}
for net in IQ_PAD:
    tx, ty = IQ_TAP[net]; px = IQ_PAD[net]; pl = IQ_PLAN[net]
    pts = iq_pts(net, IQ_TARGET - iq_base[net])
    if not pl.get("novia"):
        R.via_stack(chip, ly, 1, 3, tx, ty)          # M1-only pin -> M3 AT the tap
    R.route_path(chip, ly, 3, pts, w=0.4)            # M3 haul + matching serpentine
    R.via_stack(chip, ly, 2, 3, px, pl["lane"])      # down to M2 for the pad drop
    R.vwire(chip, ly, 2, pl["lane"], IQ_PADY, px, w=0.4)
    # Land on the DEF pin FINGERS, not on the slot centre. Each asig_5p0 pin is 8 separate
    # 2.54 um Metal2 fingers spanning +/-22.16 um about the slot centre (plan doc 1e); the
    # centre itself falls in a GAP between fingers, so a bare 0.4 um drop would touch nothing.
    # One M2 bar across the whole finger row ties all 8 -- they are the same pin.
    R.box(chip, ly, (36, 0), px - 22.16, IQ_PADY, px + 22.16, IQ_PADY + 1.0)
    chip.shapes(ly.layer(36, 10)).insert(pya.DText(net, pya.DTrans(pya.DVector(px, IQ_PADY + 0.5))))
    iq_final[net] = R.path_length(pts) + abs(IQ_PADY - pl["lane"])
    print("  %-4s core tap (%7.2f,%7.2f) -> pad x%7.2f  lane %5.1f  len %8.3f um"
          % (net, tx, ty, px, pl["lane"], iq_final[net]))
err = max(iq_final.values()) - min(iq_final.values())
print("IQ matched: all four %.3f um, spread %.4f um" % (IQ_TARGET, err))
assert err < 1e-3, "I/Q length matching broke: spread %.4f um" % err

# --- D BLOCK, RUNG 1 (docs/d-block-plan.md) -------------------------------------------------
# The six west rows below (VSSA, VTUNE, VDDA, IBIAS, ISS west of the gap, CP_OUT) were rebuilt
# against the D pins: their BH routes reached die x-100 in this seat. The north rows keep their
# core coordinates, because the D seat equals the north pins' own move.
D_DX, D_DY = 100.0, 255.0        # seat A: die = core + (D_DX, D_DY)
D_CUTS = {}                      # via-array cut counts per D row, per level


def d_arrays(tag, levels, x1, y1, x2, y2):
    """Via arrays through the listed levels (m -> m+1) over one window, with a solid plate on
    every metal touched. A single via_stack is one cut per level; at the 0.28 mA/cut limit
    used for the PHASE C rail that is not enough for a power row."""
    for m in levels:
        D_CUTS["%s.v%d" % (tag, m)] = c_array(m, m + 1, x1, y1, x2, y2, plates=(m, m + 1))


# --- PHASE 8 (b): VSSA -- extend the GND ring west to the W18 pad ----------------------------
# CORE coords (die = core + D_DX, D_DY). D BLOCK: the ring's bottom strap is the start of the
# spur, and it is the SAME net -- the one intended same-layer touch in the allocation. M5 the
# whole way, 15 um (40 mohm/sq, the chip's entire ~26 mA ground returns here), dropping to M2
# only for the pad itself, because the pin rectangles are Metal2.
# The descent is at core x0 (die x92.5-107.5), NOT the ring leg's column: that column would
# pass over the IBIAS clamp, whose east edge is die x88.6. This keeps it 3.9 um clear.
# The pad landing is a BAR across the whole finger column, not a drop at the slot centre:
# W17 is 6 dvss fingers x 9.5 um spanning die y1.36-73.64, and the centre y37.500 sits in a
# 3.28 um GAP between fingers 3 and 4 (plan doc 3s). A centre drop touches nothing, DRC-clean
# and LVS-clean.
VSSA_Y   = -10.0        # core y of the ring bottom centreline (die 245)
VSSA_XC  = 0.0          # core x of the M5 descent (die 100)
VSSA_YP  = -217.5       # core y of the pad approach (die 37.5)
VSSA_XV  = -84.0        # core x of the plate's east edge (die 16)
R.vwire(chip, ly, 5, VSSA_YP, VSSA_Y, VSSA_XC, w=15.0)         # south from the ring strap
# One M2 PLATE from the array out to the die edge, covering the whole finger column; R.box,
# not R.hwire, because an hwire overruns half its width past each end, off the DIEAREA.
R.box(chip, ly, (36, 0), -D_DX, -253.64, VSSA_XV, -181.36)     # die x0-16, y1.36-73.64
R.box(chip, ly, R.METAL[5], -98.0, VSSA_YP - 7.5, VSSA_XC, VSSA_YP + 7.5)  # 15 um M5, west
d_arrays("VSSA", (2, 3, 4), -98.0, VSSA_YP - 7.5, VSSA_XV, VSSA_YP + 7.5)
chip.shapes(ly.layer(36, 10)).insert(pya.DText("VSSA", pya.DTrans(pya.DVector(-D_DX + 0.5, VSSA_YP))))
print("(b) VSSA: %.1f um M5 15 um wide, array %s, W17 plate die y1.36-73.64"
      % (abs(VSSA_Y - VSSA_YP) + abs(VSSA_XC + 98.0), [D_CUTS["VSSA.v%d" % m] for m in (2, 3, 4)]))

# --- PHASE 8 (c): VTUNE -- route (a), out of the core SOUTH and round through free die -------
# CORE coords. Plan doc 3n: 3m called this "boxed", which was true only while chip_top was
# 522 x 309. Seated, the DIV2<->vco gap (die x437.36-490, 52.6 um) is open all the way down and
# the die south of y178.5 and west of x175 is empty. The route crosses NOTHING but the GND ring
# on M5, and M3-vs-M5 has no spacing rule.
# The tap sits INSIDE the varactor comp ring, so it escapes by via UP at the gate pad, never
# laterally on M1 -- a lateral M1 escape shorts the ring to VSSA.
# The riser is held at die x2.25, NOT at the pad column: the west pin rectangles all sit at die
# x[0,1], so a riser run up the pad column would short VTUNE to IBIAS, ISS, VDDA and VSSA on
# the way past (plan doc 3o).
# D BLOCK: both long runs keep away from the ISS bus. The riser is 7.25 um from the ISS M5
# column, as far as x>=2 allows, and the lane is die y150, 40 um south of the ISS M5 lane: the
# planned y205 would have been 5 um from it for 345 um (1.19 fF extracted, against 0 at y150).
VT_TAP  = (358.68, 66.70)      # die (558.68, 266.70), M1
VT_YL, VT_XR, VT_YP = -105.0, -97.75, 182.5      # core: lane (die y150), riser (die x2.25), pad row
VT_PTS  = [VT_TAP, (265.0, 66.70), (265.0, VT_YL), (VT_XR, VT_YL), (VT_XR, VT_YP)]
R.via_stack(chip, ly, 1, 3, VT_TAP[0], VT_TAP[1])              # M1 -> M3 AT the gate pad
R.route_path(chip, ly, 3, VT_PTS, w=0.4)
R.via_stack(chip, ly, 2, 3, VT_XR, VT_YP)
R.box(chip, ly, (36, 0), -D_DX, 160.34, -82.0, 204.66)         # W21 finger-column plate
chip.shapes(ly.layer(36, 10)).insert(pya.DText("VTUNE", pya.DTrans(pya.DVector(-D_DX + 0.5, VT_YP))))
print("(c) VTUNE: %.2f um M3 0.4 um wide, riser die x2.05-2.45" % R.path_length(VT_PTS))

# --- PHASE 8 (d): VDDA on M4, IBIAS on M3 with an M4 hop -------------------------------------
# VDDA leaves its own M5 bus and goes west on M4, NOT M5: the GND ring's left segment is M5 at
# die x82.50-97.50 spanning the full height, so an M5 run west at die y454 would short VDDA to
# GND. Measured, not assumed (plan doc 3o).
# The VDDA M5 bus spans core x58.5-406.5. 3o said to tap it at core x56 -- which is 2.5 um WEST
# of the bus end, so the via landed on nothing and the whole VDDA haul extracted as a
# disconnected node (VDDA_uq0). The tap array stays inside the bus.
# D BLOCK: the riser is core x-54 (die x44.5-47.5), inboard of the pin column. It crosses the
# pd2nw footprints on M4 by design: those are VDDA's own clamp ties, the same as BH.
VDDA_XR = -54.0          # core x of the M4 riser (die 46)
VDDA_YP = -117.5         # core y of the pad row (die 137.5)
R.hwire(chip, ly, 4, VDDA_XR, 60.0, 199.0, w=3.0)              # west across the ring on M4
D_CUTS["VDDA.v4"] = c_array(4, 5, 58.7, 197.5, 61.5, 200.5)    # onto the M5 bus, was 1 cut
R.vwire(chip, ly, 4, VDDA_YP, 199.0, VDDA_XR, w=3.0)           # south to the pad row
# MSLOT.1 caps metal at 30 um wide without slotting, and it is measured in BOTH axes. A plate
# spanning the 72.28 um finger column AND reaching the riser would be 54 x 72.28 and violate.
# Plate stays 18 um wide and a 3 um feeder reaches the riser.
d_arrays("VDDA", (2, 3), VDDA_XR - 1.5, VDDA_YP - 1.5, VDDA_XR + 1.5, VDDA_YP + 1.5)
R.hwire(chip, ly, 2, -84.0, VDDA_XR, VDDA_YP, w=3.0)           # feeder, plate -> riser
R.box(chip, ly, (36, 0), -D_DX, -153.64, -82.0, -81.36)        # W18 finger-column plate, 18 um
chip.shapes(ly.layer(36, 10)).insert(pya.DText("VDDA", pya.DTrans(pya.DVector(-D_DX + 0.5, VDDA_YP))))
print("(d) VDDA: %.2f um M4 3 um wide, bus tap %d cuts, riser foot %s"
      % (60.0 - VDDA_XR + 199.0 - VDDA_YP, D_CUTS["VDDA.v4"], [D_CUTS["VDDA.v%d" % m] for m in (2, 3)]))

# IBIAS escapes on M3 at its OWN tap y (die 423.90): that line carries M2 x11, M1 x2, M4 x1,
# M5 x3 westward but NO M3, so an M3 escape crosses only other layers. The cleaner-looking
# die y450 line is NOT M3-clear -- layer-specific clearance decides, not total clutter.
# The escape must then cross the Q_N (die x198.58) and I_N (die x199.88) M3 risers: IBIAS's tap
# is east of them and its pad is west, so no re-route avoids it. M4 is clear at die x193-206,
# so it hops M3 -> M4 -> M3 across that span. Found by analysis/lane_conflicts.py BEFORE this
# metal existed, as two 0.40 x 0.40 um M3-on-M3 overlaps.
IB_TAP = (71.30, 223.90)       # die (271.30, 423.90), M2
R.via_stack(chip, ly, 2, 3, IB_TAP[0], IB_TAP[1])              # M2 pin -> M3 at the tap
R.hwire(chip, ly, 3, 4.0, IB_TAP[0], IB_TAP[1], w=0.4)         # M3 west to die x104
R.via_stack(chip, ly, 3, 4, 4.0, IB_TAP[1])
R.hwire(chip, ly, 4, -7.0, 4.0, IB_TAP[1], w=0.4)              # M4 hop over the two quad risers
R.via_stack(chip, ly, 3, 4, -7.0, IB_TAP[1])
# RUNG 3 CUT: this M3 used to run unbroken from the block tap to the pad riser. The secondary
# ESD ballast resistor goes IN SERIES in it, so the run is split into a TAP-side piece and a
# PAD-side piece and the gap (die x40.0-58.5, under esd_rpoly) is bridged through the resistor.
# Leaving it unbroken would short the ballast out. DRC-clean -- but NOT LVS-clean: TESTED
# 2026-08-25 by re-painting the bridge and re-running the gate. The resistor extracts as
# `Xesd_rpoly_0 IBIAS IBIAS VSSA` (both terminals on one node), the chip net count drops
# 20 -> 19, and netgen reports "Final result: Top level cell failed pin matching". So gate 4
# DOES see a shorted-out ballast. An earlier version of this comment claimed otherwise; it was
# wrong and is retracted. This is an ordinary visible defect, not a docs 8.8/8.9 blindness.
# RUNG 3 (IBIAS RELOCATION): THE SERIES CUT MOVED TO THE PAD END. It used to sit here, a gap
# at die x40.0-58.5 in this haul, because the clamp was up at y440-464 -- which left 141 um of
# 0.4 um M3 riser BETWEEN the pad and the ballast, carrying the full pre-ballast current. With
# the clamp relocated into the W20 pin band the ballast belongs between the PAD PLATE and the
# clamp, so this haul runs UNBROKEN from the block tap down to the riser bottom again.
#
# The break is now the ABSENCE of the old M2 feeder: the pad plate no longer touches the riser
# at all. Its only path to the core is through esd_rpoly and the clamp node, painted after the
# seat. Re-adding a feeder here would short the ballast out -- and gate 4 DOES catch that
# (tested 2026-08-25: resistor extracts with both terminals on IBIAS, net count 20 -> 19,
# "Top level cell failed pin matching").
# D BLOCK: the riser is core x-64 (die 36), not the plan's die 34: that column would run through
# the ISS D1 clamp-node array's M3 plate (die x30-34.2) and short IBIAS to ISS. Die 36 clears
# it by 1.6 um and still lands on the clamp-node stub. The plate runs down to die y212.75: the
# clamp's extra -10 um puts the resistor terminal below the pin band, and this plate is the
# only path from the pad into the ballast. It stays at die x<=18, 2 um clear of the clamp.
IB_XR = -64.0            # core x of the M3 riser (die 36)
IB_YP = -17.5            # core y of the pad row (die 237.5)
R.route_path(chip, ly, 3, [(-7.0, IB_TAP[1]), (IB_XR, IB_TAP[1]), (IB_XR, IB_YP)], w=0.4)
R.box(chip, ly, (36, 0), -D_DX, -42.25, -82.0, 4.66)           # W19 plate, die y212.75-259.66
chip.shapes(ly.layer(36, 10)).insert(pya.DText("IBIAS", pya.DTrans(pya.DVector(-D_DX + 0.5, IB_YP))))
print("(d) IBIAS: %.2f um M3 0.4 um wide, M4 hop x93-104 over the Q_N/I_N risers"
      % (IB_TAP[0] - 4.0 + 11.0 + (IB_XR * -1.0 - 7.0) + (IB_TAP[1] - IB_YP)))

# --- PHASE 8 (e): ISS -- the VCO TAIL RETURN, so a bus, not a signal thread ------------------
# ISS is the common source of the cross-coupled nfet pair (golden: XM1/XM4 "OUT_p OUT_n ISS
# GND"), i.e. the tail node, carrying 1.24-1.57 mA DC plus the 2f0 component -- NOT a bias
# reference. At 0.4 um the ~876 um BH haul would be 191 ohm and drop 300 mV. Built per Greg's
# option A: >=10 um M5. AS BUILT IN THE D BLOCK (2026-11-06): ~6.3 ohm, 9.9 mV at 1.57 mA, hand-
# calculated from the geometry at typical sheet resistance, counting the whole strap. M2 is
# 2.5 ohm of that. The BH plan's ~3.4 ohm, ~5 mV counted the 10 um M5 only.
#
#   section              at 1.57 mA        margin at 125 C (limit 0.67 mA/um, 0.28 mA/cut)
#   M2 strap, 3 um       0.523 mA/um       1.28x
#   M2 escape, 5 um      0.314 mA/um       2.1x
#   M4 / M5, 10 um       0.157 mA/um       4.3x
#   escape cuts, 64      24.5 uA/cut       11.4x
#   vco via1, 12 cuts    131 uA/cut        2.1x
#
# The ~876 pH of added tail inductance (a BH estimate) is recorded as a characterized
# limitation whose SIGN IS UNESTABLISHED -- there is no PSS/HB in the open flow.
# M4 wherever it must cross M5: the gap descent crosses the GND ring band, and the west run
# crosses VSSA's own M5 descent. VSSA goes left-and-down while ISS goes left-and-up, so on one
# layer they must cross exactly once; no spatial separation avoids it (plan doc 3q).
# The escape is 5.0 um centred core y61.8 (die 261.8), NOT 8.0 um centred on the strap. There
# is an OTHER-NET M2 rail 1.16 um below the strap -- die y258.69-258.97, x587.10-612.77 -- and
# an 8 um bus centred on the strap spans die y256.33-264.33, straight through it. That merged
# ISS into the chip ground: LVS went 21 nets -> 20 and netgen showed the layout's ISS net
# carrying PFD_lib/VSS, vco_v1/GND, ibias/VSS, DIV2/VSS and CP/VSS. DRC-clean, because a merge
# leaves no gap to space against. The 5 um bus sits between that rail (0.33 um clearance) and
# the next M2 north at die y266.12 (1.79 um), still overlaps the strap at y260.13-260.53, and
# at 0.314 mA/um is two decades inside the EM limit.
# EM WIDEN of the vco_v1 ISS strap, done at TOP LEVEL rather than by editing vco_v1.
# The strap is 0.40 um M2 carrying up to 1.57 mA = 3.93 mA/um, against a DRM 14.2
# unidirectional limit of 2.09 / 1.00 / 0.67 mA/um at 85 / 110 / 125 C -- over at every
# temperature. Painting M2 over it at chip level merges with it on the same layer and widens
# the same conductor, which is electrically identical to editing the cell but does NOT touch
# gds/vco_v1.gds, so vco_v1 keeps its sign-off and chip_top.drcbase needs no re-baseline.
# Window measured first: nearest other-net M2 is y258.97 below and y266.12 above, and there
# are ZERO via2 in the window; the 12 via1 at y260.20-260.46 are ISS's own and stay covered.
# 3.0 um -> 0.523 mA/um: 4.0x margin at 85 C, 1.91x at 110 C, 1.28x at 125 C.
R.box(chip, ly, (36, 0), 387.04, 59.9, 412.83, 62.9)           # die x587.04-612.83, 3.0 um
R.hwire(chip, ly, 2, 290.0, 387.04, 61.8, w=5.0)               # M2 escape west out of the vco
d_arrays("ISS.esc", (2, 3), 287.5, 59.3, 292.5, 64.3)         # M2 -> M4, was 1 cut per level
R.hwire(chip, ly, 4, 255.0, 290.0, 61.8, w=10.0)               # into the DIV2<->vco gap
R.vwire(chip, ly, 4, -60.0, 61.8, 255.0, w=10.0)               # descent -- M4 THROUGH the ring
d_arrays("ISS.gap", (4,), 250.0, -65.0, 260.0, -55.0)         # M4 descent -> M5 lane, was 1 cut
# R.hwire EXTENDS HALF ITS WIDTH past each endpoint. At w=10 that is 5 um, so an M5 lane
# nominally ending at VSSA's descent would reach into it and merge ISS into the whole ground
# ring: DRC-clean (a merge leaves no gap to space against), and in BH caught only by the LVS
# net count. The M5 ends are pulled back so the EXTENDED ends clear VSSA's descent (die
# x92.5-107.5) by 2.5 um on both sides, and M4 carries the 10 um bus across it. MT.2b wants
# 0.6 um to wide metal here (the descent is > 10 um in both axes); 0.5 um failed it.
# D BLOCK: the riser is die x9.7-19.7, WEST of the IBIAS clamp (die x20-88.6, y213-237.22).
# A 10 um M5 column cannot pass that band anywhere else: east of the clamp only 3.3 um remain
# before VSSA's descent. It clears the clamp by 0.30 um and stays inboard of the pin column.
ISS_XR = -85.3           # core x of the M5 riser (die 14.7)
ISS_YP = 82.5            # core y of the pad row and bus (die 337.5)
R.hwire(chip, ly, 5, 15.0, 255.0, -60.0, w=10.0)               # south lane, die y190-200
R.hwire(chip, ly, 4, -15.0, 15.0, -60.0, w=10.0)               # hop over VSSA's M5 descent
d_arrays("ISS.hopE", (4,), 10.0, -65.0, 20.0, -55.0)
d_arrays("ISS.hopW", (4,), -20.0, -65.0, -10.0, -55.0)
R.hwire(chip, ly, 5, ISS_XR, -15.0, -60.0, w=10.0)
R.vwire(chip, ly, 5, -60.0, ISS_YP, ISS_XR, w=10.0)            # riser, die x9.7-19.7
R.hwire(chip, ly, 5, ISS_XR, -34.0, ISS_YP, w=10.0)            # bus over both clamp nodes
R.box(chip, ly, (36, 0), -D_DX, 60.34, -82.0, 104.66)          # W20 finger-column plate
# SERIES CUT (2026-12-17, Bailey #211 IO.*): the plate used to drop onto this bus through an
# M2->M5 array at die x9.7-18 ("ISS.pad"). That array is GONE: the plate now reaches the bus only
# through the rung-3 ballast (esd_rpoly_iss), so the pad-side net is the plate plus one M2 run to
# the resistor terminal. The M5 bus still passes over the plate, on M5 only.
chip.shapes(ly.layer(36, 10)).insert(pya.DText("ISS", pya.DTrans(pya.DVector(-D_DX + 0.5, ISS_YP))))
print("(e) ISS: bus M2 5 / M4 10 / M5 10 um, cuts esc %s gap %s hop %s %s (plate via the ballast)"
      % ([D_CUTS["ISS.esc.v%d" % m] for m in (2, 3)], D_CUTS["ISS.gap.v4"], D_CUTS["ISS.hopE.v4"],
         D_CUTS["ISS.hopW.v4"]))

# --- PHASE 8 (f): VSSD, VDDD, REF_IN and the PU/PD ties -------------------------------------
# Built against the 13-PIN DEF (padframe/A01/project_defs_13pin/), whose slot map was verified
# first: VSSD N06, VDDD N07, REF_IN N08, and BRK_BEFORE_N06 reason additional_power_ground_set
# firing before VSSD's slot -- not VDDD's. All coordinates measured off that DEF.
# CORE coords throughout (die = core + 200).

# VSSD -- N06, die x531.36-603.64. Taken from the GND ring TOP segment (M5, die y472.5-487.5)
# directly beneath the pad. That ring top is where PFD.VSS already lands via route_chip's own
# gnd_tap(233,262,4,"up"), so this IS the digital VSS, reached by the shortest path; it is not
# a spur off the analog VSSA side of the ring. On-chip VSSA and VSSD are one node (shared
# p-substrate, no deep nwell); the padring break isolates the RAILS, so what VSSD buys is a
# local bond for the digital island's return, which is exactly what a short vertical gives.
R.via_stack(chip, ly, 4, 5, 267.5, 280.0)                      # onto the ring top, die (567.5,480)
R.vwire(chip, ly, 4, 280.0, 343.0, 267.5, w=3.0)               # M4 riser, die y535 -> 598
R.via_stack(chip, ly, 2, 4, 267.5, 343.0)
R.vwire(chip, ly, 2, 343.0, 348.0, 267.5, w=3.0)   # w=3 extends 1.5: top at y349.5, inside the bar
R.box(chip, ly, (36, 0), 231.36, 349.0, 303.64, 350.0)         # N06 finger-row bar, 72.28 x 1.0
# PIN TIE RESISTORS (organizer #143, Bailey's integration check: every DEF pin must be a port
# of .subckt chip_top). VSSD, REF_IN_PU and REF_IN_PD used to be wired STRAIGHT to a supply,
# so each was the same net as that supply and had to sit on 36/0 (a no-port label) to stop
# netgen reporting `Pins X and Y are shorted`. Each pin now reaches its supply through one short
# PDK metal resistor, so it stays its own net and its label goes back to 36/10 (port):
#   VSSD -rm2- VSSA     REF_IN_PU -rm2- VSSD     REF_IN_PD -rm2- VDDD
# Device: the PDK's `rm2` -- Metal2 under the Metal2 resistor marker 110/12. KLayout LVS
# (layers_definitions.lvs:388, res_extraction.lvs:197) extracts metal2 & metal2_res as
# resistor 'rm2' at 0.09 ohm/sq; magic reads MET2 & RESDEF (110/*) & MET2RES (110/12) as rm2
# (`device rsubcircuit rm2 ... l=r_length w=r_width`), so the one 110/12 box serves both and
# the rm5 tech patch is not involved. Golden: XR_TIE_* in chip_sch_gen.py, same W/L.
RES_M2 = (110, 12)
# VSSD -rm2- VSSA: W 3.0 x L 1.0 um (0.03 ohm) across the whole 3 um M2 landing, between the
# via2 pad at y343 (top y343.25) and the bar (y349). Same 3 um width as before, so the EM
# limit of this path is unchanged. Above it is VSSD (bar + pad), below it VSSA (riser, ring).
R.box(chip, ly, RES_M2, 266.0, 345.0, 269.0, 346.0)
chip.shapes(ly.layer(36, 10)).insert(pya.DText("VSSD", pya.DTrans(pya.DVector(267.5, 349.5))))

# VDDD -- N07, die x631.36-703.64, off the M5 VDDD bus (die x249-442, y382-394).
# Tapped at die x408, INSIDE the bus -- 3o's "tap at x256" for VDDA was 2.5 um outside its bus
# and produced a floating node, so every bus tap here is measured against the bus extent.
# The rise column die x408 is the ibias(<=381.76) / CP(>=410) gap and carries NO M4 (measured).
# The east lane at die y505 must cross VSSD's M4 riser at die x567.5 -- same layer, different
# net -- so it hops to M5 for 30 um. M5 is free there, above the ring top at die y487.5.
# PHASE C: single via stack removed -- replaced by the rail_bus_v4 array.
R.vwire(chip, ly, 4, 188.0, 305.0, 208.0, w=3.0)               # M4 riser, die y388 -> 505
R.hwire(chip, ly, 4, 208.0, 260.0, 305.0, w=3.0)
# PHASE C: single via stack removed -- replaced by the rail_jw_v4 array.
R.hwire(chip, ly, 5, 260.0, 275.0, 305.0, w=3.0)               # M5 hop over VSSD's M4 riser
# PHASE C: single via stack removed -- replaced by the rail_je_v4 array.
R.hwire(chip, ly, 4, 275.0, 367.0, 305.0, w=3.0)
R.vwire(chip, ly, 4, 305.0, 347.0, 367.0, w=3.0)               # M4 riser, die x667
# PHASE C -- the rail.
# The two VERTICAL legs cannot take a parallel M5 strap: ANY vertical M5 between the VDDD bus
# (y182-194) and the y305 lane has to cross VDDA's M5 bus (y197.5-200.5, x60-405) AND the GND
# ring top (y272.5-287.5), both same-layer different-net. Measured, not assumed. So the legs
# get M4 width instead, out to the nearest measured neighbour:
#   x208 leg: next M4 east is x218.48 (y198-232.6)  -> widen 3.00 -> 11.50 um, 1.99 mA/um
#   x367 leg: nothing on M4 east of x368.5          -> widen 3.00 -> 11.50 um, 1.99 mA/um
# The M4 at y182.7-184.2 crossing x196-224 is another net, so the x208 plate starts at y185.
R.box(chip, ly, R.METAL[4], 206.5, 185.0, 218.0, 306.5)
R.box(chip, ly, R.METAL[4], 365.5, 303.5, 377.0, 348.5)
# The HORIZONTAL y305 lane is the one place M5 is free -- measured: the only M5 in
# core x[200,375] y[293,317] is route_chip's own 18 um jumper. A 12 um strap in parallel with
# the 3 um M4, spanning the whole lane, so the VSSD-riser gap at core x267.5 (die x567.5) is
# bridged on M5 exactly as the original jumper did and stays clear of M4 and via4.
R.box(chip, ly, R.METAL[5], 206.5, 299.0, 377.0, 311.0)
C_CUTS["rail_bus_v4"] = c_array(4, 5, 206.9, 185.4, 217.6, 193.6)   # onto the M5 bus
C_CUTS["rail_w_v4"] = c_array(4, 5, 206.9, 299.4, 217.6, 306.1)     # strap west end
# The x367 leg CAN carry M5 -- measured: no M5 at all in core x[350,400] y[300,352]. So the
# strap simply continues up it to the pad-descent plate, and the leg becomes M4 || M5.
R.box(chip, ly, R.METAL[5], 365.5, 299.0, 377.0, 348.0)
C_CUTS["rail_e_v4"] = c_array(4, 5, 366.0, 304.0, 376.6, 347.6, px=1.26, py=1.26)
# The x208 leg cannot be strapped end to end, but it CAN be strapped between the two things
# that block it: VDDA's M5 bus tops out at y200.5 and the GND ring top starts at y272.5, and
# the 71 um in between is measured free of M5 at this x (the nearest M5 is x>=227). That
# shorts out 71 um of the 117 um leg with 11.5 um of M5 at 40 mOhm/sq.
R.box(chip, ly, R.METAL[5], 206.5, 201.5, 218.0, 271.5)
C_CUTS["rail_n_v4"] = c_array(4, 5, 206.9, 201.9, 217.6, 205.6)     # south end of that strip
C_CUTS["rail_s_v4"] = c_array(4, 5, 206.9, 267.4, 217.6, 271.1)     # north end of that strip
# The rail M4 either side of the jumper is only the 3 um hwire (y303.5-306.5), so these
# arrays stay inside that band and spread ALONG the rail rather than stacking tall --
# which is also what makes the M4 and the M5 strap conduct in parallel over the whole
# span instead of only at the ends. The x261.2..280.0 gap keeps core x267.5 clear.
C_CUTS["rail_jw_v4"] = c_array(4, 5, 220.0, 303.9, 261.2, 306.1, px=1.26)
C_CUTS["rail_je_v4"] = c_array(4, 5, 280.0, 303.9, 364.0, 306.1, px=1.26)
# PHASE C: single via stack removed -- replaced by the pad_v2/pad_v3 array.
R.vwire(chip, ly, 2, 347.0, 348.0, 367.0, w=3.0)   # ditto
R.box(chip, ly, (36, 0), 331.36, 349.0, 403.64, 350.0)         # N07 finger-row bar
# PHASE C: the descent was ONE via2 + ONE via3 at (367,347) -- 22.9 mA/cut, 206 mV of the
# 706 mV total. Drop the whole 72.28 um finger-row bar instead: M2 is extended DOWN from the
# bar to y344 (the nearest other-net M2 is the REF_IN_PD tie at y339.5-340.5), and M3/M4
# plates are painted under it, the M4 merging with the existing 3 um riser. Measured clear:
# the only other geometry in core x[320,415] y[330,352] is that riser and the PD tie.
R.box(chip, ly, (36, 0), 331.36, 344.0, 403.64, 350.0)         # M2 collector under the bar
R.box(chip, ly, R.METAL[3], 331.36, 344.0, 403.64, 349.0)
R.box(chip, ly, R.METAL[4], 331.36, 344.0, 403.64, 349.0)
C_CUTS["pad_v2"] = c_array(2, 3, 331.36, 345.40, 403.64, 348.20, px=1.26)
C_CUTS["pad_v3"] = c_array(3, 4, 331.36, 345.40, 403.64, 348.20, px=1.26)
chip.shapes(ly.layer(36, 10)).insert(pya.DText("VDDD", pya.DTrans(pya.DVector(367.0, 349.5))))

# REF_IN -- N08 in_c. THREE separate pins in one slot, ONE 0.38 um finger each, no row to bar
# across (plan doc 3s): Y die x733.76-734.14, PD x794.29-794.67, PU x798.655-799.035. Each is
# landed on its OWN measured finger; a 0.4 um wire centred 0.2 um off misses entirely while
# looking perfectly routed.
# Y comes from PFD.REF, die (410.28,457.60) on M3, which sits on PFD's west edge (x410), so it
# escapes WEST into the ibias/PFD gap rather than crossing the block.
R.hwire(chip, ly, 3, 205.0, 210.28, 257.6, w=0.4)              # escape west out of PFD
# ANTENNA JUMPER (organizer #143, KLayout ANT.16_ii_ANT.4). Drawn as one M3 run, all ~320 um of
# this route hung on the dffrnq CLK gate (0.6755 um2, no diode) while M3 was being etched:
# ratio 560 against a limit of 400. The riser therefore hops to M4 just above the corner, so
# only the M3 south of the hop is on the gate until M4 exists. Two via3 cuts per end.
# Measured clear: no other via3 within 2 um, and the nearest M4 is the VDDD leg plate at core
# x206.5, 1.27 um from the landing plates (M4.2b needs 0.30).
R.vwire(chip, ly, 3, 257.6, 259.5, 205.0, w=0.4)               # gate side, die y512.6 -> 514.5
c_array(3, 4, 204.77, 259.00, 205.23, 260.09, plates=(3, 4))   # up to M4, die y514.00-515.09
R.vwire(chip, ly, 4, 259.5, 266.5, 205.0, w=0.4)               # M4 over the M3 gap
c_array(3, 4, 204.77, 265.91, 205.23, 267.00, plates=(3, 4))   # back to M3, die y520.91-522.00
R.vwire(chip, ly, 3, 266.5, 305.0, 205.0, w=0.4)               # north, crossing the ring on M3
R.hwire(chip, ly, 3, 205.0, 434.0, 305.0, w=0.4)               # east at die y505 (measured clear)
R.vwire(chip, ly, 3, 305.0, 348.5, 434.0, w=0.4)
R.via_stack(chip, ly, 2, 3, 434.0, 348.5)
# The box must reach DOWN to the via2 M2 pad (die y548.25-548.75), not start at the finger
# edge: at y349.0 (die 549.0) it cleared the pad by 0.25 um and REF_IN extracted as two
# disconnected labels (REF_IN + REF_IN_uq0). Same landing-miss family as VSSA_uq0/VDDA_uq0.
R.box(chip, ly, (36, 0), 433.5, 348.3, 434.4, 350.0)           # lands ON the Y finger
chip.shapes(ly.layer(36, 10)).insert(pya.DText("REF_IN", pya.DTrans(pya.DVector(433.95, 349.5))))

# PU/PD: decided 2026-08-21 and confirmed against the PDK truth table -- PU=0, PD=1 = weak
# pull-down, so REF_IN parks at a clean logic 0 when the bench clock is disconnected. Both
# terminals MUST be driven; a floating CMOS control gate is not acceptable.
#   PD -> VDDD   PU -> VSSD (the DIGITAL island's ground, NOT VSSA)
# Both ties run on M2 so they cross REF_IN's M3 riser and each other's risers on other layers.
R.box(chip, ly, (36, 0), 494.0, 349.0, 494.96, 350.0)          # lands ON the PD finger
R.vwire(chip, ly, 2, 340.0, 349.0, 494.48, w=1.0)
R.hwire(chip, ly, 2, 367.0, 494.48, 340.0, w=1.0)              # west to VDDD's riser
R.via_stack(chip, ly, 2, 4, 367.0, 340.0)                      # joins VDDD
# REF_IN_PD -rm2- VDDD: W 1.0 x L 1.0 um (0.09 ohm) across the PD drop, y345-346. Above it is
# REF_IN_PD (finger), below it VDDD (the y340 tie). Label back on 36/10 (see PIN TIE above).
R.box(chip, ly, RES_M2, 493.98, 345.0, 494.98, 346.0)
chip.shapes(ly.layer(36, 10)).insert(pya.DText("REF_IN_PD", pya.DTrans(pya.DVector(494.48, 349.5))))

R.box(chip, ly, (36, 0), 498.4, 349.0, 499.3, 350.0)           # lands ON the PU finger
R.vwire(chip, ly, 2, 328.0, 349.0, 498.845, w=1.0)
# The tie must land on VSSD's PIN side of the VSSD-VSSA resistor, not on the riser (VSSA), so it
# no longer drops onto the M4 riser at x267.5: it turns north at x300 and joins the N06 bar
# (x231.36-303.64) from below. Measured clear: no other M2 in core x[299,301] y[327,349].
R.hwire(chip, ly, 2, 300.0, 498.845, 328.0, w=1.0)             # west, under the pad row
R.vwire(chip, ly, 2, 328.0, 349.0, 300.0, w=1.0)               # north into the VSSD bar
# REF_IN_PU -rm2- VSSD: W 1.0 x L 1.0 um (0.09 ohm) across the PU drop, y345-346.
R.box(chip, ly, RES_M2, 498.345, 345.0, 499.345, 346.0)
chip.shapes(ly.layer(36, 10)).insert(pya.DText("REF_IN_PU", pya.DTrans(pya.DVector(498.845, 349.5))))
print("(f) VSSD/VDDD/REF_IN + PU-rm2->VSSD-rm2->VSSA, PD-rm2->VDDD landed on the DEF fingers")

print("   PHASE C via inventory (pitch %.2f um; DRM V*.2b array space 0.36):" % C_PITCH)
for _k in sorted(C_CUTS):
    print("      %-14s %5d cut(s)" % (_k, C_CUTS[_k]))
print("      %-14s %5d cut(s)  TOTAL (was 4 single cuts + a 40-finger comb)"
      % ("all PHASE C", sum(C_CUTS.values())))

# --- LU.4a: second N-tap for CP_v1's PMOS well (fab DRC, chip 06) --------------------------
# CP_v1's nwell, die (310,479.81)-(383.5,486.21), had ONE N-tap at die x363.52-363.88, and its
# PMOS COMP starts at die x311.87: 51.6 um from the tap against a 50 um limit. A copy of that
# tap goes just west of the well, in a 3 um nwell extension that merges with it, and an M1
# strap ties it to the PMOS's west source finger (die x311.935-312.165), which is CP's VDD --
# the same net as the existing tap. Worst PCOMP-to-tap distance is then ~28 um.
# Measured clear: nothing on COMP, nwell, Nplus, contact or M1 in die x[304,310] here. The only
# chip-level shapes are REF_IN's M2-M4 via stack at die x304.75-305.3 and its M2 at y483,
# neither on a layer this tap uses. Same COMP/Nplus/contact/M1 geometry as the existing tap.
# CORE coords (die - (100,255)).
R.box(chip, ly, (21, 0), 207.00, 224.81, 210.00, 231.21)       # nwell extension, abuts the well
R.box(chip, ly, (22, 0), 208.32, 225.26, 208.68, 230.76)       # N-tap COMP, 0.36 x 5.5
R.box(chip, ly, (32, 0), 208.29, 225.23, 208.71, 230.79)       # Nplus, 0.03 over COMP
for _k in range(11):                                           # contacts, 0.47 pitch
    _y = 225.55 + 0.47 * _k
    R.box(chip, ly, (33, 0), 208.39, _y, 208.61, _y + 0.22)
R.box(chip, ly, R.METAL[1], 208.31, 225.295, 208.69, 230.76)   # M1 over the tap
R.box(chip, ly, R.METAL[1], 208.31, 225.90, 212.165, 226.40)   # M1 strap -> CP VDD source finger
print("LU.4a: CP_v1 PMOS-well N-tap #2 at die x308.32-308.68, strapped to CP VDD on M1")

# --- PHASE 8 (g): CP_OUT to W22 (it was N01 in BH) --------------------------------------------
# The last declared pin. Found MISSING by analysis/landing_check.py: CP_OUT was declared in
# info.yaml as pin 6 / slot N01 and had NO metal, which a port count can never catch because an
# unrouted net has no label to be missing from a list.
# Route derived on the SEATED frame, not from 3g. Layer per segment is forced by what is already
# built: BOTH M3 and M4 are taken at die y505 -- REF_IN's M3 lane (x405-734) and VDDD's M4 lane
# (x408-667) -- so the haul goes WEST of x405 before it rises. It leaves M4 at die y460 because
# the M4 horizontals at y470.7-472.3, x445-485 are gnd_tap's escape to the ring, and it crosses
# y495 on M2 because Q_P's riser (x400) and REF_IN's riser (x405) both sit on M3 there.
# (Those die coordinates are the BH seat.) D BLOCK: the same route as far as the y330 lane; the
# lane then runs on past the old N01 column to die x10 and drops onto the new W22 plate.
CPO_X = 272.25          # die 472.25 -- the tap's own 0.6 um M4 stub, die y406.20-424.62
CPO_XR, CPO_YP = -90.0, 282.5     # core: west riser (die x10), pad row (die y537.5)
R.vwire(chip, ly, 4, 215.41, 260.0, CPO_X, w=0.6)              # up the block's own stub
R.via_stack(chip, ly, 3, 4, CPO_X, 260.0)
R.vwire(chip, ly, 3, 260.0, 295.0, CPO_X, w=0.4)               # above the M3 horizontal
R.via_stack(chip, ly, 2, 3, CPO_X, 295.0)
R.hwire(chip, ly, 2, 192.0, CPO_X, 295.0, w=0.4)               # M2 west across the two risers
R.via_stack(chip, ly, 2, 3, 192.0, 295.0)
R.vwire(chip, ly, 3, 295.0, 330.0, 192.0, w=0.4)               # between the quad lanes
R.hwire(chip, ly, 3, CPO_XR, 192.0, 330.0, w=0.4)              # die y585, above every quad lane
R.vwire(chip, ly, 3, CPO_YP, 330.0, CPO_XR, w=0.4)             # south to the pad row
# SERIES CUT (2026-12-17, Bailey #211 IO.*): no via onto the plate here any more. The riser
# carries on south to the rung-3 clamp node, and the plate reaches it only through esd_rpoly.
R.box(chip, ly, (36, 0), -D_DX, 260.34, -82.0, 304.66)         # W22 finger-column plate
chip.shapes(ly.layer(36, 10)).insert(pya.DText("CP_OUT", pya.DTrans(pya.DVector(-D_DX + 0.5, CPO_YP))))
print("(g) CP_OUT: %.2f um to W22 (die y515.34-559.66), M3 0.4 um wide"
      % (44.59 + 35.0 + 80.25 + 35.0 + (192.0 - CPO_XR) + (330.0 - CPO_YP)))

# --- PHASE 8 FRAME: seat the core in the padframe DIEAREA and draw the 0/0 boundary AT it ---
# Bailey, 2026-08-21: "the width and the height should be the exact size of the block size
# specified for the pad frame blocks." A01_BH.def (padframe/A01/project_defs/BH/) says
#   DIEAREA ( 0 0 ) ( 222000 110000 ) ;   UNITS DISTANCE MICRONS 200 ;
# = 1110.000 x 550.000 um. This layout is also 200 dbu/um (master.dbu = 0.005 in
# chip_merge.py), so seating the core in the die frame is a PURE TRANSLATION -- no scaling.
#
# The 0/0 boundary REPLACES the old core-extent rectangle; the two do not coexist. There is
# exactly one 0/0 shape in the deliverable and it IS the DIEAREA. (The old rectangle tracked
# chip.dbbox(), i.e. the metal extent -25,-21.5 .. 497,287.5 = 522 x 309 -- chip_top's
# STANDALONE die outline, which the padframe supersedes.)
#
# Everything above is written in the CORE frame; this final step shifts the whole cell into
# the die frame. Doing it here rather than offsetting chip_merge.py's BLOCKS table keeps every
# routing coordinate above unchanged, and keeps check_placement.py's core-frame comparison
# (chip_merge BLOCKS vs chip_top.tcl getcell boxes) valid without a re-baseline -- the
# block-relative placement does not move, only the whole core does.
# D BLOCK: the padframe moved. A01_D.def says DIEAREA ( 0 0 ) ( 121000 121000 ) at 200 dbu/um.
DX, DY = 100.0, 255.0            # seat A, docs/d-block-plan.md (BH was 200, 200)
DIE_W, DIE_H = 605.0, 605.0      # A01_D DIEAREA, exact

core = chip.dbbox()
# The core frame reaches negative x (the GND ring sits at -17.5); the die frame never does.
# If this is already non-negative the cell has been seated once -- running route_chip.py twice
# would double-shift it and silently move every block 200 um.
if core.left >= 0.0:
    raise SystemExit("route_chip: chip_top already looks seated in the DIE frame (bbox LL "
                     "x=%.2f >= 0). Re-run chip_merge.py first; routing twice double-shifts."
                     % core.left)
chip.transform(pya.DTrans(DX, DY))
ly.clear_layer(ly.layer(0, 0))   # exactly one boundary, whatever was there before
chip.shapes(ly.layer(0, 0)).insert(pya.DBox(0.0, 0.0, DIE_W, DIE_H))

seated = chip.dbbox()
print("core frame  : (%.2f,%.2f)-(%.2f,%.2f)  %.1f x %.1f um"
      % (core.left, core.bottom, core.right, core.top, core.width(), core.height()))
print("seated at dx=%.1f dy=%.1f -> core occupies (%.2f,%.2f)-(%.2f,%.2f)"
      % (DX, DY, core.left + DX, core.bottom + DY, core.right + DX, core.top + DY))
print("die boundary (0/0): (0.00,0.00)-(%.2f,%.2f)  %.1f x %.1f um  [= A01_D DIEAREA]"
      % (DIE_W, DIE_H, DIE_W, DIE_H))
print("DIEAREA_dbu=(0,0)-(%d,%d)" % (round(DIE_W / ly.dbu), round(DIE_H / ly.dbu)))
assert abs(seated.left) < 1e-9 and abs(seated.bottom) < 1e-9, seated
assert abs(seated.width() - DIE_W) < 1e-9 and abs(seated.height() - DIE_H) < 1e-9, seated

# --- DENSITY KEEP-OUT MARKERS (die frame, painted AFTER the seat) -------------------------
# Fill has not been inserted yet -- by us or by the organizer -- and whoever inserts it will
# drop dummy metal on the spiral and the varactor array unless these markers are present.
# Supplied unconditionally: they are ours to supply either way.
#
# WHICH LAYER STOPS WHAT. Read out of the PDK's own fill generators, which are the authority
# on what actually gets dropped (drc/filler_generation/*.rb), and cross-checked against the
# DRC rules, which agree exactly:
#
#   marker            dummy COMP        dummy POLY2       dummy METAL
#   NDMY   111/5      3.5 um DCF.11a    29.7 um DPF.11    -- NONE --
#   PMNDMY 152/5      -- none --        8 um DPF.19       6.0 um DM1.8-DM5.8
#   IND_MK 151/5      3.0 um DCF.12     3.0 um DPF.14     -- NONE --
#
# NDMY DOES NOT STOP METAL FILL. fill_metal.rb subtracts PMNDMY, MTPMK, OTP_MK, the fuse
# layers and the scribe ring; NDMY and IND_MK appear nowhere in it. PMNDMY is the metal
# keep-out. NDMY and IND_MK are the COMP/poly2 keep-outs.
#
# NO TILING IS NEEDED. DE.3's 15,000 um2 area cap and DE.4's 20 um merge distance bind
# `ndmy` ONLY (dummy_exclude.drc). PMNDMY and IND_MK carry neither, so the 15,288 um2 spiral
# is ONE rectangle on each. The only NDMY here is the varactor rect at 2,545.9 um2 -- 17% of
# the cap -- and it is the sole NDMY polygon in the design, so DE.4 has no pair to check.
# NDMY is deliberately kept OFF the spiral: covering it would force a tiling with a 20 um
# unprotected gap straight across the coil, to buy only a wider poly2 halo outside it.
#
# COORDINATES ARE MEASURED off gds/chip_top.gds (each instance's cell bbox in the die frame),
# not taken from a plan doc. The recorded plan figures were rounded, and the spiral's would
# have UNDER-covered the coil by 0.020 um at its bottom edge.
NDMY, PMNDMY, IND_MK = (111, 5), (152, 5), (151, 5)

# Measured at the BH seat (200, 200); both are core-owned, so they move with the seat.
SPIRAL = pya.DBox(490.000, 295.480, 672.000, 379.480).moved(DX - 200.0, DY - 200.0)   # vco_v1/vco_inductor_v2, 182.000 x 84.000
VARACT = pya.DBox(576.630, 200.010, 623.370, 254.480).moved(DX - 200.0, DY - 200.0)   # vco_v1/vco_varactors,    46.740 x 54.470

for _name, _box, _layers in [
    ("spiral",    SPIRAL, [PMNDMY, IND_MK]),   # metal fill; comp/poly2 fill (eddy loss -> Q)
    ("varactors", VARACT, [PMNDMY, NDMY]),     # metal fill; comp/poly2 fill (tuning match)
]:
    # geom.drc runs ongrid(0.005) on all three layers -- assert rather than hope.
    for _v in (_box.left, _box.bottom, _box.right, _box.top):
        assert abs(round(_v / ly.dbu) * ly.dbu - _v) < 1e-9, ("off-grid marker edge", _name, _v)
    # DE.2: minimum NDMY or PMNDMY size (x or y) is 0.8 um.
    assert min(_box.width(), _box.height()) >= 0.8, ("DE.2 min size", _name)
    for _lay, _dt in _layers:
        chip.shapes(ly.layer(_lay, _dt)).insert(_box)
    print("keep-out %-10s (%.3f,%.3f)-(%.3f,%.3f)  %.3f x %.3f um  %.1f um2  -> %s"
          % (_name, _box.left, _box.bottom, _box.right, _box.top, _box.width(), _box.height(),
             _box.width() * _box.height(), " ".join("%d/%d" % _l for _l in _layers)))

# DE.3 is an NDMY-only area cap; assert the one NDMY shape stays clear of it.
assert VARACT.width() * VARACT.height() < 15000.0, "DE.3: NDMY area cap"


# =========================================================================================
# RUNG 3 (B2): SECONDARY ESD -- IBIAS, ISS and CP_OUT. Die frame, painted AFTER the seat.
# =========================================================================================
# TOPOLOGY IS THE ORGANIZERS', NOT THE PLAN OF RECORD'S. examples/pads_simulation/symbols/
# io_secondary_3p3/io_secondary_3p3.sch puts BOTH clamp diodes on `to_gate` -- the CORE side
# of the ballast resistor -- not the pad side. That is correct for a SECONDARY network: the
# PRIMARY already exists inside the pad cell (gf180mcu_fd_io__asig_5p0 carries D2/D3,
# diode_*_06v0 m=4 pj=106e-6) and clamps to DVDD/DVSS, the PADRING rails. Our job is to bound
# the CORE-side node against VDDA/VSSA, which the primary structurally cannot do.
#
# ORDER ALONG THE NET: pad -> R -> clamp node -> block tap, on all three pins (2026-12-17).
# Bailey #211 (chip-06 fab DRC, IO.* rules): a device must not hang directly on a pad net, so
# ISS (which had no R) and CP_OUT (which had no clamp at all) now carry the same network as
# IBIAS, and the pad-side net touches ONLY the resistor's terminal.
#
# WHY THE VSSA STRAP EXISTS. The gencell guard ring is metallised but has NO PORT -- the cell
# extracts with ZERO ports and its anode is emitted as `substrate`, because magic globalises
# the p-substrate to $SUB. LVS reports `match uniquely` with or without any ground metal:
# gate 4 is STRUCTURALLY BLIND here (docs/verification.md 8.9). Measured, the return was
# 96.47 um (IBIAS) / 49.85 um (ISS) of bare bulk silicon at 3250 ohm/sq -- of order 12.5 kohm
# and 6.5 kohm. The 10 um straps replace that with ~2-4 ohm.
for _n in ("esd_pd2nw", "esd_nd2ps", "esd_rpoly", "esd_rpoly_iss"):
    _src = pya.Layout(); _src.read(os.path.join(REPO, "gds", "%s.gds" % _n))
    ly.create_cell(_n).copy_tree(_src.cell(_n))
# EXACTLY ONE PR_bndry (Bailey, 2026-11-30 checklist). The two diode cells come out of
# esd_cells.tcl (magic gencells) each carrying a 0/0 box at (0.01,0.01)-(10.99,10.99), which
# put 4 extra PR_bndry shapes in the flattened chip under the die boundary this script draws.
# Strip them here, not in gds/esd_*.gds, so those stay the verbatim gencell output. Each cell's
# bbox is unchanged by this (measured; the guard ring sets it), so ESD_PLACE below is unaffected.
for _n in ("esd_pd2nw", "esd_nd2ps"):
    ly.cell(_n).shapes(ly.layer(0, 0)).clear()

EM1, EVIA1, EM2 = (34, 0), (35, 0), (36, 0)
VIA1_SZ  = 0.26     # V1.1: via1 size is min AND max 0.26 um -- a fixed size, not a floor
M1_SPACE = 0.23     # M1.2a

# ---- VIA1 ARRAY (2026-08-29) ------------------------------------------------------------
# READ OUT OF THE DECK, NOT ASSUMED -- libs.tech/klayout/tech/drc/rule_decks/via1.drc:
#   V1.2a  via1.space(0.26.um, euclidian)                       -- min spacing 0.26
#   V1.2b  selected_via1.space(0.36.um, projecting >= 0.26.um)  -- 0.36 inside an ARRAY,
#          where "array" = a group that merges under sized(+-0.2) (any spacing < 0.40), has
#          a merged bbox min side >= 0.26*3 + 3*0.36 = 1.86 um, AND holds >= 16 cuts.
# A 9x9 plate grid is all three, so the naive 0.52 pitch (0.26 + 0.26) FIRES V1.2b. The
# floor is 0.62; 0.63 is used because it costs ZERO cuts (9 fit either way) and leaves 2 dbu
# of margin on a rule family this design had never stressed before this change.
#
# A SINGLE ROW escapes V1.2b -- with_bbox_min sees 0.26 um, under the 1.86 threshold -- so
# the ring arms could legally run at 0.52 and gain 5 cuts/arm. DELIBERATELY NOT TAKEN (Greg,
# 2026-08-29): it is rule-lawyering the deck's grouping semantics and breaks silently if a
# deck update changes how with_bbox_min merges. One uniform pitch keeps the assert honest.
VIA1_PITCH = 0.63   # 0.26 cut + 0.37 space; 126 dbu, exact on the 0.005 um grid
# Enclosure. V1.3a (metal1 overlap >= 0) and V1.4a (metal2 overlap >= 0.01) alone would allow
# ~0, but V1.3d and V1.4c impose a 0.06 um ADJACENT-EDGE condition on any via enclosed by
# < 0.04 um on one side. Staying >= 0.04 everywhere sidesteps both; 0.10 is 2.5x that and
# absorbs the half-dbu a centring snap can move a row.
VIA1_ENC     = 0.10
VIA1_ENC_MIN = 0.04   # what V1.3d / V1.4c actually key on -- asserted against, never drawn to
# Which pins have had the array applied. Rung 3 lands ONE PIN PER COMMIT with a full gate on
# each, so this tuple grows by one entry per commit rather than the whole clamp set moving at
# once (Greg, 2026-08-29). A pin not listed keeps the original single-cut geometry EXACTLY.
ESD_VIA_ARRAY = ("IBIAS", "ISS", "CP_OUT")


def _snap(v):
    return round(v / ly.dbu) * ly.dbu


def via1_grid(x0, y0, x1, y1, tag):
    """Fill an ALREADY-ENCLOSURE-REDUCED window with a centred via1 array at VIA1_PITCH.

    The caller passes the window it MEASURED -- M1 and M2 intersected, minus VIA1_ENC on
    every side -- so every cut placed here is enclosure-correct by construction rather than
    by a number in a comment. Counting is integer dbu: a float floor() on a 0.63 pitch lands
    one cut short about half the time, and the array comes out silently smaller, not wrong.

    Returns (ncols, nrows, [centres])."""
    sz = int(round(VIA1_SZ / ly.dbu))
    pt = int(round(VIA1_PITCH / ly.dbu))
    n, first = [], []
    for lo, hi in ((x0, x1), (y0, y1)):
        span = int(round((hi - lo) / ly.dbu))
        assert span >= sz, ("ESD %s: via1 window %.4f um cannot hold one %.2f um cut"
                            % (tag, hi - lo, VIA1_SZ))
        k = (span - sz) // pt + 1
        n.append(k)
        first.append(_snap(lo + (span - (sz + (k - 1) * pt)) * ly.dbu / 2.0 + VIA1_SZ / 2.0))
    nx, ny = n
    if nx > 1 or ny > 1:
        assert VIA1_PITCH - VIA1_SZ >= 0.36 - 1e-9, (
            "ESD %s: pitch %.3f gives %.3f um spacing, under V1.2b's 0.36"
            % (tag, VIA1_PITCH, VIA1_PITCH - VIA1_SZ))
    cuts = []
    for i in range(nx):
        for j in range(ny):
            vx, vy = first[0] + i * VIA1_PITCH, first[1] + j * VIA1_PITCH
            # Re-assert AFTER the centring snap. The snap can move a row half a dbu, and a
            # window that fitted BEFORE the snap is not proof it fits after.
            assert (x0 - 1e-9 <= vx - VIA1_SZ / 2 and vx + VIA1_SZ / 2 <= x1 + 1e-9
                    and y0 - 1e-9 <= vy - VIA1_SZ / 2 and vy + VIA1_SZ / 2 <= y1 + 1e-9), (
                "ESD %s: cut (%.4f,%.4f) escapes its enclosure window (%.4f,%.4f)-(%.4f,%.4f)"
                % (tag, vx, vy, x0, y0, x1, y1))
            R.box(chip, ly, EVIA1, vx - VIA1_SZ / 2, vy - VIA1_SZ / 2,
                                   vx + VIA1_SZ / 2, vy + VIA1_SZ / 2)
            cuts.append((vx, vy))
    return nx, ny, cuts

def _rings_plates(cellname):
    c = ly.cell(cellname)
    r = pya.Region(c.begin_shapes_rec(ly.layer(*EM1))); r.merge()
    rings  = sorted([p for p in r.each_merged() if p.holes() > 0], key=lambda q: q.bbox().width())
    plates = [p for p in r.each_merged() if p.holes() == 0]
    return rings, plates

def _outer(p):
    b = p.bbox().to_dtype(ly.dbu)
    return max(abs(b.left), abs(b.right), abs(b.bottom), abs(b.top))

def _inner(p):
    best = 0.0
    for h in range(p.holes()):
        for pt in p.each_point_hole(h):
            best = max(best, abs(pt.x * ly.dbu), abs(pt.y * ly.dbu))
    return best

def esd_tabs(cellname, cx, cy, ring_idx, tab_out, dirs, tag,
             array=False, half=0.6, m2ri=None, m2ro=None):
    """Outward M1 widening tabs on a gencell tie ring, + via1 up to M2.

    The gencell ring arms are 0.25 um. V1.1 fixes via1 at 0.26 um, so a via CANNOT be
    covered by the ring as generated -- no enclosure rule rescues a via wider than its
    metal. Same-layer M1 paint MERGES with the ring and widens the same conductor (the
    technique already used for the ISS EM widen). Widening goes OUTWARD: inward is blocked
    by the diode plate, and bridging that gap would short the diode to its own guard.
    """
    rings, plates = _rings_plates(cellname)
    ring = rings[ring_idx]
    r_out, r_in = _outer(ring), _inner(ring)
    tab_far = r_out + tab_out

    # ---- BUILD-TIME ASSERTS, recomputed from the GENERATED geometry on every run ---------
    # A gencell regeneration, a parameter change or a grid snap can silently eat these
    # margins. A number in a report cannot catch that; an assert that fires at build can.
    if len(rings) > ring_idx + 1:                   # an OUTER ring exists (pd2nw RING B)
        outer_in = _inner(rings[ring_idx + 1])
        gap = outer_in - tab_far
        assert gap >= M1_SPACE, (
            "ESD %s: tab-to-outer-ring gap %.4f um < M1.2a %.2f um "
            "(ring_out %.4f tab_far %.4f outer_in %.4f)"
            % (tag, gap, M1_SPACE, r_out, tab_far, outer_in))
    plate_far = max(_outer(p) for p in plates)      # inward: never approach the diode plate
    assert r_in - plate_far >= M1_SPACE, (
        "ESD %s: ring-inner-to-plate gap %.4f um < M1.2a %.2f um (r_in %.4f plate %.4f)"
        % (tag, r_in - plate_far, M1_SPACE, r_in, plate_far))
    assert (tab_far - r_in) >= VIA1_SZ, (
        "ESD %s: widened M1 %.4f um cannot hold a %.2f um via1"
        % (tag, tab_far - r_in, VIA1_SZ))

    # `half` is the tab half-length ALONG the ring. 0.6 (one cut) is the original tab and is
    # what pd2nw RING A keeps: it has only 0.285 um of outward room and 0.295 um to RING B, so
    # running the widening the full arm would hold that margin over 16 um instead of 1.2 um.
    # nd2ps has NO outer ring and 1.00 um of free outward room, so it takes the full row.
    assert half + M1_SPACE <= r_out, (
        "ESD %s: tab half-length %.3f um reaches the ring corner (r_out %.3f) -- the "
        "perpendicular arm's tab would merge into it" % (tag, half, r_out))
    # SNAP the via radius to the dbu grid. (r_in + tab_far)/2 is 11.1325 for pd2nw, which is
    # half a dbu off grid; a caller that re-derived it as 11.133 produced a second via1
    # rectangle snapping one dbu differently, and the 0.005 um sliver between them fired
    # V1.1 (via1 width) three times. The radius is now on-grid and RETURNED, so no caller
    # ever has to re-derive it.
    vr   = round((r_in + tab_far) / 2.0 / ly.dbu) * ly.dbu
    assert abs(round(vr / ly.dbu) * ly.dbu - vr) < 1e-12, "ESD %s: via radius off grid" % tag
    # RADIAL enclosure, against the MEASURED ring and the M2 frame the caller is about to
    # paint. One cut centred in a 1.25 um widening is obviously enclosed; a 25-cut row is not
    # obviously anything, so both directions are now checked rather than reasoned about.
    assert ((vr - VIA1_SZ / 2) - r_in >= VIA1_ENC_MIN
            and tab_far - (vr + VIA1_SZ / 2) >= VIA1_ENC_MIN), (
        "ESD %s: via1 radius %.4f not enclosed by M1 %.4f..%.4f by V1.3d's %.2f um"
        % (tag, vr, r_in, tab_far, VIA1_ENC_MIN))
    if m2ri is not None:
        assert ((vr - VIA1_SZ / 2) - m2ri >= VIA1_ENC_MIN
                and m2ro - (vr + VIA1_SZ / 2) >= VIA1_ENC_MIN), (
            "ESD %s: via1 radius %.4f not enclosed by the M2 frame %.4f..%.4f by V1.4c's "
            "%.2f um" % (tag, vr, m2ri, m2ro, VIA1_ENC_MIN))
        assert half - VIA1_ENC + VIA1_SZ / 2 <= m2ro - VIA1_ENC_MIN, (
            "ESD %s: via1 row (half %.3f) runs past the M2 frame end %.3f" % (tag, half, m2ro))
    vias, ncut = [], 0
    for d in dirs:
        if d in ("E", "W"):
            sgn = 1.0 if d == "E" else -1.0
            x0, x1 = (cx + r_out, cx + tab_far) if sgn > 0 else (cx - tab_far, cx - r_out)
            R.box(chip, ly, EM1, x0, cy - half, x1, cy + half)
            vx, vy = cx + sgn * vr, cy
            # x window is exactly one cut wide -- the RADIAL enclosure is asserted above,
            # against the real ring and frame radii, not re-derived from a box here.
            win = (vx - VIA1_SZ / 2, cy - half + VIA1_ENC, vx + VIA1_SZ / 2, cy + half - VIA1_ENC)
        else:
            sgn = 1.0 if d == "N" else -1.0
            y0, y1 = (cy + r_out, cy + tab_far) if sgn > 0 else (cy - tab_far, cy - r_out)
            R.box(chip, ly, EM1, cx - half, y0, cx + half, y1)
            vx, vy = cx, cy + sgn * vr
            win = (cx - half + VIA1_ENC, vy - VIA1_SZ / 2, cx + half - VIA1_ENC, vy + VIA1_SZ / 2)
        if array:
            ncut += len(via1_grid(win[0], win[1], win[2], win[3], "%s.%s" % (tag, d))[2])
        else:
            R.box(chip, ly, EVIA1, vx - VIA1_SZ / 2, vy - VIA1_SZ / 2,
                                   vx + VIA1_SZ / 2, vy + VIA1_SZ / 2)
            ncut += 1
        vias.append((vx, vy))
    print("   %-16s ring %.3f/%.3f -> tab %.3f  %d tab(s) %-4s  via r=%.3f  half %.2f  "
          "%d cut(s) = %d/arm" % (tag, r_in, r_out, tab_far, len(dirs), "".join(dirs), vr,
                                  half, ncut, ncut // max(1, len(dirs))))
    return vias, r_out, tab_far, ncut


def esd_res_tabs(cellname, cx, cy, tag, nets):
    """The ppolyf_u terminals are 0.23 um M1 strips -- the SAME via-can't-land problem as the
    diode tie rings, found the same way (measured, not assumed). Widen each terminal OUTWARD
    in y, away from the poly body, and via up. Returns (bottom_via, top_via).

    VIA1 ROW (2026-12-17). Each terminal used to carry ONE via1 at its centre -- fine for the
    240 uA IBIAS reference, not for ISS (up to 2.34 mA, 0.28 mA/cut). Every terminal now gets a
    full-length row at VIA1_PITCH under an M2 strip the size of the widened M1 tab, the same
    via1_grid as the plate arrays. nets = (bottom_net, top_net), recorded for the overrun check."""
    c = ly.cell(cellname)
    r = pya.Region(c.begin_shapes_rec(ly.layer(*EM1))); r.merge()
    strips = sorted([p for p in r.each_merged() if p.holes() == 0],
                    key=lambda q: q.bbox().to_dtype(ly.dbu).bottom)
    frames = [p for p in r.each_merged() if p.holes() > 0]
    assert len(strips) == 2, "ESD %s: expected 2 terminal strips, got %d" % (tag, len(strips))
    frame_in = _inner(frames[0]) if frames else 1e9
    vias = []
    for i, p in enumerate(strips):
        b = p.bbox().to_dtype(ly.dbu)
        s = -1.0 if i == 0 else 1.0                    # bottom strip grows down, top grows up
        far = (b.bottom - 0.455) if s < 0 else (b.top + 0.455)
        gap = frame_in - abs(far)
        assert gap >= M1_SPACE, (
            "ESD %s: terminal tab to guard frame %.4f um < M1.2a %.2f um (far %.4f frame %.4f)"
            % (tag, gap, M1_SPACE, far, frame_in))
        inner_edge = b.top if s < 0 else b.bottom
        assert abs(far - inner_edge) >= VIA1_SZ, (
            "ESD %s: widened terminal %.4f um cannot hold a %.2f um via1"
            % (tag, abs(far - inner_edge), VIA1_SZ))
        y0, y1 = (far, b.top) if s < 0 else (b.bottom, far)
        R.box(chip, ly, EM1, cx + b.left, cy + y0, cx + b.right, cy + y1)
        R.box(chip, ly, EM2, cx + b.left, cy + y0, cx + b.right, cy + y1)
        ESD_SEGS.append((nets[i], 2, pya.DBox(cx + b.left, cy + y0, cx + b.right, cy + y1)))
        vy = (far + inner_edge) / 2.0
        nx, ny, cuts = via1_grid(cx + b.left + VIA1_ENC, cy + y0 + VIA1_ENC,
                                 cx + b.right - VIA1_ENC, cy + y1 - VIA1_ENC,
                                 "%s %s" % (tag, ("bottom", "top")[i]))
        ESD_CUTS["%s.%s" % (tag, ("bot", "top")[i])] = len(cuts)
        vias.append((cx, cy + vy))
    print("   %-16s terminals widened to +-%.3f, frame_in %.3f, via1 rows %d / %d"
          % (tag, 0.455, frame_in, ESD_CUTS[tag + ".bot"], ESD_CUTS[tag + ".top"]))
    return vias[0], vias[1]

def esd_m2_frame(cx, cy, ri, ro):
    """Square M2 annulus collecting the tab via1s of one device."""
    R.box(chip, ly, EM2, cx - ro, cy + ri, cx + ro, cy + ro)     # N
    R.box(chip, ly, EM2, cx - ro, cy - ro, cx + ro, cy - ri)     # S
    R.box(chip, ly, EM2, cx + ri, cy - ro, cx + ro, cy + ro)     # E
    R.box(chip, ly, EM2, cx - ro, cy - ro, cx - ri, cy + ro)     # W

ESD_BRIDGE = 6.5   # M2 plate-bridge half-extent. NOT a free parameter: it has to clear the
                   # tie-ring M2 frame's inner radius (11.00 nd2ps / 10.80 pd2nw).

def esd_plate_bridge(cx, cy, cellname, tag, array=False):
    """Tie the FOUR diode plates together and take them up to M2.

    Each doverlap cell has four SEPARATE M1 plates (the diode terminals), one per unit. A via
    on one plate leaves the other three FLOATING -- netgen sees it as 4 devices reducing to 2
    instead of 1, plus extra nets. They cannot be bridged on M1: the tie ring's own central
    cross occupies |x|,|y| < 0.135, exactly the gap between the plates, so an M1 bridge would
    short every diode to its own guard. So bridge on M2, inside the tie-ring M2 frame's inner
    radius (11.00 / 10.80) with clearance to spare.

    VIA ARRAY (2026-08-29). Each plate used to carry ONE 0.26 um cut on 98.50 um2 of solid
    M1 -- four cuts for an entire diode, against 1040 in the organizers' io_secondary_5p0
    (resources/Integration/Chipathon2025_pads/magic/secondary_ESD.gds). On an ESD path the
    CUT, not the diode, was the current limit.

    THE M2 BRIDGE CAPS THE ARRAY, NOT THE M1 PLATE. The plates reach +-10.49 but the bridge
    stops at +-6.5, so each plate's usable window is the M1/M2 INTERSECTION -- 5.990 x 5.935
    um, a CORNER of the plate, not its centre. Measured per plate and re-derived every run:
    a gencell change moves the plates, and an array centred on the plate would then drift off
    the bridge silently. (Widening the bridge to ~+-10 would allow ~16x16; deliberately NOT
    done -- it would eat the clearance to the M2 frame, and 752 cuts/clamp already matches
    the reference's order of magnitude. Greg, 2026-08-29.)"""
    if not array:
        for sx in (-5.5, 5.5):
            for sy in (-5.5, 5.5):
                R.box(chip, ly, EVIA1, cx + sx - VIA1_SZ / 2, cy + sy - VIA1_SZ / 2,
                                       cx + sx + VIA1_SZ / 2, cy + sy + VIA1_SZ / 2)
        R.box(chip, ly, EM2, cx - ESD_BRIDGE, cy - ESD_BRIDGE, cx + ESD_BRIDGE, cy + ESD_BRIDGE)
        return (cx + 5.5, cy + 5.5), 4
    _, plates = _rings_plates(cellname)
    assert len(plates) == 4, "ESD %s: expected 4 diode plates, got %d" % (tag, len(plates))
    tot, shape = 0, None
    for pl in sorted(plates, key=lambda q: (q.bbox().bottom, q.bbox().left)):
        b = pl.bbox().to_dtype(ly.dbu)
        wx0 = max(b.left,   -ESD_BRIDGE) + VIA1_ENC
        wx1 = min(b.right,   ESD_BRIDGE) - VIA1_ENC
        wy0 = max(b.bottom, -ESD_BRIDGE) + VIA1_ENC
        wy1 = min(b.top,     ESD_BRIDGE) - VIA1_ENC
        nx, ny, cuts = via1_grid(cx + wx0, cy + wy0, cx + wx1, cy + wy1, "%s plate" % tag)
        tot += len(cuts); shape = (nx, ny)
    R.box(chip, ly, EM2, cx - ESD_BRIDGE, cy - ESD_BRIDGE, cx + ESD_BRIDGE, cy + ESD_BRIDGE)
    print("   %-16s 4 plates x %dx%d = %d via1 cuts (was 4)  pitch %.2f  enc %.2f"
          % (tag, shape[0], shape[1], tot, VIA1_PITCH, VIA1_ENC))
    return (cx + 5.5, cy + 5.5), tot

print("phase 8 rung 3: secondary ESD, IBIAS + ISS + CP_OUT")
# ---- PLACEMENT IS DERIVED, NOT TRANSCRIBED -----------------------------------------------
# Each device is anchored by its intended LOWER-LEFT corner in the die frame; the instance
# origin is computed from the cell's MEASURED bbox at build time. Transcribed centres would
# silently drift the moment a gencell parameter changed -- and they already did once this
# rung: magic's `box values` reported the resistor as 18.16 x 7.18 while the written GDS is
# 18.24 x 7.26. Deriving means the 0.08 um can never become a landing defect.
# D BLOCK: the clamps stay at their BH x and follow their pins in y (-45). IBIAS goes 10 um further
# south so its top edge clears the ring bottom strap at y237.5 (docs/d-block-plan.md).
ESD_PLACE = {                       # tag: (cell, lower-left x, lower-left y)
    "IB_D1": ("esd_pd2nw",  38.00, 213.00),
    "IB_D2": ("esd_nd2ps",  66.00, 213.00),
    "IB_R":  ("esd_rpoly",  20.00, 213.00),
    "IS_D1": ("esd_pd2nw",  20.00, 323.00),
    "IS_D2": ("esd_nd2ps",  50.00, 323.00),
    # ISS ballast (2026-12-17): the short W16/L2.4 cell, in the free strip NORTH of IS_D1 and
    # still inside the W21 band (top 359.66). Pad side is its TOP terminal, clamp side BOTTOM.
    "IS_R":  ("esd_rpoly_iss", 20.00, 350.00),
    # CP_OUT (2026-12-17): the IBIAS arrangement moved into the W22 band (y515.34-559.66), R at
    # x20 -- 2 um off the plate, as IBIAS -- so the pad-side net is the plate plus a 2 um stub.
    "CP_R":  ("esd_rpoly",  20.00, 516.00),
    "CP_D1": ("esd_pd2nw",  38.00, 516.00),
    "CP_D2": ("esd_nd2ps",  66.00, 516.00),
}
RING_LEG_X, RING_BOT_Y = GX_L + DX, GY_BOT + DY     # ring left-leg / bottom-strap centrelines, die
# the free blocks these must stay inside: clear of the ring in y (IB) and in x (IS)
ESD_BLOCK = {"IB": (18.0, 200.0, 100.0, 237.5), "IS": (18.0, 310.0, 75.0, 367.0),
             "CP": (18.0, 515.34, 100.0, 559.66)}    # CP: the W22 pin band, measured empty
ESD_POS, ESD_BOX = {}, {}
for _tag, (_cell, _llx, _lly) in ESD_PLACE.items():
    _bb = ly.cell(_cell).dbbox()
    _cx, _cy = _llx - _bb.left, _lly - _bb.bottom          # origin s.t. bbox LL lands on (llx,lly)
    ESD_POS[_tag] = (_cx, _cy)
    ESD_BOX[_tag] = (_llx, _lly, _llx + _bb.width(), _lly + _bb.height())
    chip.insert(pya.DCellInstArray(ly.cell(_cell).cell_index(),
                                   pya.DTrans(pya.DVector(_cx, _cy))))
    _bx = ESD_BLOCK[_tag[:2]]
    assert (_bx[0] <= _llx and _bx[1] <= _lly
            and ESD_BOX[_tag][2] <= _bx[2] and ESD_BOX[_tag][3] <= _bx[3]), (
        "ESD %s box (%.3f,%.3f)-(%.3f,%.3f) escapes its measured free block %s"
        % ((_tag,) + ESD_BOX[_tag] + (_bx,)))
    print("   %-6s %-11s (%8.3f,%8.3f)-(%8.3f,%8.3f)  %6.3f x %6.3f"
          % (_tag, _cell, ESD_BOX[_tag][0], ESD_BOX[_tag][1], ESD_BOX[_tag][2],
             ESD_BOX[_tag][3], _bb.width(), _bb.height()))
# no two ESD devices may overlap
for _a in ESD_BOX:
    for _b in ESD_BOX:
        if _a >= _b: continue
        ax0, ay0, ax1, ay1 = ESD_BOX[_a]; bx0, by0, bx1, by1 = ESD_BOX[_b]
        assert not (ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1),             "ESD %s and %s overlap" % (_a, _b)
IB_D1, IB_D2, IB_R = ESD_POS["IB_D1"], ESD_POS["IB_D2"], ESD_POS["IB_R"]
IS_D1, IS_D2, IS_R = ESD_POS["IS_D1"], ESD_POS["IS_D2"], ESD_POS["IS_R"]
CP_D1, CP_D2, CP_R = ESD_POS["CP_D1"], ESD_POS["CP_D2"], ESD_POS["CP_R"]

# ---- tie-ring tabs. nd2ps gets 4 (outward is free); pd2nw RING A gets 2 (it is boxed in by
# RING B with only 0.58 um, so each tab is a thin-margin structure -- fewer is safer).
# The pd2nw RING B "bonus" VSSA tab from the approved plan is DROPPED: it would put a third
# net on M2 around one cell with a measured 0.2 um gap to the VDDA frame, under the 0.28 um
# M2 spacing. The nd2ps beside it provides the substrate strap and they share one substrate.
ESD_TABVIA = {}
ESD_CUTS = {}      # tag -> via1 cuts drawn, for the attribution report
for _tag, _c, _p in (("IBIAS.nd2ps", "esd_nd2ps", IB_D2), ("ISS.nd2ps", "esd_nd2ps", IS_D2),
                     ("CP_OUT.nd2ps", "esd_nd2ps", CP_D2)):
    # nd2ps ONLY. The arm widening grows from 1.2 um to 16 um, which is real new M1; pd2nw
    # RING A is deliberately left alone (0.295 um to RING B -- holding that over 16 um is a
    # bad trade for a return path). Greg, 2026-08-29.
    _a = _tag.split(".")[0] in ESD_VIA_ARRAY
    _v, _ro, _tf, _n = esd_tabs(_c, _p[0], _p[1], 0, 1.00, ("N", "S", "E", "W"), _tag,
                                array=_a, half=(8.0 if _a else 0.6),
                                m2ri=11.00, m2ro=12.70)
    ESD_TABVIA[_tag] = dict(zip(("N", "S", "E", "W"), _v))
    ESD_CUTS[_tag + ".ring"] = _n
    esd_m2_frame(_p[0], _p[1], 11.00, 12.70)
for _tag, _c, _p in (("IBIAS.pd2nw", "esd_pd2nw", IB_D1), ("ISS.pd2nw", "esd_pd2nw", IS_D1),
                     ("CP_OUT.pd2nw", "esd_pd2nw", CP_D1)):
    _v, _ro, _tf, _n = esd_tabs(_c, _p[0], _p[1], 0, 0.285, ("E", "W"), _tag)
    ESD_TABVIA[_tag] = dict(zip(("E", "W"), _v))
    ESD_CUTS[_tag + ".ring"] = _n
    esd_m2_frame(_p[0], _p[1], 10.80, 11.50)


# ---- IBIAS: resistor terminals, series insertion, clamp node ----------------------------
# NOTE ON FRAME: everything below this point paints in the DIE frame -- the +200/+200 seat has
# already happened. An earlier revision of this block used core coordinates (die-200) and every
# connecting wire landed 200 um from its device, leaving all five ESD devices on isolated m1_*
# nodes. Caught by the extraction port/net count, not by DRC: unconnected is not a rule
# violation. Same failure class as the five landing defects in analysis/landing_check.py.
# --- STRUCTURAL GUARD FOR THE R.hwire HALF-WIDTH OVERRUN ---------------------------------
# R.hwire/R.vwire extend HALF THEIR WIDTH past each endpoint. That overrun has now silently
# merged a net THREE times in this file (the ISS south lane, the ISS bus, and the rung-3 VSSA
# strap reaching into the ESD plate bridge). It is documented twice already, so documenting it
# again is not a fix. Every ESD segment is recorded here with its GROWN extent and checked
# pairwise against the other nets' segments and against every device footprint, at BUILD time.
# A new segment can no longer reach a foreign net without the build failing loudly.
ESD_SEGS = []      # (net, metal, grown DBox)

def eseg(net, m, x0, y0, x1, y1, w, horiz=None):
    """Paint an ESD wire AND record the grown extent the checker must use."""
    if horiz is None:
        horiz = abs(y1 - y0) < 1e-9
    if horiz:
        R.hwire(chip, ly, m, x0, x1, y0, w=w)
    else:
        R.vwire(chip, ly, m, y0, y1, x0, w=w)
    h = w / 2.0
    ESD_SEGS.append((net, m, pya.DBox(min(x0, x1) - h, min(y0, y1) - h,
                                      max(x0, x1) + h, max(y0, y1) + h)))

M4_SPACE = 0.28    # M4.2a

def evia(net, x, y, m_lo, m_hi, pad=0.5):
    """Record a via stack's INTERMEDIATE metal pads. A via stack from M2 to M5 paints M3 and
    M4 on the way through, and those pads are invisible to a segment checker that only knows
    about declared wires -- which is exactly how the ISS clamp via landed 0.14 um from the
    VDDA M4 feed and fired M4.2a four times. Registered here, grown by the spacing rule, so a
    near-miss on an intermediate layer fails the build instead of the gate."""
    R.via_stack(chip, ly, m_lo, m_hi, x, y)
    h = pad / 2.0 + M4_SPACE
    for m in range(m_lo, m_hi + 1):
        ESD_SEGS.append((net, m, pya.DBox(x - h, y - h, x + h, y + h)))

def esd_check_segments(devboxes):
    bad = []
    for i in range(len(ESD_SEGS)):
        for j in range(i + 1, len(ESD_SEGS)):
            (na, ma, ba), (nb, mb, bb) = ESD_SEGS[i], ESD_SEGS[j]
            if na != nb and ma == mb and ba.overlaps(bb):
                bad.append("%s/%s on M%d: %s vs %s" % (na, nb, ma, ba, bb))
    for (net, m, b) in ESD_SEGS:
        for tag, (x0, y0, x1, y1) in devboxes.items():
            if net == "VSSA" and b.overlaps(pya.DBox(x0, y0, x1, y1)) and m == 2:
                # the VSSA strap MAY overlap its own nd2ps frame, nothing else
                if not tag.endswith("D2"):
                    bad.append("VSSA M2 grown extent reaches device %s" % tag)
    assert not bad, "ESD segment overrun reaches a foreign net: " + "; ".join(bad)
    print("   ESD segment check: %d segments, 0 cross-net overruns" % len(ESD_SEGS))

_rb, _rt = esd_res_tabs("esd_rpoly", IB_R[0], IB_R[1], "IBIAS.rpoly", ("IBIAS.pad", "IBIAS"))
IB_RISER = (36.0, 237.5)      # die: bottom end of the M3 riser that carries on to the block tap (D pin centre y)
# PAD PLATE -> resistor BOTTOM terminal. This M2 run is now the ONLY thing the pad touches.
eseg("IBIAS.pad", 2, 18.0, _rb[1], _rb[0], _rb[1], 1.0)
# CORE side: resistor TOP -> clamp node -> both diodes -> up onto the riser bottom
ESD_CUTS["IBIAS.pd2nw.plates"] = esd_plate_bridge(
    IB_D1[0], IB_D1[1], "esd_pd2nw", "IBIAS.pd2nw", "IBIAS" in ESD_VIA_ARRAY)[1]
ESD_CUTS["IBIAS.nd2ps.plates"] = esd_plate_bridge(
    IB_D2[0], IB_D2[1], "esd_nd2ps", "IBIAS.nd2ps", "IBIAS" in ESD_VIA_ARRAY)[1]
IB_CY = IB_D2[1]                              # clamp-node y, inside BOTH plate bridges
for _c in (IB_D1, IB_D2):
    assert abs(IB_CY - _c[1]) <= 6.5 - 0.5, "IBIAS clamp-node y outside the plate bridge of %r" % (_c,)
evia("IBIAS", _rt[0], _rt[1], 2, 3)           # resistor top -> M3
for _c in (IB_D1, IB_D2):
    evia("IBIAS", _c[0], IB_CY, 2, 3)         # each plate bridge -> M3
R.route_path(chip, ly, 3, [(_rt[0], _rt[1]), (_rt[0], IB_CY), (IB_D2[0], IB_CY)], w=0.4)
R.route_path(chip, ly, 3, [(IB_RISER[0], IB_CY), (IB_RISER[0], IB_RISER[1])], w=0.4)
assert min(_rt[0], IB_D2[0]) < IB_RISER[0] < max(_rt[0], IB_D2[0]),     "the riser stub does not meet the clamp node"
print("   IBIAS clamp node: R %.3f/%.3f -> D1 %.2f -> D2 %.2f at y%.2f -> riser (%.1f,%.1f)"
      % (_rb[1], _rt[1], IB_D1[0], IB_D2[0], IB_CY, IB_RISER[0], IB_RISER[1]))

# ---- VDDA feed onto the pd2nw RING A frame ----------------------------------------------
# The VDDA M4 riser (die x44.5-47.5, y205-399) now passes straight through D1's footprint, so
# the feed is a short hop west onto the W tab instead of a 120 um vertical from y400.
_ibv = ESD_TABVIA["IBIAS.pd2nw"]["W"]
eseg("VDDA", 4, 47.5, _ibv[1], _ibv[0], _ibv[1], 3.0)
evia("VDDA", _ibv[0], _ibv[1], 2, 4)

# ---- VSSA strap: nd2ps M2 frame -> GND ring, 10 um, via stack INTO the ring --------------
# D BLOCK: the IBIAS clamp now sits BELOW the ring, so this strap runs NORTH into the bottom
# strap instead of east into the left leg. The overrun arithmetic below is the same, in y.
# R.hwire EXTENDS HALF ITS WIDTH past each endpoint. At w=10 that is 5 um, so a strap
# nominally starting at the M2 frame's inner edge (cx+11.00 = 82.30) actually reaches 77.30 --
# INSIDE the plate bridge, which ends at cx+6.5 = 77.80. That shorted the clamp node to VSSA
# and every ESD node extracted as VSSA. Start at cx+13.0 so the EXTENDED end lands at 79.30,
# still covering the frame (82.30-84.00) with 1.5 um clear of the bridge. Third time this
# overrun has cost a net in this file; the strap start is now derived from it, not eyeballed.
assert (IB_D2[1] + 13.0) - 5.0 > IB_D2[1] + 6.5 + 1.0, "VSSA strap would reach the plate bridge"
eseg("VSSA", 2, IB_D2[0], IB_D2[1] + 13.0, IB_D2[0], RING_BOT_Y, 10.0, horiz=False)
R.via_stack(chip, ly, 2, 5, IB_D2[0], RING_BOT_Y)
print("   IBIAS VSSA strap: M2 10 um (%.2f,%.2f) -> GND ring die y%.2f  [extends to %.2f]"
      % (IB_D2[0], IB_D2[1] + 13.0, RING_BOT_Y, IB_D2[1] + 13.0 - 5.0))

# ---- DEMOTE the block's own IBIAS port label -------------------------------------------
# ibias_gen_v1's GDS carries an `IBIAS` text on 36/10 at its tap (die 271.30,423.90), streamed
# in verbatim by chip_merge. Our pad plate carries a second `IBIAS` on 36/10 at (0.50,282.50).
# Before the series cut those two texts sat on ONE net, so magic emitted one port. The ballast
# splits that net in two, and magic then has one name for two electrically distinct nodes --
# it emits `IBIAS` and `IBIAS_uq0`, a 13th port, and LVS fails on port count.
#
# The chip's port list is a CHIP-level decision; a block's internal port label should not get a
# vote. Demote the tap label to 36/10 -> 36/0, which the magic tech maps to `labels allm2
# noport`: it stays in the GDS and stays visible to a text scrape, it simply stops competing
# for a port name. Exactly the mechanism used for VSSD in f31d594, applied one level down.
# ---- ISS: series ballast, then the clamp on the bus -------------------------------------
# HISTORY: until 2026-12-17 ISS had NO ballast (50 ohm = 78.5 mV at the old tail estimate) and
# the pad dropped straight onto the M5 bus the clamp taps. Bailey #211 (IO.*) flags exactly
# that: the diodes sat directly on the pad net. Now: PAD -> esd_rpoly_iss -> bus {D1, D2} ->
# riser -> vco. The short cell (W16/L2.4, 0.15 sq: 52.5 ohm of body, 60.2 ohm typ / 70.7 ohm res_ss in ngspice with the ends) keeps
# the pad above the bench sink's 0.8 V minimum at 2.0x (Greg, 2026-12-17; drop table in the
# commit). The cut is in phase 8 (e): the "ISS.pad" M2->M5 array is gone.
# The clamp node routing is the bus itself: the ISS M5 bus (die y332.5-342.5, x9.7-71) passes
# directly OVER both plate bridges, so the node is two via arrays straight down.
ESD_CUTS["ISS.pd2nw.plates"] = esd_plate_bridge(
    IS_D1[0], IS_D1[1], "esd_pd2nw", "ISS.pd2nw", "ISS" in ESD_VIA_ARRAY)[1]
ESD_CUTS["ISS.nd2ps.plates"] = esd_plate_bridge(
    IS_D2[0], IS_D2[1], "esd_nd2ps", "ISS.nd2ps", "ISS" in ESD_VIA_ARRAY)[1]
# IS_VY was 382.0 first: that put the via stack's M4 pad 0.14 um from the VDDA M4 feed
# (y378.61-381.61) and fired M4.2a x4. Raised clear of it, still inside both plate bridges
# and still under the ISS M5 bus (y377.5-387.5).
IS_BUS_Y = 337.5     # D BLOCK: centre of the ISS pin band, where the rebuilt M5 bus will run
IS_VY = IS_BUS_Y + 1.5
for _c in (IS_D1, IS_D2):
    assert abs(IS_VY - _c[1]) <= 6.5 - 0.5, "ISS via y is outside the plate bridge of %r" % (_c,)
assert IS_BUS_Y - 5.0 < IS_VY < IS_BUS_Y + 5.0, "ISS clamp via is not under the ISS M5 bus"
assert (IS_VY - 0.25) - (381.61 - 45.0) >= M4_SPACE, "ISS clamp via M4 pad violates M4.2a to the VDDA feed"
# Windows sit inside each plate bridge (+/-6.5 about the clamp centre) and under the bus. The
# D1 window starts 0.89 um above the VDDA feed's M4 (top edge y336.61).
for _tag, _x, _y0 in (("ISS.nodeD1", IS_D1[0], 337.5), ("ISS.nodeD2", IS_D2[0], 336.8)):
    d_arrays(_tag, (2, 3, 4), _x - 2.1, _y0, _x + 2.1, _y0 + 4.0)
    for _m in (3, 4):
        ESD_SEGS.append(("ISS", _m, pya.DBox(_x - 2.1 - M4_SPACE, _y0 - M4_SPACE,
                                             _x + 2.1 + M4_SPACE, _y0 + 4.0 + M4_SPACE)))
print("   ISS clamp node:   via arrays M2->M5 D1 %s D2 %s under the ISS bus"
      % ([D_CUTS["ISS.nodeD1.v%d" % m] for m in (2, 3, 4)], [D_CUTS["ISS.nodeD2.v%d" % m] for m in (2, 3, 4)]))

# VDDA feed onto the ISS pd2nw RING A W tab, held 5.5 um clear of the ISS M4 tap above it --
# a first draft put both on M4 at the same y, which would have shorted ISS to VDDA.
_isv = ESD_TABVIA["ISS.pd2nw"]["W"]
eseg("VDDA", 4, 47.5, _isv[1], _isv[0], _isv[1], 3.0)
R.via_stack(chip, ly, 2, 4, _isv[0], _isv[1])

# BALLAST. Top terminal = pad side: one M2 run west onto the W21 plate (die x0-18). Bottom
# terminal = bus side: its M2 tab strip widens into a landing plate x21-34, y347.0-350.6 (0.39
# um above IS_D1's VDDA M2 frame, top 346.61) and M2->M5 arrays take it up; the M5 plate runs
# south to y342.5 and merges into the bus. M3 ends at x34, 1.8 um from the IBIAS M3 riser x36.
_irb, _irt = esd_res_tabs("esd_rpoly_iss", IS_R[0], IS_R[1], "ISS.rpoly", ("ISS", "ISS.pad"))
eseg("ISS.pad", 2, 18.0, _irt[1], _irt[0], _irt[1], 1.0)
IS_RL = (21.0, 347.0, 34.0, 350.6)                       # bus-side landing window, die
assert IS_RL[1] - (IS_D1[1] + 11.50) >= M4_SPACE, "ISS ballast landing too close to the D1 VDDA frame"
assert _irb[1] < IS_RL[3] and _irt[1] - 0.5 > IS_RL[3] + M4_SPACE, "ISS ballast landing misses its terminal"
d_arrays("ISS.nodeR", (2, 3, 4), *IS_RL)
R.box(chip, ly, R.METAL[5], IS_RL[0], IS_BUS_Y + 5.0, IS_RL[2], IS_RL[3])   # M5 into the bus
for _m in (2, 3, 4, 5):
    ESD_SEGS.append(("ISS", _m, pya.DBox(IS_RL[0] - M4_SPACE, IS_RL[1] - M4_SPACE,
                                         IS_RL[2] + M4_SPACE, IS_RL[3] + M4_SPACE)))
print("   ISS ballast: esd_rpoly_iss W16/L2.4, pad M2 (18.0,%.3f), bus arrays M2->M5 %s"
      % (_irt[1], [D_CUTS["ISS.nodeR.v%d" % m] for m in (2, 3, 4)]))

# VSSA strap, same overrun-aware start as IBIAS
assert (IS_D2[0] + 13.0) - 5.0 > IS_D2[0] + 6.5 + 1.0, "ISS VSSA strap would reach the plate bridge"
eseg("VSSA", 2, IS_D2[0] + 13.0, IS_D2[1], RING_LEG_X, IS_D2[1], 10.0)
R.via_stack(chip, ly, 2, 5, RING_LEG_X, IS_D2[1])
print("   ISS   VSSA strap: M2 10 um (%.2f,%.2f) -> GND ring die x%.2f  [extends to %.2f]"
      % (IS_D2[0] + 13.0, IS_D2[1], RING_LEG_X, IS_D2[0] + 13.0 - 5.0))

# ---- CP_OUT: the IBIAS network, in the W22 band (2026-12-17, Bailey #211) -----------------
# PAD -> esd_rpoly (W16/L4) -> clamp node {D1 to VDDA, D2 from VSSA} -> the existing M3 riser at
# die x10 -> CP_v1.CP_OUT. Phase 8 (g) no longer drops the riser onto the plate.
_crb, _crt = esd_res_tabs("esd_rpoly", CP_R[0], CP_R[1], "CP_OUT.rpoly", ("CP_OUT.pad", "CP_OUT"))
eseg("CP_OUT.pad", 2, 18.0, _crb[1], _crb[0], _crb[1], 1.0)      # plate -> R bottom, all it touches
ESD_CUTS["CP_OUT.pd2nw.plates"] = esd_plate_bridge(
    CP_D1[0], CP_D1[1], "esd_pd2nw", "CP_OUT.pd2nw", "CP_OUT" in ESD_VIA_ARRAY)[1]
ESD_CUTS["CP_OUT.nd2ps.plates"] = esd_plate_bridge(
    CP_D2[0], CP_D2[1], "esd_nd2ps", "CP_OUT.nd2ps", "CP_OUT" in ESD_VIA_ARRAY)[1]
CP_CY = CP_D2[1]                                  # clamp-node y, inside BOTH plate bridges
CP_RISER = (CPO_XR + D_DX, CPO_YP + D_DY)         # die (10.0, 537.5): bottom of the phase 8 (g) riser
for _c in (CP_D1, CP_D2):
    assert abs(CP_CY - _c[1]) <= 6.5 - 0.5, "CP_OUT clamp-node y outside the plate bridge of %r" % (_c,)
evia("CP_OUT", _crt[0], _crt[1], 2, 3)
for _c in (CP_D1, CP_D2):
    evia("CP_OUT", _c[0], CP_CY, 2, 3)
eseg("CP_OUT", 3, _crt[0], _crt[1], _crt[0], CP_CY, 0.4, horiz=False)
eseg("CP_OUT", 3, CP_RISER[0], CP_CY, CP_D2[0], CP_CY, 0.4)
eseg("CP_OUT", 3, CP_RISER[0], CP_CY, CP_RISER[0], CP_RISER[1], 0.4, horiz=False)
print("   CP_OUT clamp node: R %.3f/%.3f -> D1 %.2f -> D2 %.2f at y%.2f -> riser (%.1f,%.1f)"
      % (_crb[1], _crt[1], CP_D1[0], CP_D2[0], CP_CY, CP_RISER[0], CP_RISER[1]))
# VDDA: the M4 riser (die x46, top y455.5) is extended north to D1's W-tab row, then a short
# hop west onto the tab -- the IBIAS feed, 315 um further up.
_cpv = ESD_TABVIA["CP_OUT.pd2nw"]["W"]
eseg("VDDA", 4, VDDA_XR + D_DX, 454.0, VDDA_XR + D_DX, _cpv[1], 3.0, horiz=False)
eseg("VDDA", 4, 47.5, _cpv[1], _cpv[0], _cpv[1], 3.0)
evia("VDDA", _cpv[0], _cpv[1], 2, 4)
# VSSA: D2's M2 frame east side (x88.3-90.0) already lies under the ring's west leg (M5
# x82.5-97.5), so the strap is the ISS one: 10 um M2 from cx+13 to the leg centreline.
assert (CP_D2[0] + 13.0) - 5.0 > CP_D2[0] + 6.5 + 1.0, "CP_OUT VSSA strap would reach the plate bridge"
eseg("VSSA", 2, CP_D2[0] + 13.0, CP_D2[1], RING_LEG_X, CP_D2[1], 10.0)
R.via_stack(chip, ly, 2, 5, RING_LEG_X, CP_D2[1])
print("   CP_OUT VSSA strap: M2 10 um (%.2f,%.2f) -> GND ring die x%.2f  [extends to %.2f]"
      % (CP_D2[0] + 13.0, CP_D2[1], RING_LEG_X, CP_D2[0] + 13.0 - 5.0))

# DELETING WHILE ITERATING shapes(...).each() CORRUPTS THE TRAVERSAL. A first version of this
# deleted inside the loop; with one shape it happened to work, with several it removed EVERY
# 36/10 text in the cell and the extraction came back with 0 ports and 5 devices. Collect the
# targets first, then delete. Never fold these two passes together.
_l1010, _l360 = ly.layer(36, 10), ly.layer(36, 0)

def demote_labels(name, keep_at=None, lay=36):
    """Move <lay>/10 (port) texts to <lay>/0 (plain label). keep_at=(x,y) spares one instance.
    Block-tap labels streamed in from a block GDS sit on the tap's OWN metal: the I/Q taps are
    M1, so theirs are on 34/10, not 36/10."""
    _p10, _p0 = ly.layer(lay, 10), ly.layer(lay, 0)
    hits = []
    for _sh in chip.shapes(_p10).each():                   # pass 1: collect only
        if _sh.is_text() and _sh.text.string == name:
            _t = _sh.text
            xy = (_t.x * ly.dbu, _t.y * ly.dbu)
            if keep_at is not None and abs(xy[0] - keep_at[0]) < 1e-6 and abs(xy[1] - keep_at[1]) < 1e-6:
                continue
            hits.append((_sh, pya.DText(name, pya.DTrans(pya.DVector(xy[0], xy[1])))))
    for _sh, _ in hits:                                    # pass 2: delete
        _sh.delete()
    for _, _t in hits:                                     # pass 3: re-insert on <lay>/0
        chip.shapes(_p0).insert(_t)
    return len(hits)

# ibias_gen_v1's GDS carries its own IBIAS text on 36/10 at its tap; our pad plate carries one
# at (0.50,282.50). The ballast splits that net in two, so magic would emit IBIAS + IBIAS_uq0 --
# a 13th port. Keep the pad one, demote the block's.
_n = demote_labels("IBIAS", keep_at=(0.5, 237.5))     # D pad-label position, rebuilt with the IBIAS row
assert _n == 1, "expected exactly 1 non-pad IBIAS 36/10 label to demote, found %d" % _n
print("   IBIAS: demoted %d block-tap label 36/10 -> 36/0" % _n)
# Same split, same fix, for the two new ballasts: vco's ISS text (36/10, die 496,315) and
# CP_v1's CP_OUT text (46/10, die 372,470) sit on the CORE side of their resistors now.
_n = demote_labels("ISS", keep_at=(0.5, 337.5))
assert _n == 1, "expected exactly 1 non-pad ISS 36/10 label to demote, found %d" % _n
_m = demote_labels("CP_OUT", lay=46)
assert _m == 1, "expected exactly 1 CP_OUT 46/10 block-tap label to demote, found %d" % _m
print("   ISS / CP_OUT: demoted %d / %d block-tap label(s) to datatype 0" % (_n, _m))

def delete_labels(name, lay):
    """Remove <lay>/10 AND <lay>/0 texts for `name` entirely."""
    # Collect before deleting -- see the traversal warning above.
    n = 0
    for _dt in (10, 0):
        _li = ly.layer(lay, _dt)
        _hits = [_sh for _sh in chip.shapes(_li).each()
                 if _sh.is_text() and _sh.text.string == name]
        for _sh in _hits:
            _sh.delete()
        n += len(_hits)
    return n

# JOB B: I_P is no longer a PAD, so nothing should carry it as a chip PORT.
# It must also not appear as a top-level LABEL at all. The organizers scrape top_cell_text
# on BOTH datatype 0 and datatype 10 and match the names against info.yaml; their
# A01_BH_interface.yaml lists `text: I_P / layer: 34 / datatype: 0`, and audit 20260907-1
# reported I_P UNMATCHED because info.yaml has no I_P pin (it came off the pad list at
# 020852a). Demoting 10 -> 0 makes it a plain label for MAGIC but leaves it fully visible to
# that scrape, which is what produced the finding. Delete it instead: I_P stays an internal
# net (DIV2.I_P -> PFD.FB), it just carries no top-level text.
_m = delete_labels("I_P", lay=34) + delete_labels("I_P", lay=36)
assert _m >= 1, "expected at least one top-level I_P label to delete, found none"
print("   I_P: deleted %d top-level label(s) -- no pin entry, must not appear in top_cell_text" % _m)
esd_check_segments(ESD_BOX)
# ---- VIA1 CUT INVENTORY -- the attribution source for the DRC box-set delta --------------
# Every via1 cut this script adds is attributable to exactly one structure below. If the box
# set moves and a box cannot be tied back to one of these extents, that is a STOP, not a
# rounding difference (Greg, 2026-08-29).
print("   via1 cut inventory (arrayed pins: %s)" % (", ".join(ESD_VIA_ARRAY) or "none"))
for _k in sorted(ESD_CUTS):
    print("      %-24s %4d cut(s)" % (_k, ESD_CUTS[_k]))
print("      %-24s %4d cut(s)  TOTAL (was 30 across both clamps)"
      % ("all ESD via1", sum(ESD_CUTS.values())))
print("   IBIAS: demoted %d block-tap label 36/10 -> 36/0" % _n)

ly.write(GDS)
print("routed power + GND ring + labels + DIEAREA boundary; wrote %s" % GDS)
