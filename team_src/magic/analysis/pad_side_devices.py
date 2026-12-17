#!/usr/bin/env python3
# pad_side_devices.py -- what does each PAD-side net actually touch? Read from the EXTRACTED
# layout netlist, not from the golden, so it checks what was built.
#
# Bailey #211 (chip-06 fab DRC, IO.* rules, 2026-12-17): a device must not hang directly on a
# pad net. Every ballasted pin is built PAD -> ppolyf_u -> clamp node -> core, so its pad-side
# net (the one carrying the chip_top port name) must reach EXACTLY ONE device terminal, and that
# terminal must be a ppolyf_u. Anything else -- a diode, a drain, a second resistor -- is the
# finding coming back. LVS cannot see this: the golden is drawn the same way, so a layout that
# matched a wrong golden would still "match uniquely".
#
# Leaf devices are flattened through every subckt: a terminal is reported with its hierarchical
# path, model and pin index. ppolyf_u pin order is (P, M, B); only P/M count as "the R terminal".
#
# Run (after the REPRODUCE 3.4 rm5 runner, which writes the extraction):
#   python3 team_src/magic/analysis/pad_side_devices.py [/tmp/dlvs_rm5/ext/chip_top.layout.spice]
# Exit 0 = PASS, 1 = FAIL. Writes nothing.
import sys

NETLIST = sys.argv[1] if len(sys.argv) > 1 else "/tmp/dlvs_rm5/ext/chip_top.layout.spice"
TOP = "chip_top"
BALLASTED = ("IBIAS", "ISS", "CP_OUT")


def read_cards(path):
    cards = []
    for raw in open(path):
        line = raw.rstrip("\n")
        if not line.strip() or line.lstrip().startswith("*"):
            continue
        if line.startswith("+") and cards:
            cards[-1] += " " + line[1:].strip()
        else:
            cards.append(line.strip())
    return cards


def parse(path):
    subs, cur = {}, None
    for c in read_cards(path):
        t = c.split()
        k = t[0].lower()
        if k == ".subckt":
            cur = t[1]
            subs[cur] = {"ports": t[2:], "cards": []}
        elif k == ".ends":
            cur = None
        elif cur is not None:
            subs[cur]["cards"].append(t)
    return subs


def nodes_and_model(tok):
    """Split an instance card into (nodes, model): nodes stop at the first key=value."""
    body = [x for x in tok[1:] if "=" not in x]
    return body[:-1], body[-1]


def terminals(subs, cell, net, path, out):
    for tok in subs[cell]["cards"]:
        name = tok[0]
        if name[0].upper() not in "XDRCMQ":
            continue
        nodes, model = nodes_and_model(tok)
        for i, n in enumerate(nodes):
            if n != net:
                continue
            if name[0].upper() == "X" and model in subs:
                inner = subs[model]["ports"][i]
                terminals(subs, model, inner, path + name + "/", out)
            else:
                out.append((path + name, model, i))


def main():
    subs = parse(NETLIST)
    assert TOP in subs, "no .subckt %s in %s" % (TOP, NETLIST)
    ok = True
    for pin in BALLASTED:
        assert pin in subs[TOP]["ports"], "%s is not a %s port" % (pin, TOP)
        out = []
        terminals(subs, TOP, pin, "", out)
        good = (len(out) == 1 and out[0][1] == "ppolyf_u" and out[0][2] in (0, 1))
        ok &= good
        print("%-7s pad-side net: %d device terminal(s)  %s" % (pin, len(out), "PASS" if good else "FAIL"))
        for p, m, i in out:
            print("          %-40s %-20s pin %d" % (p, m, i))
    print("RESULT: %s" % ("PASS -- exactly one ppolyf_u terminal on each pad-side net" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
