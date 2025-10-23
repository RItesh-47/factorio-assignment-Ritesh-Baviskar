#!/usr/bin/env python3
"""
Strict validator for factory/main.py
How to run -->
  FACTORY_CMD="python factory/main.py" python verify_factory_strict.py --indir tests/factory_cases
or
  python verify_factory_strict.py --indir tests/factory_cases --cmd "python factory/main.py"
"""

import os
import sys
import json
import glob
import shlex
import math
import argparse
import subprocess
from collections import defaultdict

import numpy as np

TOL = 1e-9
EQ_TOL = 1e-9
COST_IMPROVE_TOL = 1e-8
NULL_TOL = 1e-12
LINE_SEARCH_FACTORS = [1.0, 0.5, 0.25, 0.125, 0.0625,
                       0.03125, 0.015625, 0.0078125]  # deterministic backtracking


# -Utility / Model extraction -----------------------

def run_solver(cmd: str, infile: str, timeout_sec: int = 3):
    shell_cmd = f'{cmd} < {shlex.quote(infile)}'
    cp = subprocess.run(shell_cmd, shell=True, capture_output=True, text=True, timeout=timeout_sec)
    out = cp.stdout.strip()
    if cp.returncode != 0:
        raise RuntimeError(f"solver exit {cp.returncode}\nstdout:\n{out}\nstderr:\n{cp.stderr}")
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"invalid JSON: {e}\nstdout:\n{out}\nstderr:\n{cp.stderr}")


def build_structs(inp):
    """
    Build deterministic index maps and all constants we need.
    Returns a dict 'S' with:
      - recipe_names, machine_names, raw_items, intermediates, target_item, target_rate
      - a_r (machines per craft), recipe_machine[r], eff[r]
      - coeff(item, r): net production per craft (prod on outputs only)
      - machine_caps[m], raw_caps[i]
      - per-machine recipe lists
    """
    machines = inp["machines"]
    recipes = inp["recipes"]
    modules = inp.get("modules", {})
    limits = inp.get("limits", {})
    raw_caps = limits.get("raw_supply_per_min", {})
    machine_caps = limits.get("max_machines", {})
    target_item = inp["target"]["item"]
    target_rate = float(inp["target"]["rate_per_min"])

    recipe_names = sorted(recipes.keys())
    machine_names = sorted(machines.keys())

    # Items
    item_set = set()
    for rn in recipe_names:
        r = recipes[rn]
        item_set.update(r.get("in", {}).keys())
        item_set.update(r.get("out", {}).keys())
    raw_items = sorted(raw_caps.keys())
    intermediates = sorted(i for i in item_set if i not in raw_caps and i != target_item)

    # Multipliers per machine
    speed_mul = {m: 1.0 + float(modules.get(m, {}).get("speed", 0.0)) for m in machine_names}
    prod_mul  = {m: 1.0 + float(modules.get(m, {}).get("prod",  0.0)) for m in machine_names}

    # Effective rates & machine usage coeffs
    eff = {}
    a_r = {}
    r_mach = {}
    for rn in recipe_names:
        r = recipes[rn]
        m = r["machine"]
        r_mach[rn] = m
        base_cpm = float(machines[m]["crafts_per_min"])
        time_s = float(r["time_s"])
        e = base_cpm * speed_mul[m] * (60.0 / time_s)
        eff[rn] = e
        a_r[rn] = (1.0 / e) if e > 0 else float("inf")

    # coeff(item, recipe)
    def coeff(item, rn):
        r = recipes[rn]
        m = r["machine"]
        outv = float(r.get("out", {}).get(item, 0.0)) * prod_mul[m]
        inv  = float(r.get("in",  {}).get(item, 0.0))
        return outv - inv

    # Per-machine recipe index sets
    per_machine = {m: [] for m in machine_names}
    for j, rn in enumerate(recipe_names):
        per_machine[r_mach[rn]].append(j)

    S = {
        "recipe_names": recipe_names,
        "machine_names": machine_names,
        "raw_items": raw_items,
        "intermediates": intermediates,
        "target_item": target_item,
        "target_rate": target_rate,
        "eff": eff,
        "a_r": a_r,
        "r_mach": r_mach,
        "coeff": coeff,
        "machine_caps": {m: float(machine_caps.get(m, float("inf"))) for m in machine_names},
        "raw_caps": {i: float(raw_caps[i]) for i in raw_items},
        "recipes": recipes,
        "machines": machines,
        "modules": modules,
        "per_machine": per_machine,
    }
    return S


def make_Aeq_b(S):
    """ Build equality system A_eq x = b using (intermediates = 0, target = rate). """
    R = S["recipe_names"]
    inters = S["intermediates"]
    t = S["target_item"]
    target_rate = S["target_rate"]
    coeff = S["coeff"]

    nR = len(R)
    rows = []

    # intermediates
    for item in inters:
        row = np.zeros(nR)
        for j, rn in enumerate(R):
            row[j] = coeff(item, rn)
        rows.append((row, 0.0))

    # target
    row = np.zeros(nR)
    for j, rn in enumerate(R):
        row[j] = coeff(t, rn)
    rows.append((row, target_rate))

    A = np.vstack([r for r, _ in rows]) if rows else np.zeros((0, nR))
    b = np.array([v for _, v in rows]) if rows else np.zeros((0,))
    return A, b


def compute_balances(S, x_vec):
    """ Returns dict item -> balance(x) for all items that appear. """
    R = S["recipe_names"]
    recipes = S["recipes"]
    # all items mentioned
    items = set()
    for rn in R:
        r = recipes[rn]
        items.update(r.get("in", {}).keys())
        items.update(r.get("out", {}).keys())
    coeff = S["coeff"]
    bal = {}
    for it in items:
        b = 0.0
        for j, rn in enumerate(R):
            b += coeff(it, rn) * x_vec[j]
        bal[it] = b
    return bal


def compute_machine_usage(S, x_vec):
    """ Return dict m -> usage (sum a_r x_r for recipes on machine m). """
    usage = {m: 0.0 for m in S["machine_names"]}
    R = S["recipe_names"]
    for j, rn in enumerate(R):
        m = S["r_mach"][rn]
        a = S["a_r"][rn]
        if math.isfinite(a):
            usage[m] += a * x_vec[j]
        else:
            usage[m] = float("inf")
    return usage


def compute_raw_draws(S, x_vec):
    """ y_i = - balance(i) for raw items i. """
    bal = compute_balances(S, x_vec)
    y = {}
    for i in S["raw_items"]:
        y[i] = -float(bal.get(i, 0.0))
    return y


# Feasibility check for status ok -----------------------

def check_ok_feasibility(inp, out):
    S = build_structs(inp)

    # Pull x in deterministic order
    x_map = out.get("per_recipe_crafts_per_min", {})
    x = np.array([float(x_map.get(rn, 0.0)) for rn in S["recipe_names"]], dtype=float)
    if np.any(x < -TOL):
        raise AssertionError("negative crafts/min found")

    # Raw draws reported
    raw_rep = out.get("raw_consumption_per_min", {})
    raw_reported = {i: float(raw_rep.get(i, 0.0)) for i in S["raw_items"]}
    for i, val in raw_reported.items():
        if val < -TOL:
            raise AssertionError(f"negative raw consumption for {i}")

    # Machine usage & caps
    usage = compute_machine_usage(S, x)
    for m, u in usage.items():
        cap = S["machine_caps"][m]
        if math.isfinite(cap) and u > cap + 1e-9:
            raise AssertionError(f"machine cap violated for {m}: used {u} > cap {cap}")

    # Item balances
    bal = compute_balances(S, x)

    # Intermediates ~ 0
    for it in S["intermediates"]:
        if abs(bal.get(it, 0.0)) > EQ_TOL:
            raise AssertionError(f"intermediate balance violated: {it} = {bal.get(it)}")

    # Target exact
    t = S["target_item"]
    if abs(bal.get(t, 0.0) - S["target_rate"]) > EQ_TOL:
        raise AssertionError(f"target balance mismatch: {bal.get(t)} vs {S['target_rate']}")

    # Raws equality with reported and cap bounds
    raw_draws = compute_raw_draws(S, x)
    for i in S["raw_items"]:
        # match reported
        if abs(raw_reported[i] - raw_draws[i]) > 1e-8:
            raise AssertionError(f"raw {i} mismatch: reported {raw_reported[i]} vs computed {raw_draws[i]}")
        # cap
        cap = S["raw_caps"][i]
        if raw_draws[i] > cap + 1e-9:
            raise AssertionError(f"raw cap violated for {i}: {raw_draws[i]} > {cap}")

    # Craft feasibility passed
    return S, x


#  Local optimality challenge  -----------------------

def nullspace(A, rtol=1e-12):
    """
    Orthonormal basis for the nullspace of A using SVD.
    Returns Z of shape (n, k); possibly k=0 (empty).
    """
    if A.size == 0:
        return np.eye(A.shape[1])  # all directions feasible
    U, s, Vt = np.linalg.svd(A, full_matrices=True)
    tol = rtol * s[0] if s.size else rtol
    rank = int(np.sum(s > tol))
    Z = Vt[rank:].T  # columns span nullspace
    return Z


def local_optimality_challenge(S, x0):
    """
    Try to find a cheaper machine plan by moving inside the (intermediates+target) equality manifold:
      A_eq x = b.
    We compute a nullspace basis Z and the projected descent direction d = -Z (Z^T c),
    where c_j = a_r for recipe j.
    We then backtrack line-search in fixed factors to keep feasibility:
      - x >= 0
      - machine caps
      - raw caps (computed from balances; y must be in [0,cap])
      - A_eq residual small (numerics)

    Return True if we prove NON-optimality (found better feasible x), else False.
    """
    Aeq, b = make_Aeq_b(S)
    # Sanity: x0 should already satisfy equalities (checked earlier) but allow tiny residuals.
    res = Aeq @ x0 - b
    if np.linalg.norm(res, ord=np.inf) > 1e-6:
        # Already bad; the basic feasibility checker will fail anyway.
        return False

    # Build cost vector c = a_r
    c = np.array([S["a_r"][rn] for rn in S["recipe_names"]], dtype=float)
    # Some a_r could be inf if eff<=0; those recipes must be at x=0 to be feasible
    if np.any(~np.isfinite(c) & (x0 > TOL)):
        # Infeasible by construction; feasibility check handles this; don't challenge
        return False

    # Nullspace of Aeq
    Z = nullspace(Aeq, rtol=1e-12)
    if Z.size == 0:
        # No degrees of freedom; unique x in equality manifold → locally optimal
        return False

    # Projected gradient (towards reducing cost)
    g = Z.T @ c  # gradient in nullspace coords
    if np.linalg.norm(g) <= NULL_TOL:
        # No first-order improvement direction
        return False

    d = - Z @ g  # direction in x-space
    if np.all(np.abs(d) <= 1e-16):
        return False

    cost0 = float(c @ x0)

    # Try backtracking step sizes
    for alpha in LINE_SEARCH_FACTORS:
        x1 = x0 + alpha * d

        # positivity
        if np.any(x1 < -1e-12):
            continue

        # machine caps
        usage = compute_machine_usage(S, x1)
        violated = False
        for m, u in usage.items():
            cap = S["machine_caps"][m]
            if math.isfinite(cap) and u > cap + 1e-9:
                violated = True; break
        if violated:
            continue

        # raw caps: y = -balance(raw)
        raw = compute_raw_draws(S, x1)
        violated = False
        for i, y in raw.items():
            if y < -1e-9 or y > S["raw_caps"][i] + 1e-9:
                violated = True; break
        if violated:
            continue

        # equality residual (numerical)
        if np.linalg.norm(Aeq @ x1 - b, ord=np.inf) > 5e-7:
            continue

        # improvement?
        cost1 = float(c @ x1)
        if cost1 < cost0 - COST_IMPROVE_TOL:
            # Found a feasible descent → non-optimal solution
            return True

    return False


# Infeasible counterexample  -----------------------

def nnls_projected_ls(A, b, max_iter=50, step=0.25):
    """
    Simple projected gradient descent to minimize 0.5*||A x - b||^2 with x >= 0.
    No caps enforced here; they will be checked by caller.
    """
    n = A.shape[1]
    x = np.zeros(n, dtype=float)
    At = A.T
    for _ in range(max_iter):
        r = A @ x - b
        g = At @ r
        x -= step * g
        # Project to nonnegative
        x[x < 0] = 0.0
    return x


def try_counterexample(inp):
    """
    Try to construct a feasible plan hitting the target using only:
      - equalities (intermediates=0, target=rate)
      - nonnegativity
      - then verify caps (raw, machine)
    If successful, we found a counterexample to "infeasible".
    """
    S = build_structs(inp)
    Aeq, b = make_Aeq_b(S)
    if Aeq.size == 0:
        # No equality structure; trivial?
        return False

    # Get a nonnegative least-squares-ish point
    x = nnls_projected_ls(Aeq, b, max_iter=150, step=0.2)

    # Check equalities tightly
    if np.linalg.norm(Aeq @ x - b, ord=np.inf) > 1e-6:
        return False

    # Check machine caps
    usage = compute_machine_usage(S, x)
    for m, u in usage.items():
        cap = S["machine_caps"][m]
        if math.isfinite(cap) and u > cap + 1e-9:
            return False

    # Check raws
    raw = compute_raw_draws(S, x)
    for i, y in raw.items():
        if y < -1e-9 or y > S["raw_caps"][i] + 1e-9:
            return False

    # All checks passed → we have a feasible solution
    return True




def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--indir", type=str, default="tests/factory_cases",
                    help="Directory of JSON inputs")
    ap.add_argument("--cmd", type=str, default=os.environ.get("FACTORY_CMD", "python factory/main.py"),
                    help="Command to run the solver (reads JSON from stdin)")
    ap.add_argument("--timeout", type=int, default=3)
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(args.indir, "*.json")))
    if not files:
        print(f"No JSON files in {args.indir}", file=sys.stderr)
        sys.exit(2)

    fails = 0
    total = 0
    for fn in files:
        total += 1
        try:
            inp = json.loads(open(fn).read())
        except Exception as e:
            print(f"[FAIL] {os.path.basename(fn)}: bad JSON → {e}")
            fails += 1
            continue

        # Run user's solver
        try:
            out = run_solver(args.cmd, fn, timeout_sec=args.timeout)
        except Exception as e:
            print(f"[FAIL] {os.path.basename(fn)}: solver error → {e}")
            fails += 1
            continue

        status = out.get("status")
        if status not in ("ok", "infeasible"):
            print(f"[FAIL] {os.path.basename(fn)}: bad status={status}")
            fails += 1
            continue

        if status == "ok":
            # 1) feasibility checks
            try:
                S, x = check_ok_feasibility(inp, out)
            except AssertionError as ae:
                print(f"[FAIL] {os.path.basename(fn)}: {ae}")
                fails += 1
                continue

            # 2) local optimality challenge
            try:
                worse = local_optimality_challenge(S, x)
            except Exception as e:
                print(f"[FAIL] {os.path.basename(fn)}: local-opt error → {e}")
                fails += 1
                continue
            if worse:
                print(f"[FAIL] {os.path.basename(fn)}: non-minimal machine usage (found cheaper feasible plan)")
                fails += 1
                continue

            print(f"[PASS] {os.path.basename(fn)}")

        else:
            # status == "infeasible": try to find a feasible counterexample
            try:
                feasible = try_counterexample(inp)
            except Exception as e:
                print(f"[FAIL] {os.path.basename(fn)}: counterexample error → {e}")
                fails += 1
                continue
            if feasible:
                print(f"[FAIL] {os.path.basename(fn)}: solver says infeasible, but a feasible plan was found")
                fails += 1
                continue
            print(f"[PASS] {os.path.basename(fn)}")

    if fails:
        print(f"\n{total - fails}/{total} passed, {fails} failed")
        sys.exit(1)
    else:
        print(f"\nAll {total} testcases passed !")
        sys.exit(0)


if __name__ == "__main__":
    main()
