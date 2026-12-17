#!/usr/bin/env python3
# def_ports_check.py -- Bailey's integration check (organizer #143): every PIN in the issued DEF
# must be a port of `.subckt chip_top` in the LVS source netlist. It failed on a41356e with
#   ERROR A01: source netlist chip_top (chip_top_golden.spice): missing DEF nets:
#   REF_IN_PD, REF_IN_PU, VSSD
#
#   python3 def_ports_check.py [<file.def> [<golden.spice>]]
#   default: padframe/A01/project_defs_D/D/A01_D.def (the 605 x 605 D-block DEF chip_top is
#            built against) and team_src/magic/chip_top_golden.spice
# Exit 0 iff no DEF pin is missing from the subckt port list. Ports the DEF does not have are
# reported too, but only as information. Handles `+` continuation lines in the netlist.
import os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
DEF = sys.argv[1] if len(sys.argv) > 1 else os.path.join(REPO, "padframe/A01/project_defs_D/D/A01_D.def")
SPICE = sys.argv[2] if len(sys.argv) > 2 else os.path.join(REPO, "team_src/magic/chip_top_golden.spice")
TOP = "chip_top"

def def_pins(path):
    pins, inside = [], False
    for line in open(path):
        s = line.strip()
        if re.match(r"^PINS\s+\d+", s):
            inside = True
            continue
        if s.startswith("END PINS"):
            break
        m = re.match(r"^-\s+(\S+)\s+\+\s+NET\s+(\S+)", s) if inside else None
        if m:
            pins.append(m.group(2))                # the NET name is what must be a port
    return pins

def subckt_ports(path, name):
    lines = [l.rstrip("\r\n") for l in open(path)]
    for i, l in enumerate(lines):
        t = l.split()
        if len(t) >= 2 and t[0].lower() == ".subckt" and t[1] == name:
            ports = t[2:]
            for c in lines[i + 1:]:               # + continuation lines
                if not c.startswith("+"):
                    break
                ports += c[1:].split()
            return [p for p in ports if "=" not in p]
    return None

pins = def_pins(DEF)
ports = subckt_ports(SPICE, TOP)
if not pins:
    sys.exit("FATAL: no PINS read from %s" % DEF)
if ports is None:
    sys.exit("FATAL: no .subckt %s in %s" % (TOP, SPICE))
missing = [p for p in pins if p not in ports]
extra = [p for p in ports if p not in pins]
print("DEF   %s: %d pins" % (os.path.relpath(DEF, REPO), len(pins)))
print("SPICE %s: .subckt %s has %d ports" % (os.path.relpath(SPICE, REPO), TOP, len(ports)))
if extra:
    print("info: ports not in the DEF: %s" % ", ".join(extra))
if missing:
    print("ERROR A01: source netlist %s (%s): missing DEF nets: %s"
          % (TOP, os.path.basename(SPICE), ", ".join(sorted(missing))))
    sys.exit(1)
print("PASS: all %d DEF pins are ports of %s" % (len(pins), TOP))
