## Prereqs
- Python 3.11+
- Part A: `pip install scipy numpy`
- Part B: no extra packages

Repo layout:
```bash
part2_assignment/
├─ factory/
│  └─ main.py              # executable: reads JSON from stdin, writes JSON to stdout
├─ belts/
│  └─ main.py              # executable: reads JSON from stdin, writes JSON to stdout
├─ tests/
│  ├─ test_factory.py
│  └─ test_belts.py
├─ verify_factory.py       # (optional) validation helper
├─ verify_belts.py         # (optional) validation helper
├─ gen_factory.py          # (optional) test case generator
├─ gen_belts.py            # (optional) test case generator
├─ run_samples.py
├─ README.md               # design note (1–2 pages)
└─ RUN.md                  # exact run commands
```

## Run Part A (Factory)

Assuming `factory/input.json` exists:
```bash
python factory/main.py < factory/input.json > factory/output.json
```

## Run Part B (Belts)

Assuming `belts/input.json` exists:
```bash
python belts/main.py < belts/input.json > belts/output.json

```

## Generate Testcases

1. Factory

Generate N deterministic cases
```bash
python gen_factory.py --outdir tests/factory_cases --count 20 --seed 123
```

2. Belts
Generate N cases with 40% infeasible by design
```bash
python gen_belts.py --outdir tests/belts_cases --count 20 --seed 123 --infeasible-ratio 0.4
```

## Validate Solutions
1. Factory (solver-independent feasibility + local optimality check)

```bash
FACTORY_CMD="python factory/main.py" \
python verify_factory.py --indir tests/factory_cases
```

2. Belts (independent lower-bound feasibility oracle + checks)

```bash
BELTS_CMD="python belts/main.py" \
python verify_belts.py --indir tests/belts_cases
```
