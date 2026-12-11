"""'Catch it early' for Darvas: buy the close of the 4% screen day itself (momentum burst) instead of waiting
for the pullback to the 10 EMA. Stage 2, NIFTY 500 above its 50 EMA, stop under the 4% day's low (risk <= 10%)."""
import pickle, numpy as np
import lab8, pead_plus as pp
L = lab8.build(); F = L['F']; MK = L['MK']
rows = []
for sym, f in F.items():
    o, h, l, c, v = (list(f[k]) for k in ('o', 'h', 'l', 'c', 'v'))
    s50, s150, s200 = f['s50'], f['s150'], f['s200']
    last = -99
    for i in range(220, len(c) - 1):
        if not MK.get(f['d'][i]): continue
        if not pp.darvas_hit(o, h, l, c, v, i): continue
        st2 = c[i] > s50[i] > s150[i] > s200[i] and s200[i] > s200[i - 20]
        if h[i] - l[i] < 0.01 * c[i]: continue            # locked at the upper circuit: no sellers, cannot buy
        stop = min(l[i] * 0.995, c[i] - f['atr'][i]); risk = (c[i] - stop) / c[i] * 100
        if f['to20'][i] < 5: continue
        row = dict(sym=sym, t=i, date=f['d'][i], e=c[i], s=stop, risk=risk, st2=st2, rsp=f['rsp'][i],
                   volx=v[i] / f['v50'][i - 1] if f['v50'][i - 1] else None, gap=o[i] / c[i - 1] - 1, ext=c[i] / s50[i] - 1,
                   nearhi=c[i] / max(h[max(0, i - 250):i]) - 1, again=i - last < 20)
        last = i
        if 0 < risk <= 10:
            for rule in ('darvas', 'owner', 'owner_run3R', 'owner_slow', 'ema50'):
                x = lab8.exit_sim(f, i, c[i], stop, rule); row[rule] = x[0] if x else None
            rows.append(row)
pickle.dump(rows, open(lab8.SD + '/s8/hitday_rows.pkl', 'wb'))
print(len(rows), '4% screen days with risk <= 10% (market OK, liquid)')
for rule in ('darvas', 'owner', 'owner_run3R', 'owner_slow', 'ema50'):
    print(f" exit {rule}")
    print(lab8.line('  every 4% day', rows, key=rule))
    print(lab8.line('  Stage 2 only', [r for r in rows if r['st2']], key=rule))
    print(lab8.line('  Stage 2, first hit in 20 days', [r for r in rows if r['st2'] and not r['again']], key=rule))
    print(lab8.line('  Stage 2, risk <= 6%', [r for r in rows if r['st2'] and r['risk'] <= 6], key=rule))
    print(lab8.line('  Stage 2, volume 3x+', [r for r in rows if r['st2'] and (r['volx'] or 0) >= 3], key=rule))
    print(lab8.line('  Stage 2, RS 80+', [r for r in rows if r['st2'] and (r['rsp'] or 0) >= 80], key=rule))
