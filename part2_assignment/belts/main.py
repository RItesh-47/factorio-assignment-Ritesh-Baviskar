#!/usr/bin/env python3
import sys, json, math
from collections import defaultdict, deque

TOL = 1e-9
INF = 10**18  # Big enough for "infinite" capacity in our graphs


# ------------- Deterministic Dinic with stable ordering -------------
class Dinic:
    __slots__ = ("n", "g", "level", "it")

    def __init__(self, n: int):
        self.n = n
        self.g = [[] for _ in range(n)]
        self.level = [0]*n
        self.it = [0]*n

    def add_edge(self, u: int, v: int, cap: float):
        # forward edge
        self.g[u].append([v, cap, len(self.g[v])])
        # reverse edge
        self.g[v].append([u, 0.0, len(self.g[u]) - 1])

    def bfs(self, s: int, t: int) -> bool:
        for i in range(self.n):
            self.level[i] = -1
        q = deque()
        self.level[s] = 0
        q.append(s)
        while q:
            u = q.popleft()
            for v, cap, rev in self.g[u]:
                if cap > TOL and self.level[v] < 0:
                    self.level[v] = self.level[u] + 1
                    if v == t:
                        return True
                    q.append(v)
        return self.level[t] >= 0

    def dfs(self, u: int, t: int, f: float) -> float:
        if u == t:
            return f
        gi = self.g[u]
        for i in range(self.it[u], len(gi)):
            self.it[u] = i
            v, cap, rev = gi[i]
            if cap > TOL and self.level[u] + 1 == self.level[v]:
                ret = self.dfs(v, t, f if f < cap else cap)
                if ret > TOL:
                    # push
                    gi[i][1] -= ret
                    self.g[v][rev][1] += ret
                    return ret
        return 0.0

    def max_flow(self, s: int, t: int) -> float:
        flow = 0.0
        # multiple phases
        while self.bfs(s, t):
            for i in range(self.n):
                self.it[i] = 0
            while True:
                pushed = self.dfs(s, t, INF)
                if pushed <= TOL:
                    break
                flow += pushed
        return flow

    def reachable_from(self, s: int):
        """Nodes reachable from s in residual graph (edges with residual cap>0)."""
        seen = [False]*self.n
        q = deque([s])
        seen[s] = True
        while q:
            u = q.popleft()
            for v, cap, rev in self.g[u]:
                if cap > TOL and not seen[v]:
                    seen[v] = True
                    q.append(v)
        return seen


# ------------- Belts solver (lower bounds, node caps, supplies) -------------
def solve_belts(inp: dict):
    edges = inp.get("edges", [])
    sources = inp.get("sources", {})
    sink = inp["sink"]
    node_caps = inp.get("node_caps", {})

    # Collect all node names from edges/sources/sink
    node_names = set([sink])
    for e in edges:
        node_names.add(e["from"])
        node_names.add(e["to"])
    for s in sources.keys():
        node_names.add(s)

    # Deterministic order of original nodes
    node_names = sorted(node_names)

    # -------- Node splitting for throughput caps (exclude sources and sink) --------
    # Map original node -> (possibly) split nodes; otherwise map to itself.
    # For capped node v: create v_in, v_out and edge v_in -> v_out with cap=cap(v)
    # Redirect original incoming to v_in, outgoing from v_out.
    split_map_in = {}
    split_map_out = {}
    split_nodes = set()

    # Build a list of transformed node names deterministically
    transformed_names = []  # stable order construction
    name_to_id = {}

    def add_node(name):
        if name not in name_to_id:
            name_to_id[name] = len(transformed_names)
            transformed_names.append(name)
        return name_to_id[name]

    # First declare all split nodes
    for v in node_names:
        cap = node_caps.get(v, None)
        if cap is not None and v not in sources and v != sink:
            vin = f"{v}#in"
            vout = f"{v}#out"
            split_map_in[v] = vin
            split_map_out[v] = vout
            split_nodes.add(v)
            add_node(vin)
            add_node(vout)
        else:
            # unsplit: maps to itself
            split_map_in[v] = v
            split_map_out[v] = v
            add_node(v)

    # Super nodes for supply enforcement as fixed-flow edges
    SUPER_S = "__SUPER_S__"
    SUPER_T = "__SUPER_T__"
    add_node(SUPER_S)
    add_node(SUPER_T)

    # Lower-bound feasibility helper super source/sink
    LB_SS = "__LB_SS__"
    LB_TT = "__LB_TT__"
    add_node(LB_SS)
    add_node(LB_TT)

    # We'll store original edges (after node-split redirection) with lower/upper, and remember
    # which came from original vs internal (cap edges, supply edges, back edge).
    transformed_edges = []  # list of dicts: {u,v,lo,hi,kind,orig:(u0,v0)}
    # kind in {"orig","cap","supply_fix","sink_fix","cycle_back"}

    # Add node-cap edges v_in -> v_out with cap node_caps[v]
    for v in sorted(split_nodes):
        vin = split_map_in[v]
        vout = split_map_out[v]
        cap = float(node_caps[v])
        transformed_edges.append({
            "from": vin, "to": vout, "lo": 0.0, "hi": cap,
            "kind": "cap", "orig": (v, v)
        })

    # Add original edges, redirected through split endpoints
    # Sort deterministically by (from,to)
    for e in sorted(edges, key=lambda x: (x["from"], x["to"])):
        u0 = e["from"]
        v0 = e["to"]
        lo = float(e["lo"])
        hi = float(e["hi"])
        if lo < -TOL or hi < lo - TOL:
            return {"status": "infeasible",
                    "cut_reachable": [],
                    "deficit": {"demand_balance": 0, "tight_nodes": [], "tight_edges": []}}
        u = split_map_out[u0]  # outgoing side
        v = split_map_in[v0]   # incoming side
        transformed_edges.append({
            "from": u, "to": v, "lo": lo, "hi": hi,
            "kind": "orig", "orig": (u0, v0)
        })

    # Add fixed-supply edges: SUPER_S -> s with lo=hi=supply
    total_supply = 0.0
    for s in sorted(sources.keys()):
        val = float(sources[s])
        if val < -TOL:
            return {"status": "infeasible",
                    "cut_reachable": [],
                    "deficit": {"demand_balance": 0, "tight_nodes": [], "tight_edges": []}}
        total_supply += val
        u = SUPER_S
        v = split_map_in[s]  # incoming side of (maybe split) source (we don't split sources; maps to s)
        transformed_edges.append({
            "from": u, "to": v, "lo": val, "hi": val,
            "kind": "supply_fix", "orig": (s, s)
        })

    # Add fixed-demand edge: sink -> SUPER_T with lo=hi=total_supply
    transformed_edges.append({
        "from": split_map_out[sink], "to": SUPER_T,
        "lo": total_supply, "hi": total_supply,
        "kind": "sink_fix", "orig": (sink, sink)
    })

    # Add cycle back edge SUPER_T -> SUPER_S with large capacity (no lower bound)
    transformed_edges.append({
        "from": SUPER_T, "to": SUPER_S, "lo": 0.0, "hi": INF,
        "kind": "cycle_back", "orig": (SUPER_T, SUPER_S)
    })

    # ---------- Lower-bound transformation: build residual graph + imbalances ----------
    n = len(transformed_names)
    id_of = name_to_id
    din = Dinic(n)

    # Track, for each transformed edge, the index of its forward edge in Dinic to recover used capacity.
    edge_handle = []  # (u_id, index_in_adjlist_of_u)
    # Node imbalance B[v]: sum of (+lo at head) and (-lo at tail); we will also fold fixed supplies/demand.
    B = [0.0]*n

    for e in transformed_edges:
        u = id_of[e["from"]]
        v = id_of[e["to"]]
        lo = e["lo"]
        hi = e["hi"]
        cap = max(0.0, hi - lo)  # residual capacity after removing lower bound
        # Add residual edge with cap
        # Remember handle for reconstruction
        ui_len = len(din.g[u])
        din.add_edge(u, v, cap)
        edge_handle.append((u, ui_len, cap, e))  # store initial cap and the edge meta
        # Update imbalance
        if lo > 0.0:
            B[u] -= lo
            B[v] += lo

    # Add edges LB_SS -> v for B[v] > 0 (demand), and v -> LB_TT for B[v] < 0 (supply)
    sum_pos = 0.0
    ss = id_of[LB_SS]
    tt = id_of[LB_TT]
    for name, vid in id_of.items():
        if name in (LB_SS, LB_TT):
            continue
        b = B[vid]
        if b > TOL:
            din.add_edge(ss, vid, b)
            sum_pos += b
        elif b < -TOL:
            din.add_edge(vid, tt, -b)

    # Run max-flow from LB_SS to LB_TT to test feasibility
    flowed = din.max_flow(ss, tt)
    feasible = (flowed + 1e-7 >= sum_pos)  # tiny slack for numeric safety

    if not feasible:
        # Build infeasibility certificate
        reach = din.reachable_from(ss)
        cut_nodes = []
        for name in transformed_names:
            vid = id_of[name]
            if reach[vid]:
                # Map back to original node for reporting (merge split endpoints)
                if name.endswith("#in") or name.endswith("#out"):
                    base = name.split("#")[0]
                else:
                    base = name
                cut_nodes.append(base)
        # Dedup + sort deterministically
        cut_nodes = sorted(sorted(set(cut_nodes)))

        # Demand shortfall
        deficit = max(0.0, sum_pos - flowed)

        # Tight nodes: capped nodes whose internal cap edge is saturated and lie on the cut
        tight_nodes = []
        tight_edges = []
        for (u_id, idx, cap0, e) in edge_handle:
            # forward edge residual capacity is din.g[u_id][idx][1]
            v_id, cap_res, rev = din.g[u_id][idx]
            used = cap0 - cap_res
            if e["kind"] == "cap":
                # if crossing from reachable to reachable? For "tightness", check if used close to capacity
                if used + 1e-9 >= cap0:
                    base = e["orig"][0]
                    # consider node in cut side
                    if reach[u_id] or reach[v_id]:
                        tight_nodes.append(base)
            elif e["kind"] == "orig":
                # if edge crosses cut (reachable -> not reachable) and has zero residual
                crosses = reach[u_id] and (not reach[v_id])
                if crosses and cap_res <= TOL:
                    # Report this original edge as tight
                    tight_edges.append({
                        "from": e["orig"][0],
                        "to": e["orig"][1],
                        "flow_needed": 0  # We do not compute per-edge needed; present overall deficit
                    })

        # Dedup, stable sort
        seen = set()
        tn = []
        for v in tight_nodes:
            if v not in seen:
                seen.add(v)
                tn.append(v)
        tn = sorted(tn)

        # Dedup edges by (from,to)
        seen_e = set()
        te = []
        for ed in tight_edges:
            key = (ed["from"], ed["to"])
            if key not in seen_e:
                seen_e.add(key)
                te.append(ed)
        te = sorted(te, key=lambda x: (x["from"], x["to"]))

        out = {
            "status": "infeasible",
            "cut_reachable": cut_nodes,
            "deficit": {
                "demand_balance": float(deficit),
                "tight_nodes": tn,
                "tight_edges": te
            }
        }
        return out

    # If feasible: the feasible circulation exists. Reconstruct flows on original edges.
    # The actual flow on each transformed edge = lo + used (where used = initial_cap - residual_cap)
    flow_on_transformed = []
    for (u_id, idx, cap0, e) in edge_handle:
        v_id, cap_res, rev = din.g[u_id][idx]
        used = cap0 - cap_res
        f = e["lo"] + max(0.0, used)
        flow_on_transformed.append((e, f))

    # Aggregate flows for original (pre-split) edges only
    per_edge_flow = []
    for (e, f) in flow_on_transformed:
        if e["kind"] == "orig":
            u0, v0 = e["orig"]
            # Drop tiny negatives
            if f < TOL:
                continue
            per_edge_flow.append({"from": u0, "to": v0, "flow": float(f)})

    # Sort flows deterministically
    per_edge_flow.sort(key=lambda x: (x["from"], x["to"]))

    out = {
        "status": "ok",
        "max_flow_per_min": float(sum(sources.values())),  # all supplies must be delivered to sink
        "flows": per_edge_flow
    }
    return out


def main():
    data = json.load(sys.stdin)
    res = solve_belts(data)
    json.dump(res, sys.stdout, separators=(",", ":"))


if __name__ == "__main__":
    main()
