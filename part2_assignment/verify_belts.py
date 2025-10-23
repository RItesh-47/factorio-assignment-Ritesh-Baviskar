#!/usr/bin/env python3
"""
Validator for belts/main.py.

Usage:
  BELTS_CMD="python belts/main.py" python verify_belts.py --indir tests/belts_cases
or
  python verify_belts.py --indir tests/belts_cases --cmd "python belts/main.py"
"""
import os, sys, json, glob, shlex, argparse, subprocess
from collections import defaultdict, deque
import math

TOL = 1e-9
INF = 10**18

# Deterministic Dinic (validator copy) --------
class Dinic:
    __slots__ = ("n","g","level","it")
    def __init__(self, n): self.n, self.g, self.level, self.it = n, [[] for _ in range(n)], [0]*n, [0]*n
    def add_edge(self,u,v,cap):
        self.g[u].append([v,cap,len(self.g[v])])
        self.g[v].append([u,0.0,len(self.g[u])-1])
    def bfs(self,s,t):
        self.level = [-1]*self.n
        q = deque([s]); self.level[s]=0
        while q:
            u=q.popleft()
            for v,cap,rev in self.g[u]:
                if cap>TOL and self.level[v]<0:
                    self.level[v]=self.level[u]+1
                    if v==t: return True
                    q.append(v)
        return self.level[t]>=0
    def dfs(self,u,t,f):
        if u==t: return f
        gi=self.g[u]
        for i in range(self.it[u],len(gi)):
            self.it[u]=i
            v,cap,rev=gi[i]
            if cap>TOL and self.level[u]+1==self.level[v]:
                ret=self.dfs(v,t,f if f<cap else cap)
                if ret>TOL:
                    gi[i][1]-=ret
                    self.g[v][rev][1]+=ret
                    return ret
        return 0.0
    def max_flow(self,s,t):
        flow=0.0
        while self.bfs(s,t):
            self.it=[0]*self.n
            while True:
                pushed=self.dfs(s,t,INF)
                if pushed<=TOL: break
                flow+=pushed
        return flow

# --------- Independent oracle: lower-bound feasibility only ---------
def lb_feasible(inp):
    edges = inp.get("edges",[])
    sources = inp.get("sources",{})
    sink = inp["sink"]
    node_caps = inp.get("node_caps",{})

    # collect nodes
    nodes=set([sink]); [nodes.update([e["from"],e["to"]]) for e in edges]; nodes.update(sources.keys())
    nodes=sorted(nodes)

    # split mapping
    split_in, split_out = {}, {}
    names=[]; id_of={}
    def add(name):
        if name not in id_of:
            id_of[name]=len(names); names.append(name)
        return id_of[name]

    for v in nodes:
        cap = node_caps.get(v, None)
        if cap is not None and v not in sources and v != sink:
            vin, vout = f"{v}#in", f"{v}#out"
            split_in[v], split_out[v] = vin, vout
            add(vin); add(vout)
        else:
            split_in[v]=split_out[v]=v
            add(v)

    SUPER_S, SUPER_T = "__SUPER_S__", "__SUPER_T__"
    LB_SS, LB_TT = "__LB_SS__", "__LB_TT__"
    add(SUPER_S); add(SUPER_T); add(LB_SS); add(LB_TT)

    transformed=[]
    # caps
    for v in sorted(node_caps):
        if v in sources or v==sink: continue
        transformed.append({"from": f"{v}#in","to":f"{v}#out","lo":0.0,"hi":float(node_caps[v])})

    # orig edges
    for e in sorted(edges, key=lambda x:(x["from"],x["to"])):
        transformed.append({
            "from": split_out[e["from"]], "to": split_in[e["to"]],
            "lo": float(e["lo"]), "hi": float(e["hi"])
        })

    B_total=0.0
    for s, val in sorted(sources.items()):
        v = split_in[s]
        transformed.append({"from": SUPER_S, "to": v, "lo": float(val), "hi": float(val)})
        B_total += float(val)
    transformed.append({"from": split_out[sink], "to": SUPER_T, "lo": B_total, "hi": B_total})
    transformed.append({"from": SUPER_T, "to": SUPER_S, "lo": 0.0, "hi": INF})

    n=len(names); G=Dinic(n); B=[0.0]*n
    def idx(name): return id_of[name]

    for e in transformed:
        u,v = idx(e["from"]), idx(e["to"])
        lo,hi = e["lo"], e["hi"]
        if lo<-TOL or hi<lo-TOL: return False
        cap = max(0.0, hi-lo)
        G.add_edge(u,v,cap)
        if lo>0: B[u]-=lo; B[v]+=lo

    ss,tt = idx(LB_SS), idx(LB_TT)
    sum_pos=0.0
    for name, vid in id_of.items():
        if name in (LB_SS, LB_TT): continue
        b=B[vid]
        if b>TOL: G.add_edge(ss, vid, b); sum_pos+=b
        elif b<-TOL: G.add_edge(vid, tt, -b)

    flow=G.max_flow(ss,tt)
    return (flow + 1e-7 >= sum_pos)

# --------- Run user solver ---------
def run_solver(cmd, infile, timeout=3):
    cmdline = f'{cmd} < {shlex.quote(infile)}'
    cp = subprocess.run(cmdline, shell=True, capture_output=True, text=True, timeout=timeout)
    if cp.returncode != 0:
        raise RuntimeError(f"solver exit {cp.returncode}\nstderr:\n{cp.stderr}\nstdout:\n{cp.stdout}")
    try:
        return json.loads(cp.stdout.strip())
    except json.JSONDecodeError as e:
        raise RuntimeError(f"invalid JSON: {e}\nstdout:\n{cp.stdout}\nstderr:\n{cp.stderr}")

# --------- Feasibility checks on status=ok ---------
def verify_ok(inp, out):
    edges = inp["edges"]
    sources = inp.get("sources",{})
    sink = inp["sink"]
    node_caps = inp.get("node_caps",{})

    # map input edges
    key = lambda e:(e["from"], e["to"])
    Emap = {key(e): (float(e["lo"]), float(e["hi"])) for e in edges}

    # reported flows list -> map; default 0 for missing
    flows = out.get("flows", [])
    F = defaultdict(float)
    for f in flows:
        u,v = f["from"], f["to"]
        F[(u,v)] += float(f["flow"])

    # 1) edge bounds
    for (u,v), (lo,hi) in Emap.items():
        f = F.get((u,v), 0.0)
        if f < lo - 1e-9 or f > hi + 1e-9:
            raise AssertionError(f"edge ({u}->{v}) flow {f} violates [{lo},{hi}]")

    # 2) node conservation
    inflow = defaultdict(float)
    outflow = defaultdict(float)
    for (u,v), f in F.items():
        inflow[v] += f
        outflow[u] += f

    total_supply = sum(float(x) for x in sources.values())
    # internal nodes (not sources/sink) must have in==out
    nodes=set([sink]); [nodes.update([e["from"],e["to"]]) for e in edges]; nodes.update(sources.keys())
    for n in nodes:
        if n in sources:
            # outflow - inflow must equal supply
            if abs((outflow[n]-inflow[n]) - float(sources[n])) > 1e-7:
                raise AssertionError(f"source {n} conservation fail")
        elif n == sink:
            if abs((inflow[n]-outflow[n]) - total_supply) > 1e-7:
                raise AssertionError("sink demand not matched")
        else:
            if abs(inflow[n]-outflow[n]) > 1e-7:
                raise AssertionError(f"node {n} not balanced")

    # 3) node caps (throughput) for capped nodes (non-source/sink)
    for v, cap in node_caps.items():
        if v in sources or v==sink: continue
        cap=float(cap)
        # throughput equals both in and out at balanced internal nodes
        th_in = inflow[v]
        th_out = outflow[v]
        th = max(th_in, th_out)
        if th > cap + 1e-9:
            raise AssertionError(f"node cap violated at {v}: {th} > {cap}")

    # 4) total flow
    mf = float(out.get("max_flow_per_min", -1))
    if abs(mf - total_supply) > 1e-7:
        raise AssertionError(f"max_flow_per_min mismatch: {mf} vs total supply {total_supply}")

# --------- Main ---------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--indir", type=str, default="tests/belts_cases")
    ap.add_argument("--cmd", type=str, default=os.environ.get("BELTS_CMD", "python belts/main.py"))
    ap.add_argument("--timeout", type=int, default=3)
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(args.indir, "*.json")))
    if not files:
        print(f"No JSON files in {args.indir}", file=sys.stderr)
        sys.exit(2)

    fails=0; total=0
    for fn in files:
        total += 1
        try:
            inp = json.loads(open(fn).read())
        except Exception as e:
            print(f"[FAIL] {os.path.basename(fn)}: bad JSON → {e}")
            fails += 1
            continue

        # Independent feasibility oracle
        oracle_feas = lb_feasible(inp)

        try:
            out = run_solver(args.cmd, fn, timeout=args.timeout)
        except Exception as e:
            print(f"[FAIL] {os.path.basename(fn)}: solver error → {e}")
            fails += 1
            continue

        status = out.get("status")
        if status not in ("ok","infeasible"):
            print(f"[FAIL] {os.path.basename(fn)}: bad status={status}")
            fails += 1
            continue

        if oracle_feas:
            if status != "ok":
                print(f"[FAIL] {os.path.basename(fn)}: oracle=feasible, solver={status}")
                fails += 1
                continue
            try:
                verify_ok(inp, out)
            except AssertionError as ae:
                print(f"[FAIL] {os.path.basename(fn)}: {ae}")
                fails += 1
                continue
            print(f"[PASS] {os.path.basename(fn)}")
        else:
            if status != "infeasible":
                print(f"[FAIL] {os.path.basename(fn)}: oracle=infeasible, solver={status}")
                fails += 1
                continue
            # basic shape checks for infeasible are implicit; oracle already says infeasible
            print(f"[PASS] {os.path.basename(fn)}")

    if fails:
        print(f"\n{total-fails}/{total} passed, {fails} failed")
        sys.exit(1)
    else:
        print(f"\nAll {total} testcases passed!!")
        sys.exit(0)

if __name__ == "__main__":
    from collections import deque
    main()
