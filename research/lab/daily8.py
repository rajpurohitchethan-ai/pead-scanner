"""Loader for the 8-year daily history (research-daily branch): back-adjusts splits / bonuses, caches to a pickle."""
import csv, glob, gzip, json, os, pickle
import numpy as np

SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
DATA = SD + '/daily8/candles'
DATA2 = SD + '/daily8/candles2'          # dailyfix run: symbols whose page ISIN was pre-split
CACHE = SD + '/daily8/series.pkl'
# overnight ratio (open / previous close) that looks like a split or bonus rather than news
CA_RATIOS = (1 / 2, 1 / 3, 2 / 3, 1 / 4, 1 / 5, 1 / 10, 1 / 2.5, 3 / 4, 1 / 1.5, 1 / 6, 1 / 8, 4 / 5)


def _split_like(r):
    return any(abs(r / x - 1) < 0.06 for x in CA_RATIOS)


def load():
    if os.path.exists(CACHE):
        return pickle.load(open(CACHE, 'rb'))
    out, events = {}, []
    for f in sorted(glob.glob(DATA + '/*.csv.gz')) + sorted(glob.glob(DATA2 + '/*.csv.gz')):
        sym = os.path.basename(f)[:-7]
        rows = []
        with gzip.open(f, 'rt') as fh:
            for ts, o, h, l, c, v in csv.reader(fh):
                rows.append((f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}", float(o), float(h), float(l), float(c), float(v)))
        rows.sort()
        if len(rows) < 150:
            continue
        d = [r[0] for r in rows]
        a = np.array([r[1:] for r in rows], dtype=float)         # o h l c v
        # drop one-bar glitches (AURUM, TIL, SEJALLTD: a close at 1-5% of its neighbours, back the next day)
        keep = np.ones(len(a), bool)
        for i in range(1, len(a) - 1):
            p, x, n = a[i - 1, 3], a[i, 3], a[i + 1, 3]
            if p > 0 and n > 0 and (x / p < 0.5 or x / p > 2) and 0.7 < n / p < 1.4:
                keep[i] = False
        if not keep.all():
            events.append((sym, 'glitch bars', int((~keep).sum())))
            a = a[keep]; d = [x for x, k in zip(d, keep) if k]
        # back-adjust split / bonus gaps (prices x ratio, volumes / ratio, before the event)
        for i in range(len(a) - 1, 0, -1):
            prev_c, o_ = a[i - 1, 3], a[i, 0]
            if prev_c <= 0:
                continue
            r = o_ / prev_c
            # Upstox candles are already split-adjusted (29 left in 1,100 stocks); what is left is mostly demergers
            # (SIEMENS, RAYMOND, ABFRL, SKFINDIA): treat a gap that looks like a split, or any 40%+ overnight drop
            # that stays down for the next 5 sessions, as a corporate action.
            stays = np.median(a[i:i + 5, 3]) / prev_c < 0.8
            if r < 0.75 and (_split_like(r) or r < 0.6) and a[i, 3] / prev_c < 0.8 and stays:
                a[:i, :4] *= r
                a[:i, 4] /= r
                events.append((sym, d[i], round(r, 3)))
        out[sym] = (d, a)
    pickle.dump((out, events), open(CACHE, 'wb'))
    return out, events


if __name__ == '__main__':
    s, ev = load()
    print(len(s), 'series;', len(ev), 'split / bonus adjustments, e.g.', ev[:8])
