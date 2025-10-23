#!/usr/bin/env python3
"""
Factory Production — uses LP solver(scipy)

- Phase 1: exact target; minimize total machines with a tiny deterministic tie-break.
- Phase 2: if infeasible, maximize achievable target rate tau and return hints.
"""

import sys
import json
import math
from typing import Dict
import numpy as np
from scipy.optimize import linprog

TOL = 1e-9
EPS_TIE = 1e-9  # tiny deterministic tie-break weight


# I/O

def read_input() -> dict:
    return json.load(sys.stdin)

def safe_get(dct, key, default):
    return dct[key] if key in dct else default


# Model construction

def build_problem(data: dict):
    """
    Precompute structures to assemble LP matrices.Returns a dict with sorted names, coefficients, helper maps.
    """

    machines: Dict[str, dict] = data["machines"]
    recipes: Dict[str, dict] = data["recipes"]
    modules: Dict[str, dict] = safe_get(data, "modules", {})
    limits: Dict[str, dict] = safe_get(data, "limits", {})
    raw_caps: Dict[str, float] = safe_get(limits, "raw_supply_per_min", {})
    max_machines: Dict[str, float] = safe_get(limits, "max_machines", {})
    target_item = data["target"]["item"]
    target_rate = float(data["target"]["rate_per_min"])

    # Deterministic orderings via sorting
    recipe_names = sorted(recipes.keys())
    machine_names = sorted(machines.keys())

    # Collect items in any in/out
    item_set = set()
    for rname in recipe_names:
        r = recipes[rname]
        item_set.update(r.get("in", {}).keys())
        item_set.update(r.get("out", {}).keys())

    raw_items = sorted(raw_caps.keys())
    intermediates = sorted([i for i in item_set if i not in raw_caps and i != target_item])

    # Per-machine multipliers
    speed_mul = {}
    prod_mul = {}
    for m in machine_names:
        mod = modules.get(m, {})
        speed_mul[m] = 1.0 + float(mod.get("speed", 0.0))
        prod_mul[m] = 1.0 + float(mod.get("prod", 0.0))

    # Effective crafts/min and machine usage a_r = 1/eff_r
    eff = {}
    a_coef = {}  # None means banned (x_r == 0)
    recipe_machine = {}
    for rname in recipe_names:
        r = recipes[rname]
        m = r["machine"]
        recipe_machine[rname] = m
        base_cpm = float(machines[m]["crafts_per_min"])
        time_s = float(r["time_s"])
        # eff_r = machines[m].cpm * (1+speed) * 60 / time_s
        eff_r = base_cpm * speed_mul[m] * (60.0 / time_s)
        if not math.isfinite(eff_r) or eff_r <= 0.0:
            eff_r = 0.0
            a_coef[rname] = None  
        else:
            a_coef[rname] = 1.0 / eff_r
        eff[rname] = eff_r

    # Stoichiometric coefficient with productivity on outputs only
    def coeff_item_recipe(item: str, rname: str) -> float:
        r = recipes[rname]
        m = recipe_machine[rname]
        P = prod_mul[m]
        outv = float(r.get("out", {}).get(item, 0.0)) * P
        inv = float(r.get("in", {}).get(item, 0.0))
        return outv - inv

    packed = {
        "recipe_names": recipe_names,
        "machine_names": machine_names,
        "raw_items": raw_items,
        "intermediates": intermediates,
        "target_item": target_item,
        "target_rate": target_rate,
        "speed_mul": speed_mul,
        "prod_mul": prod_mul,
        "eff": eff,
        "a_coef": a_coef,  # None => banned
        "recipe_machine": recipe_machine,
        "raw_caps": {k: float(v) for k, v in raw_caps.items()},
        "max_machines": max_machines,
        "recipes": recipes,
        "machines": machines,
        "coeff": coeff_item_recipe,
    }
    return packed


# LP solver 

def _bounds_with_banned(R, raws, p):
    bounds = []
    # x_r bounds
    for rname in R:
        if p["a_coef"][rname] is None:
            bounds.append((0.0, 0.0))  # banned recipe -> x_r == 0
        else:
            bounds.append((0.0, None))  # x_r >= 0
    # y_i bounds
    for item in raws:
        bounds.append((0.0, float(p["raw_caps"][item])))
    return bounds

def assemble_phase1_lp(p):
    """
    Phase-1: exact target; minimize total machines with ε-lexicographic tie-break.
    Objective: minimize sum_r a_r x_r + EPS * sum_r w_r * x_r / (1 + a_r)
    """
    R = p["recipe_names"]
    raws = p["raw_items"]
    inters = p["intermediates"]
    t_item = p["target_item"]
    target_rate = p["target_rate"]
    a = p["a_coef"]
    coeff = p["coeff"]

    nR = len(R)
    nY = len(raws)
    n_vars = nR + nY

    # Objective
    c = np.zeros(n_vars)
    for idx, rname in enumerate(R):
        ar = a[rname]
        if ar is None:
            c[idx] = 0.0  # banned anyway
        else:
            # scale-aware tiny tie: (idx+1)/(1+a_r)
            tie = EPS_TIE * (idx + 1) / (1.0 + ar)
            c[idx] = ar + tie

    # Equalities
    eq_rows = []
    eq_rhs = []

    # intermediates = 0
    for item in inters:
        row = np.zeros(n_vars)
        for j, rname in enumerate(R):
            row[j] = coeff(item, rname)
        eq_rows.append(row)
        eq_rhs.append(0.0)

    # target = target_rate
    row = np.zeros(n_vars)
    for j, rname in enumerate(R):
        row[j] = coeff(t_item, rname)
    eq_rows.append(row)
    eq_rhs.append(target_rate)

    # raws: sum coeff * x + y_i = 0
    for k, item in enumerate(raws):
        row = np.zeros(n_vars)
        for j, rname in enumerate(R):
            row[j] = coeff(item, rname)
        row[nR + k] = 1.0
        eq_rows.append(row)
        eq_rhs.append(0.0)

    A_eq = np.vstack(eq_rows) if eq_rows else None
    b_eq = np.array(eq_rhs) if eq_rows else None

    # Inequalities: machine caps
    ub_rows = []
    ub_rhs = []
    for m, cap in p["max_machines"].items():
        if cap is None or math.isinf(cap):
            continue
        row = np.zeros(n_vars)
        # sum_{r on m} a_r x_r <= cap  (skip banned)
        for j, rname in enumerate(R):
            if p["recipe_machine"][rname] == m and p["a_coef"][rname] is not None:
                row[j] = p["a_coef"][rname]
        ub_rows.append(row)
        ub_rhs.append(float(cap))

    A_ub = np.vstack(ub_rows) if ub_rows else None
    b_ub = np.array(ub_rhs) if ub_rows else None

    # Bounds
    bounds = _bounds_with_banned(R, raws, p)

    return c, A_ub, b_ub, A_eq, b_eq, bounds, nR, nY


def assemble_phase2_lp(p):
    """
    Phase-2: maximize tau (achievable target) with same constraints.

    """
    R = p["recipe_names"]
    raws = p["raw_items"]
    inters = p["intermediates"]
    t_item = p["target_item"]
    a = p["a_coef"]
    coeff = p["coeff"]

    nR = len(R)
    nY = len(raws)
    n_vars = nR + nY + 1  # + tau

    # Objective
    c = np.zeros(n_vars)
    for idx, rname in enumerate(R):
        ar = a[rname]
        tie = EPS_TIE * (idx + 1) / (1.0 + (ar if ar is not None else 0.0))
        c[idx] = tie
    c[-1] = -1.0  # maximize tau

    # Equalities
    eq_rows = []
    eq_rhs = []

    # intermediates = 0
    for item in inters:
        row = np.zeros(n_vars)
        for j, rname in enumerate(R):
            row[j] = coeff(item, rname)
        eq_rows.append(row)
        eq_rhs.append(0.0)

    # target: sum coeff * x - tau = 0
    row = np.zeros(n_vars)
    for j, rname in enumerate(R):
        row[j] = coeff(t_item, rname)
    row[-1] = -1.0
    eq_rows.append(row)
    eq_rhs.append(0.0)

    # raws: sum coeff * x + y_i = 0
    for k, item in enumerate(raws):
        row = np.zeros(n_vars)
        for j, rname in enumerate(R):
            row[j] = coeff(item, rname)
        row[nR + k] = 1.0
        eq_rows.append(row)
        eq_rhs.append(0.0)

    A_eq = np.vstack(eq_rows) if eq_rows else None
    b_eq = np.array(eq_rhs) if eq_rows else None

    # Inequalities: machine caps
    ub_rows = []
    ub_rhs = []
    for m, cap in p["max_machines"].items():
        if cap is None or math.isinf(cap):
            continue
        row = np.zeros(n_vars)
        for j, rname in enumerate(R):
            if p["recipe_machine"][rname] == m and p["a_coef"][rname] is not None:
                row[j] = p["a_coef"][rname]
        ub_rows.append(row)
        ub_rhs.append(float(cap))

    A_ub = np.vstack(ub_rows) if ub_rows else None
    b_ub = np.array(ub_rhs) if ub_rows else None

    # Bounds
    bounds = _bounds_with_banned(R, raws, p) + [(0.0, None)]  # tau >= 0

    return c, A_ub, b_ub, A_eq, b_eq, bounds, nR, nY


# Solving 

def solve_phase1(p):
    c, A_ub, b_ub, A_eq, b_eq, bounds, nR, nY = assemble_phase1_lp(p)
    res = linprog(
        c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq,
        bounds=bounds, method="highs"
    )
    return res, nR, nY

def solve_phase2(p):
    c, A_ub, b_ub, A_eq, b_eq, bounds, nR, nY = assemble_phase2_lp(p)
    res = linprog(
        c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq,
        bounds=bounds, method="highs"
    )
    return res, nR, nY


# Packing outputs

def pack_ok_output(p, x, y):
    # per_recipe_crafts_per_min
    per_recipe = {r: float(x[i]) for i, r in enumerate(p["recipe_names"])}

    # per_machine_counts (skip banned)
    usage = {m: 0.0 for m in p["machine_names"]}
    for i, r in enumerate(p["recipe_names"]):
        ar = p["a_coef"][r]
        if ar is None:
            continue
        m = p["recipe_machine"][r]
        usage[m] += ar * x[i]

    per_machine = {}
    for m, val in usage.items():
        if abs(val) > TOL:
            per_machine[m] = float(val)

    # raw_consumption_per_min
    raw_cons = {}
    raws = p["raw_items"]
    for k, item in enumerate(raws):
        if k < len(y):
            val = float(y[k])
            if abs(val) > TOL:
                raw_cons[item] = val

    out = {
        "status": "ok",
        "per_recipe_crafts_per_min": per_recipe,
        "per_machine_counts": per_machine,
        "raw_consumption_per_min": raw_cons
    }
    return out

def pack_infeasible_output(p, tau, x, y):
    # Simple hints: tight machine caps / raw caps
    hints = []
    usage = {m: 0.0 for m in p["machine_names"]}
    R = p["recipe_names"]
    for i, r in enumerate(R):
        ar = p["a_coef"][r]
        if ar is None:
            continue
        m = p["recipe_machine"][r]
        usage[m] += ar * x[i]

    for m, used in usage.items():
        cap = p["max_machines"].get(m, None)
        if cap is not None and not math.isinf(cap):
            if used >= float(cap) - TOL:
                hints.append(f"{m} cap")

    raws = p["raw_items"]
    for k, item in enumerate(raws):
        cap = float(p["raw_caps"][item])
        yi = y[k] if k < len(y) else 0.0
        if yi >= cap - TOL:
            hints.append(f"{item} supply")

    # Deduplicate while stable
    seen = set()
    clean_hints = []
    for h in hints:
        if h not in seen:
            seen.add(h)
            clean_hints.append(h)

    out = {
        "status": "infeasible",
        "max_feasible_target_per_min": float(max(0.0, tau)),
        "bottleneck_hint": clean_hints
    }
    return out



def main():
    data = read_input()
    try:
        p = build_problem(data)
    except Exception as e:
        # On malformed inputs, return an explicit infeasible with no hints
        out = {
            "status": "infeasible",
            "max_feasible_target_per_min": 0.0,
            "bottleneck_hint": [f"input_error: {str(e)}"]
        }
        json.dump(out, sys.stdout, separators=(",", ":"))
        return

    # Phase-1: exact target
    res1, nR1, nY1 = solve_phase1(p)
    if res1.success:
        sol = res1.x
        x = sol[:nR1]
        y = sol[nR1:nR1+nY1] if nY1 > 0 else []
        out = pack_ok_output(p, x, y)
        json.dump(out, sys.stdout, separators=(",", ":"))
        return

    # Phase-2: maximize achievable tau
    res2, nR2, nY2 = solve_phase2(p)
    if not res2.success:
        out = {
            "status": "infeasible",
            "max_feasible_target_per_min": 0.0,
            "bottleneck_hint": []
        }
        json.dump(out, sys.stdout, separators=(",", ":"))
        return

    sol = res2.x
    x = sol[:nR2]
    y = sol[nR2:nR2+nY2] if nY2 > 0 else []
    tau = sol[-1]
    out = pack_infeasible_output(p, tau, x, y)
    json.dump(out, sys.stdout, separators=(",", ":"))


if __name__ == "__main__":
    main()
