#!/usr/bin/env python3
"""
Generate diverse factory testcases (feasible or infeasible; no labels).
The validator will independently decide feasibility.

Usage:
  python gen_factory.py --outdir tests/factory_cases --count 20 --seed 42 --infeasible-ratio 0.35
"""

import json
import argparse
import random
from pathlib import Path

def round2(x):  # keep numbers tidy & deterministic
    return float(f"{x:.6f}")

def base_modules(rng):
    prod = round2(rng.choice([0.0, 0.05, 0.1, 0.15, 0.2, 0.25]))
    speed = round2(rng.choice([0.0, 0.05, 0.1, 0.15, 0.2]))
    return prod, speed

def mk_limits(raws, max_machines):
    return {"raw_supply_per_min": raws, "max_machines": max_machines}

def ensure_feasible_caps(case, factor=1.0):
    t = case["target"]["rate_per_min"]
    lim = case["limits"]
    raws = lim["raw_supply_per_min"]
    raws_needed = {}
    for k in raws.keys():
        if "iron" in k:
            raws_needed[k] = int(2.2 * t * factor)
        elif "copper" in k:
            raws_needed[k] = int(3.3 * t * factor)
        else:
            raws_needed[k] = int(2.0 * t * factor)
    for k, v in raws_needed.items():
        raws[k] = max(raws[k], v)
    mm = lim["max_machines"]
    for m in list(mm.keys()):
        mm[m] = max(mm[m], int(0.08 * t * factor) + 30)
    return case

def scen_linear_green_circuit(rng, target_rate, loosen=True):
    mod_asm = base_modules(rng)
    mod_chem = base_modules(rng)
    case = {
        "machines": {
            "assembler_1": {"crafts_per_min": 30},
            "chemical": {"crafts_per_min": 60}
        },
        "recipes": {
            "iron_plate": {
                "machine": "chemical", "time_s": 3.2,
                "in": {"iron_ore": 1}, "out": {"iron_plate": 1}
            },
            "copper_plate": {
                "machine": "chemical", "time_s": 3.2,
                "in": {"copper_ore": 1}, "out": {"copper_plate": 1}
            },
            "green_circuit": {
                "machine": "assembler_1", "time_s": 0.5,
                "in": {"iron_plate": 1, "copper_plate": 3}, "out": {"green_circuit": 1}
            }
        },
        "modules": {
            "assembler_1": {"prod": mod_asm[0], "speed": mod_asm[1]},
            "chemical": {"prod": mod_chem[0], "speed": mod_chem[1]}
        },
        "limits": mk_limits(
            {"iron_ore": rng.randint(1000, 8000), "copper_ore": rng.randint(1000, 8000)},
            {"assembler_1": rng.randint(40, 300), "chemical": rng.randint(40, 360)}
        ),
        "target": {"item": "green_circuit", "rate_per_min": target_rate},
        "__scenario": "linear"
    }
    if loosen:
        case = ensure_feasible_caps(case, factor=1.0)
    return case

def scen_alt_recipes(rng, target_rate, loosen=True):
    mod_asm = base_modules(rng)
    mod_chem = base_modules(rng)
    mod_foundry = base_modules(rng)
    case = {
        "machines": {
            "assembler_1": {"crafts_per_min": 30},
            "chemical": {"crafts_per_min": 50},
            "foundry": {"crafts_per_min": 45}
        },
        "recipes": {
            "iron_plate_chem": {
                "machine": "chemical", "time_s": 3.2,
                "in": {"iron_ore": 1}, "out": {"iron_plate": 1}
            },
            "iron_plate_foundry": {
                "machine": "foundry", "time_s": 3.5,
                "in": {"iron_ore": 1}, "out": {"iron_plate": 1}
            },
            "copper_plate": {
                "machine": "chemical", "time_s": 3.2,
                "in": {"copper_ore": 1}, "out": {"copper_plate": 1}
            },
            "green_normal": {
                "machine": "assembler_1", "time_s": 0.5,
                "in": {"iron_plate": 1, "copper_plate": 3}, "out": {"green_circuit": 1}
            },
            "green_alt": {
                "machine": "assembler_1", "time_s": 0.6,
                "in": {"iron_plate": 2, "copper_plate": 2}, "out": {"green_circuit": 1}
            }
        },
        "modules": {
            "assembler_1": {"prod": mod_asm[0], "speed": mod_asm[1]},
            "chemical": {"prod": mod_chem[0], "speed": mod_chem[1]},
            "foundry": {"prod": mod_foundry[0], "speed": mod_foundry[1]}
        },
        "limits": mk_limits(
            {"iron_ore": rng.randint(2000, 8000), "copper_ore": rng.randint(2000, 8000)},
            {"assembler_1": rng.randint(60, 320), "chemical": rng.randint(60, 320), "foundry": rng.randint(30, 200)}
        ),
        "target": {"item": "green_circuit", "rate_per_min": target_rate},
        "__scenario": "alt"
    }
    if loosen:
        case = ensure_feasible_caps(case, factor=1.0)
    return case

def scen_cycle_byproduct(rng, target_rate, loosen=True):
    mod_asm = base_modules(rng)
    mod_chem = base_modules(rng)
    case = {
        "machines": {
            "assembler_1": {"crafts_per_min": 28},
            "chemical": {"crafts_per_min": 55}
        },
        "recipes": {
            "make_A": {"machine": "chemical", "time_s": 1.5, "in": {"oreA": 1}, "out": {"A": 1}},
            "A_to_B_with_slag": {"machine": "assembler_1", "time_s": 0.8, "in": {"A": 1}, "out": {"B": 1, "slag": 1}},
            "reprocess_slag": {"machine": "chemical", "time_s": 1.0, "in": {"slag": 1}, "out": {"A": 1}},
            "B_to_target": {"machine": "assembler_1", "time_s": 0.6, "in": {"B": 1}, "out": {"green_circuit": 1}}
        },
        "modules": {
            "assembler_1": {"prod": mod_asm[0], "speed": mod_asm[1]},
            "chemical": {"prod": mod_chem[0], "speed": mod_chem[1]}
        },
        "limits": mk_limits({"oreA": rng.randint(1500, 8000)},
                            {"assembler_1": rng.randint(60, 260), "chemical": rng.randint(60, 260)}),
        "target": {"item": "green_circuit", "rate_per_min": target_rate},
        "__scenario": "cycle"
    }
    if loosen:
        case = ensure_feasible_caps(case, factor=1.0)
    return case

def scen_tiny_times(rng, target_rate, loosen=True):
    mod_fast = (round2(rng.choice([0.0, 0.1, 0.2, 0.3])), round2(rng.choice([0.1, 0.2, 0.3])))
    case = {
        "machines": {"nano_assembler": {"crafts_per_min": 5}, "smelter": {"crafts_per_min": 5}},
        "recipes": {
            "nano_plate": {"machine": "smelter", "time_s": 0.02, "in": {"n_ore": 1}, "out": {"n_plate": 1}},
            "nano_target": {"machine": "nano_assembler", "time_s": 0.01, "in": {"n_plate": 1}, "out": {"green_circuit": 1}}
        },
        "modules": {
            "nano_assembler": {"prod": mod_fast[0], "speed": mod_fast[1]},
            "smelter": {"prod": mod_fast[0], "speed": mod_fast[1]}
        },
        "limits": mk_limits({"n_ore": rng.randint(10_000, 40_000)},
                            {"nano_assembler": rng.randint(50, 200), "smelter": rng.randint(50, 200)}),
        "target": {"item": "green_circuit", "rate_per_min": target_rate},
        "__scenario": "tiny"
    }
    if loosen:
        case = ensure_feasible_caps(case, factor=0.2)
    return case

def scen_no_target_producer(rng, target_rate):
    case = {
        "machines": {"chem": {"crafts_per_min": 40}},
        "recipes": {"foo": {"machine": "chem", "time_s": 1.0, "in": {"x": 1}, "out": {"y": 1}}},
        "modules": {"chem": {"prod": 0.0, "speed": 0.0}},
        "limits": mk_limits({"x": 10000}, {"chem": 100}),
        "target": {"item": "green_circuit", "rate_per_min": target_rate},
        "__scenario": "no_target"
    }
    return case

def make_cases(count: int, seed: int, infeasible_ratio: float):
    rng = random.Random(seed)
    cases = []
    scen_builders = [
        ("linear", scen_linear_green_circuit),
        ("alt", scen_alt_recipes),
        ("cycle", scen_cycle_byproduct),
        ("tiny", scen_tiny_times),
    ]
    for _ in range(count):
        infeas = (rng.random() < infeasible_ratio)
        target = rng.choice([600, 900, 1200, 1500, 1800, 2400, 3000])
        if infeas and rng.random() < 0.25:
            case = scen_no_target_producer(rng, target)
        else:
            tag, builder = rng.choice(scen_builders)
            # If trying to bias to infeasible, sometimes DON'T loosen caps
            case = builder(rng, target, loosen=(not infeas))
        # Random tweak: zero a module field
        if rng.random() < 0.3:
            mname = rng.choice(list(case["modules"].keys()))
            if rng.random() < 0.5:
                case["modules"][mname]["prod"] = 0.0
            else:
                case["modules"][mname]["speed"] = 0.0
        # Occasionally tighten one machine cap
        if rng.random() < 0.25:
            lm = case["limits"]["max_machines"]
            mm = rng.choice(list(lm.keys()))
            lm[mm] = max(1, int(lm[mm] * 0.6))
        cases.append(case)
    return cases

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", type=str, default="tests/factory_cases", help="Where to write JSON cases")
    ap.add_argument("--count", type=int, default=12)
    ap.add_argument("--seed", type=int, default=123)
    ap.add_argument("--infeasible-ratio", type=float, default=0.35)
    args = ap.parse_args()
    args.infeasible_ratio = max(0.0, min(1.0, args.infeasible_ratio))

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    cases = make_cases(args.count, args.seed, args.infeasible_ratio)
    for i, case in enumerate(cases):
        (outdir / f"case_{i:03d}.json").write_text(
            json.dumps(case, indent=2, sort_keys=True)
        )
    print(f"Generated {len(cases)} cases in {outdir} (label-free; validator decides feasibility)")

if __name__ == "__main__":
    main()
