# Research lab (copied from the Claude session scratchpad, 11 Dec 2026)

Scripts behind every backtest number in AGENTS.md. They were written for a scratchpad at
`/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad`: set `SD` in `daily8.py`, `lab8.py` and the `.sh` files to your own folder first.

Data (not in git, rebuild it):
1. `daily8/candles`  = the `research-daily` branch candles; `daily8/candles2` = the `research-daily2` branch (see `run8y.sh`).
2. `python3 daily8.py` builds `daily8/series.pkl` (split/bonus back-adjusted, 2018-2026).
3. `s8/lab8.py` -> `lab8.build()` builds the feature cache (EMAs, SMAs, ATR, RS percentile `rsp`, 20-day turnover `to20`, market flag `MK`).
   `lab8.exit_sim(f, t, entry, stop, rule)` replays one trade ('darvas', 'owner_run3R' = live PEAD exit, 'ema20', ...); `lab8.COST` = round-trip cost % (use 0.6).
4. Account simulator: `s8/gemini_tests2.py` -> `pf3(signals, cost, seed=...)` returns cagr / dd / rec (2024-26). `LIVE` = the live signal set (PEAD, PEG, Darvas 4%, Darvas pullback `DVP`).
   Always judge a change on the 10-seed account result, not on per-trade R alone.

Helper scripts: `bump.sh OLD NEW` (version lockstep), `push.sh "msg"` (commit + guarded push from a shallow clone).
Latest studies: `s8/strength_deck.py` (52-week-high tight base), `s8/atr_stop.py` + `atr_port.py` (ATR stops), `s8/zone_test.py` (2.5% zone), `s8/darvas_rs_port*.py` (RS 90+ preference).
