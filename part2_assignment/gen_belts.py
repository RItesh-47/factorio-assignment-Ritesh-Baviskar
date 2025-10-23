#!/usr/bin/env python3
"""
Generate diverse belts testcases (feasible + infeasible).

Usage:
  python gen_belts.py --outdir tests/belts_cases --count 16 --seed 42 --infeasible-ratio 0.4
"""
import json, argparse, random
from pathlib import Path

def case_simple_two_paths(rng, feasible=True):
    # Two sources -> join at 'a' -> split to sink via b/c
    capA = rng.randint(800, 1400)
    capB = rng.randint(600, 1200)
    s1 = rng.randint(400, 900)
    s2 = rng.randint(400, 900)
    supply = {"s1": s1, "s2": s2}
    B = s1 + s2

    node_caps = {"a": rng.randint(B, int(1.2*B))}
    if not feasible:
        node_caps["a"] = max(1, int(0.6*B))  # choke at a

    edges = [
        {"from":"s1","to":"a","lo":0,"hi":capA},
        {"from":"s2","to":"a","lo":0,"hi":capA},
        {"from":"a","to":"b","lo":rng.choice([0, 100, 200]),"hi":max(300, rng.randint(400, 900))},
        {"from":"a","to":"c","lo":0,"hi":max(300, rng.randint(400, 900))},
        {"from":"b","to":"sink","lo":0,"hi":capB},
        {"from":"c","to":"sink","lo":0,"hi":capB},
    ]
    return {"edges":edges,"sources":supply,"sink":"sink","node_caps":node_caps}

def case_lower_bound_stress(rng, feasible=True):
    # Force flow through a mandatory edge via lo>0
    s = rng.randint(800, 1200)
    supply = {"s": s}
    edges = [
        {"from":"s","to":"u","lo":0,"hi":s},
        {"from":"u","to":"v","lo":rng.randint(int(0.3*s), int(0.6*s)),"hi":s},
        {"from":"u","to":"w","lo":0,"hi":s},
        {"from":"v","to":"sink","lo":0,"hi":s//2},
        {"from":"w","to":"sink","lo":0,"hi":s//2},
    ]
    node_caps = {}
    if not feasible:
        # make total out to sink too small vs mandatory lower bound
        edges[-1]["hi"] = max(0, edges[-1]["hi"]//3)
    return {"edges":edges,"sources":supply,"sink":"sink","node_caps":node_caps}

def case_disconnected(rng):
    # Obvious infeasible: edge to sink missing
    s = rng.randint(300, 800)
    edges = [
        {"from":"s","to":"a","lo":0,"hi":s},
        {"from":"a","to":"b","lo":0,"hi":s},
        # no edge to sink at all
    ]
    return {"edges":edges,"sources":{"s":s},"sink":"sink","node_caps":{}}

def case_node_cap_chain(rng, feasible=True):
    s = rng.randint(800, 1400)
    supply = {"s": s}
    node_caps = {"x": rng.randint(s, int(1.2*s)), "y": rng.randint(s, int(1.2*s))}
    if not feasible:
        node_caps["y"] = max(1, s//3)  # too small at y
    edges = [
        {"from":"s","to":"x","lo":0,"hi":s},
        {"from":"x","to":"y","lo":0,"hi":s},
        {"from":"y","to":"sink","lo":0,"hi":s},
    ]
    return {"edges":edges,"sources":supply,"sink":"sink","node_caps":node_caps}

def case_tight_cut(rng, feasible=True):
    # Construct a tight cut between L and R
    s1, s2 = rng.randint(300, 700), rng.randint(300, 700)
    supply = {"s1": s1, "s2": s2}
    cap_bridge = rng.randint(400, 800)
    if not feasible:
        cap_bridge = max(1, cap_bridge//3)
    edges = [
        {"from":"s1","to":"l1","lo":0,"hi":s1},
        {"from":"s2","to":"l2","lo":0,"hi":s2},
        {"from":"l1","to":"r1","lo":0,"hi":cap_bridge//2},
        {"from":"l2","to":"r2","lo":0,"hi":cap_bridge//2},
        {"from":"r1","to":"sink","lo":0,"hi":s1+s2},
        {"from":"r2","to":"sink","lo":0,"hi":s1+s2},
    ]
    return {"edges":edges,"sources":supply,"sink":"sink","node_caps":{}}

def make_cases(count, seed, infeasible_ratio):
    rng = random.Random(seed)
    cases = []
    builders = [
        lambda: case_simple_two_paths(rng, feasible=True),
        lambda: case_simple_two_paths(rng, feasible=False),
        lambda: case_lower_bound_stress(rng, feasible=True),
        lambda: case_lower_bound_stress(rng, feasible=False),
        lambda: case_node_cap_chain(rng, feasible=True),
        lambda: case_node_cap_chain(rng, feasible=False),
        lambda: case_tight_cut(rng, feasible=True),
        lambda: case_tight_cut(rng, feasible=False),
        lambda: case_disconnected(rng),
    ]
    for _ in range(count):
        # Mix with requested infeasible rate
        if rng.random() < infeasible_ratio:
            case = rng.choice([builders[1], builders[3], builders[5], builders[7], builders[8]])()
        else:
            case = rng.choice([builders[0], builders[2], builders[4], builders[6]])()
        cases.append(case)
    return cases

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", type=str, default="tests/belts_cases")
    ap.add_argument("--count", type=int, default=16)
    ap.add_argument("--seed", type=int, default=123)
    ap.add_argument("--infeasible-ratio", type=float, default=0.4)
    args = ap.parse_args()
    args.infeasible_ratio = max(0.0, min(1.0, args.infeasible_ratio))

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    cases = make_cases(args.count, args.seed, args.infeasible_ratio)
    for i, c in enumerate(cases):
        (outdir / f"case_{i:03d}.json").write_text(json.dumps(c, indent=2, sort_keys=True))
    print(f"Generated {len(cases)} cases → {outdir}")

if __name__ == "__main__":
    main()
