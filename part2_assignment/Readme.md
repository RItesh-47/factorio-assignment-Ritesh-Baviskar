# README

This repository contains two deterministic command-line tools:

- **Part A — Factory Production Optimizer**: computes a steady-state production plan that exactly meets a target rate and uses the **fewest machines**, subject to raw and machine caps.
- **Part B — Belts Feasibility Solver**: decides feasibility of flows on a directed conveyor network with **lower/upper edge bounds** and **node throughput caps**; returns a valid flow or a **min-cut-style** infeasibility certificate.

Both tools read a single JSON from `stdin` and write a single JSON to `stdout` (no extra prints).

---

## Part A — Factory Production Optimizer

### Modeling choices

**Item balances & conservation**
- Variables:
  - `x_r >= 0`: crafts/min for each recipe `r`.
  - `y_i in [0, cap_i]`: net draw/min for each raw item `i`.
- Net coefficient: `coeff(i, r) = (out_r[i] * P_m) - in_r[i]`, where `P_m = 1 + prod_m` (productivity applies to **outputs only**).
- Equalities:
  - Intermediates: `sum_r coeff(i, r) * x_r = 0`.
  - Target item `t`: `sum_r coeff(t, r) * x_r = target_rate`.
  - Raws: `sum_r coeff(i, r) * x_r + y_i = 0` (ensures raws are net-consumed only, capped by `y_i` bounds).

**Raw consumption & machine capacity constraints**
- Raw caps via bounds: `0 <= y_i <= raw_cap[i]`.
- Machine usage per recipe: `a_r = 1 / eff_r`, with `eff_r = machines[m].crafts_per_min * (1 + speed_m) * 60 / time_s(r)`.
- Per-machine cap inequalities: `sum_{r uses m} a_r * x_r <= max_machines[m]`.

**Module application (per machine type)**
- Speed: multiplies **craft speed** uniformly for all recipes on that machine type.
- Productivity: multiplies **outputs** (not inputs) uniformly for all recipes on that machine type.

**Cycles, byproducts, self-contained recipes**
- Fully handled by conservation equations. Cycles (e.g., A↔B), byproducts, and recipes that both consume/produce an item work naturally with the `coeff` equations and intermediate `= 0` constraints.

**Tie-breaking when multiple solutions use the same machine count**
- Primary objective: minimize `sum_r a_r * x_r` (total machines).
- Deterministic tie-break: add tiny `epsilon * sum_r (w_r / (1 + a_r)) * x_r`, where `w_r = 1,2,...` in **lexicographic recipe order**; `epsilon = 1e-9`. This ensures reproducible selection among equal-machine optima without disturbing the primary objective.

**Infeasibility detection & reporting**
- **Two-phase LP** (no binary search):
  - **Phase 1**: exact target; minimize machines (+ epsilon tie-break). If feasible → `status: "ok"`.
  - **Phase 2**: if Phase 1 fails, introduce `tau >= 0` and enforce `sum_r coeff(t, r) * x_r - tau = 0`. **Maximize `tau`** under all other constraints. Report `status: "infeasible"`, `max_feasible_target_per_min = tau`, and simple bottleneck hints (tight raw or machine caps).
- Recipes with `eff_r <= 0` are **hard-banned** via bounds `x_r == 0` to avoid numerical loopholes.

### Numeric approach

**Tolerances**
- Feasibility checks use `1e-9` (e.g., machine usage ≤ cap + 1e-9). Tiny values below tolerance are treated as zero.

**Solver choice**
- **Linear Programming with SciPy/HiGHS**:
  - Stable, fast, and deterministic for fixed models.
  - LP is sufficient; integer machine counts are **not enforced** (fractional machine counts represent duty cycle/utilization).

**Determinism / tie-breaking**
- Names (recipes, machines, items) sorted lexicographically → fixed column/row order.
- Tiny, scale-aware epsilon tie-break → deterministic resolution of multiple optima.
- Hard-banning nonpositive-effective-rate recipes avoids “ghost” degrees of freedom.

### Failure modes & edge cases

- **Cycles in recipes**: naturally supported by equalities.
- **Infeasible raw supplies or machine counts**: Phase 1 fails → Phase 2 reveals maximum achievable target and hints.
- **Degenerate/invalid recipes**: `time_s <= 0`, non-finite or negative stoichiometry → rejected by input validation.
- **Extremely small/large scales**: tie-break term is scale-aware; solver remains stable.
- **No raws or disconnected subgraphs (in recipe graph)**: handled by equalities; unused recipes end up with `x_r = 0`.

### Assumptions : 
1. Machines count can be fractional as it can be assumed that that the average consumption/usage of the machine is fractional. Example : some machine is used 20% of the time at average, so it has a count of 0.2. 

---

## Part B — Belts Feasibility Solver

### Modeling choices

**Max-flow with lower bounds: transformation steps & order**
1. **Encode constraints as a circulation problem**:
   - For each original edge `(u → v)` with bounds `[lo, hi]`, transform to residual capacity `hi - lo` and accumulate node imbalance: `B[u] -= lo`, `B[v] += lo`.
   - Add special nodes `__SUPER_S__`, `__SUPER_T__` to enforce **fixed** supplies and sink demand:
     - For each source `s` with supply `b_s`: add fixed edge `__SUPER_S__ → s` with `lo = hi = b_s`.
     - For sink `t`: add fixed edge `t → __SUPER_T__` with `lo = hi = sum(b_s)`.
     - Add `__SUPER_T__ → __SUPER_S__` with `[0, INF]` to close the circulation.
2. **Imbalance edges** for lower-bound feasibility:
   - Add `__LB_SS__ → x` with capacity `B[x]` if `B[x] > 0`.
   - Add `x → __LB_TT__` with capacity `-B[x]` if `B[x] < 0`.
3. **Feasibility test**: run max-flow from `__LB_SS__` to `__LB_TT__`. Feasible iff total flow equals `sum(B[x] for B[x] > 0)` (within tolerance).
4. **Reconstruction**: for each original edge, final flow = `lo + (used residual)`.

**Node-splitting for capacity constraints**
- For a capped internal node `v` (not a source/sink): split into `v#in` and `v#out` and add edge `v#in → v#out` with `[0, cap(v)]`. Redirect incoming to `v#in` and outgoing from `v#out`. This caps total throughput across the node.

**Feasibility check strategy**
- Deterministic **Dinic max-flow** on the lower-bound feasibility network (`__LB_SS__ → __LB_TT__`).
- If feasible, reconstruct flows on **original** edges and output `status: "ok"` and `max_flow_per_min = sum(sources)`.

**Infeasibility certificates (min-cut)**
- If `max_flow < sum_pos`, report:
  - `cut_reachable`: original node names reachable from `__LB_SS__` in the final residual graph (split endpoints collapsed).
  - `deficit.demand_balance`: `sum_pos - max_flow`.
  - `deficit.tight_nodes`: capped nodes whose internal cap edge is saturated and lies on the reachable side.
  - `deficit.tight_edges`: original edges that cross the cut (reachable → unreachable) and have zero residual capacity (fully tight).

### Numeric approach

**Tolerances**
- `TOL = 1e-9` for residual capacities and reachability.
- Feasibility slack uses a tiny cushion (e.g., `flowed + 1e-7 >= sum_pos`) to avoid false negatives.

**Algorithm**
- **Hand-rolled Dinic**: fast, deterministic traversal order, good for sparse graphs and bounded sizes; avoids dependency on LP for this part.

**Tie-breaking / determinism**
- Node and edge names are **sorted** before insertion; adjacency iteration order is fixed; results are deterministic for identical inputs.

### Failure modes & edge cases

- **Disconnected graph**: the min-cut certificate shows the reachable side and tight edges; infeasible if supplies can’t reach sink.
- **Lower bound > upper bound on an edge**: immediately infeasible.
- **Impossible supplies/demand**: negative supplies or mismatched totals → infeasible.
- **Node caps too tight**: certificate will flag `tight_nodes` and edges at the cut.

---

## Why these numerical methods

- **LP (Part A)**: Cleanly expresses conservation, module effects, raw/machine caps, and the “fewest machines” objective; HiGHS is robust and deterministic.
- **Max-flow with lower bounds (Part B)**: A standard combinatorial reduction that yields strong certificates and deterministic performance without needing an LP solver.

**Global tolerance**: `1e-9` keeps constraints tight yet avoids floating noise. Determinism is enforced by **sorting all names** and adding a tiny, **scale-aware** epsilon tie-break where needed.

---
