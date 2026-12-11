import numpy as np
from darvas_rs_port import LIVE, pf3, isdv, rsof
for th in (80, 85, 90, 95):
    s = [x for x in LIVE if not isdv(x) or (rsof(x) or 0) >= th]
    R = [pf3(s, 0.6, seed=i) for i in range(10)]
    print(f"Darvas only when RS {th}+   CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr  worst seed {min(r['cagr'] for r in R):5.1f}%", flush=True)
