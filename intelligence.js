(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const S = { data: null, tab: 'setups', q: '', liquid: true, sort: 'conviction', bucket: 'ALL', open: new Set() };

  // ---------- storage (per-viewer conveniences only) ----------
  const store = {
    get(k, d) { try { const v = localStorage.getItem('pead.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem('pead.' + k, JSON.stringify(v)); } catch { /* storage unavailable */ } },
  };

  // ---------- formatting ----------
  const num = v => (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) ? null : Number(v);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const pct = (v, d = 1) => { const n = num(v); return n === null ? '—' : `${n > 0 ? '+' : ''}${n.toFixed(d)}%`; };
  const cls = v => { const n = num(v); return n === null ? '' : n > 0 ? 'up' : n < 0 ? 'down' : ''; };
  // 2.5.3: when the filing has no last-year column (common on BSE), show the
  // quarter-on-quarter numbers under an honest heading instead of dashes.
  // 2.9.4: a loss on either side has no ordinary % change; say what happened.
  const PAT_STATE = { TURNAROUND: ['Turnaround', 'up'], DETERIORATION: ['Profit → loss', 'down'],
    LOSS_NARROWING: ['Loss narrowed', 'up'], LOSS_WIDENING: ['Loss widened', 'down'], LOSS_FLAT: ['Loss, flat', ''] };
  const patCell = (v, status) => {
    const st = PAT_STATE[status];
    return st ? `<span class="big ${st[1]}">${st[0]}</span>` : `<span class="big ${cls(v)}">${pct(v)}</span>profit`;
  };
  const resultFact = (it, m) => {
    if (it.halfYearOnly && num(it.revenueYoY) === null && num(m.revenueQoQ) === null) {
      return `<div class="fact"><h3>Result</h3><p class="note">Half-year figures only: this filing has no quarter-only numbers, so there is nothing to compare quarter by quarter.</p></div>`;
    }
    const yoy = num(it.revenueYoY) !== null || num(it.patYoY) !== null || !!PAT_STATE[it.patYoYStatus];
    const qRev = num(m.revenueQoQ), qPat = num(m.patQoQ ?? it.patQoQ);
    const useQ = !yoy && (qRev !== null || qPat !== null || !!PAT_STATE[m.patQoQStatus]);
    const bps = num(m.changeBps);
    const mBasis = bps === null ? '' : (useQ || m.basis !== 'QoQ') ? '' : ' vs last qtr';
    const margin = bps !== null ? `, margin ${bps > 0 ? '+' : ''}${bps} bps${mBasis}` : '';
    if (useQ) {
      return `<div class="fact"><h3>Result vs last quarter</h3><p><span class="big ${cls(qRev)}">${pct(qRev)}</span>revenue</p>
          <p>${patCell(qPat, m.patQoQStatus)}${margin}</p><p class="note">Year-ago figures not in the filing yet</p></div>`;
    }
    return `<div class="fact"><h3>Result vs last year</h3><p><span class="big ${cls(it.revenueYoY)}">${pct(it.revenueYoY)}</span>revenue</p>
          <p>${patCell(it.patYoY, it.patYoYStatus)}${margin}</p></div>`;
  };
  // 2.9.5: TradingView's embeddable chart, loaded only when opened. NSE
  // symbols are blocked in embeds, so it shows the BSE listing (end of day).
  const tvChart = it => {
    const sym = P(it).links?.tvEmbed;
    return sym ? `<details class="tvd" data-tv="${esc(sym)}"><summary>Interactive chart <span class="nm">TradingView · BSE, end of day</span></summary><div class="tvbox"></div></details>` : '';
  };
  const loadTv = d => {
    const box = d.querySelector('.tvbox');
    if (!box || box.dataset.loaded) return;
    box.dataset.loaded = '1';
    const dark = (document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')) === 'dark';
    const c = document.createElement('div'); c.className = 'tradingview-widget-container'; c.style.height = '100%';
    const w = document.createElement('div'); w.className = 'tradingview-widget-container__widget'; w.style.height = 'calc(100% - 22px)';
    const cp = document.createElement('div'); cp.className = 'tradingview-widget-copyright';
    cp.innerHTML = '<a href="https://www.tradingview.com/" rel="noopener nofollow" target="_blank">Chart by TradingView</a>';
    const sc = document.createElement('script');
    sc.src = 'https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js'; sc.async = true;
    sc.text = JSON.stringify({ symbol: d.dataset.tv, interval: 'D', timezone: 'Asia/Kolkata', theme: dark ? 'dark' : 'light',
      style: '1', locale: 'en', autosize: true, hide_side_toolbar: true, allow_symbol_change: false, save_image: false,
      calendar: false, support_host: 'https://www.tradingview.com' });
    c.append(w, cp, sc); box.appendChild(c);
  };
  document.addEventListener('toggle', e => { if (e.target.classList?.contains('tvd') && e.target.open) loadTv(e.target); }, true);
  const inr = (v, d = 2) => { const n = num(v); return n === null ? '—' : '₹' + n.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }); };
  const cr = v => { const n = num(v); if (n === null) return '—'; return n >= 1000 ? `₹${Math.round(n).toLocaleString('en-IN')} Cr` : `₹${n.toFixed(n >= 10 ? 0 : 1)} Cr`; };
  const x = v => { const n = num(v); return n === null ? '—' : `${n.toFixed(2)}x`; };
  const dt = v => { if (!v) return '—'; const d = new Date(String(v).slice(0, 10) + 'T00:00:00'); return Number.isNaN(+d) ? '—' : d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short' }); };
  const daysTo = v => { if (!v) return null; const d = new Date(String(v).slice(0, 10) + 'T00:00:00'); const t = new Date(); t.setHours(0, 0, 0, 0); return Math.round((d - t) / 864e5); };

  // ---------- vocabulary ----------
  const SIGNAL = {
    ENTRY_EARLY: ['Early entry triggered', 'go'], ENTRY_PULLBACK: ['Pullback entry triggered', 'go'],
    ENTRY_BREAKOUT: ['Breakout entry triggered', 'go'], ENTRY_TRIGGERED: ['In trade: entry triggered', 'go'], NEAR_ENTRY: ['Near entry', 'go'],
    PULLBACK_ZONE: ['In pullback zone', 'go'], WATCH: ['No entry yet, base forming', 'watch'],
    EXTENDED: ['Ran too far: wait for a dip', 'watch'], RISK_TOO_WIDE: ['Stop more than 10% away', 'watch'],
    WAIT_CONCALL: ['Waiting for concall', 'watch'], BELOW_MCAP: ['Below ₹1,000 Cr: not tradable', 'no'], SURVEILLANCE: ['Exchange surveillance: no entry', 'no'],
    NO_ENTRY: ['No entry', 'no'], DATA_PENDING: ['Data pending', 'pending'],
    WAIT_REACTION: ['Awaiting reaction session', 'pending'], WAIT_RESULT: ['Awaiting result', 'pending'],
  };
  const sig = it => SIGNAL[it.plus?.plan?.signal || it.entrySignal] || [String(it.entrySignal || '—').replace(/_/g, ' ').toLowerCase(), 'pending'];
  const BUCKET_TONE = { CONFIRMATION: 'go', RE_PEAD: 'go', FRESH_PEAD: 'go', NO_CONFIRMATION: 'bad', WATCH_CONFIRM: 'good', WATCH_REPEAD: 'warn', WATCH_FRESH: '', PENDING: '' };
  const TAIL_TONE = { STRONG: 'good', POSITIVE: 'good', NEUTRAL: '', WEAK: 'bad' };
  const STRENGTH = { STRONG: ['Strong earnings', 'good'], 'AVERAGE+': ['Decent earnings', 'good'], AVERAGE: ['Average earnings', 'warn'], WEAK: ['Weak earnings', 'bad'] };

  // ---------- data access ----------
  const P = it => it.plus || {};
  const px = it => P(it).price || {};
  const liquidOk = it => P(it).liquidity?.pass !== false;
  const declared = () => (S.data?.items || []).filter(it => it.resultsReleased);
  const upcoming = () => (S.data?.items || []).filter(it => !it.resultsReleased);
  const matches = it => {
    if (!S.q) return true;
    const h = [it.symbol, it.name, it.sector, it.industry, P(it).sectorKey, ...(P(it).themes || [])].join(' ').toLowerCase();
    return h.includes(S.q.toLowerCase());
  };

  // ---------- chart: price + 21 EMA + reaction marker + plan levels ----------
  // 2.9.146 (owner, 13 Dec: "why can't I see chart"): `ov` draws a trade's own lines (entry, stop now, target,
  // the buy day) in place of the screener plan, for My trades and the Darvas watch list. Display only.
  // 2.9.147 (owner, 13 Dec: "All three"): `big` draws the full-width chart (tap any chart): 10/20/50 EMA lines from
  // the engine's emaSeed (exact), dates under the price and the level prices on the right. Display only.
  const EMA_COL = { 10: 'var(--e10)', 20: 'var(--e20)', 50: 'var(--e50)' };
  function emaLine(closes, n, seed) {
    const a = 2 / (n + 1), out = []; let e = num(seed);
    if (e !== null) { closes.forEach((v, i) => { if (i > 0 && v !== null) e = a * v + (1 - a) * e; out.push(e); }); return out; }
    for (let i = 0; i < closes.length; i++) {                // no seed (chart built before 2.9.147): start after n closes
      const v = closes[i];
      if (e === null) { if (i >= n - 1) { const w = closes.slice(i - n + 1, i + 1); if (w.every(x => x !== null)) e = w.reduce((x, y) => x + y, 0) / n; } }
      else if (v !== null) e = a * v + (1 - a) * e;
      out.push(e);
    }
    return out;
  }
  const bigW = () => Math.round(Math.min(920, Math.max(320, (window.innerWidth || 700) - 48)));   // 1:1 on a phone, so labels stay readable
  function chart(it, h = 120, ov = null, big = false) {
    const c = P(it).chart;
    const closes = (c?.close || []).map(num);
    if (closes.filter(v => v !== null).length < 5) return '<p class="meta">Price chart pending.</p>';
    const plan = ov || P(it).plan || {};
    const tgt = ov ? num(ov.tgt) : null;
    let bi = null;
    if (ov && ov.mark && c.from && Array.isArray(c.days)) {
      const d0 = new Date(String(c.from).slice(0, 10) + 'T00:00:00'), dm = new Date(String(ov.mark).slice(0, 10) + 'T00:00:00');
      const off = Math.round((dm - d0) / 864e5);
      const k = c.days.findIndex(d => num(d) >= off);
      bi = k >= 0 ? k : null;
    }
    const vols = (c.volume || []).map(num);
    const VB = vols.filter(v => v).length >= 5 ? 22 : 0;     // 2.9.23: volume strip under the price
    const W = big ? bigW() : 340, XB = big ? 16 : 0, RB = big ? 64 : 0, H = h + VB + XB, pad = 6;
    const ema = big ? [] : (c.ema21 || []).map(num);
    const emas = big ? [10, 20, 50].map(n => [n, emaLine(closes, n, (c.emaSeed || {})[n])]) : [];
    const levels = [num(plan.entry), num(plan.sl), tgt].filter(v => v !== null);
    const all = closes.concat(ema).concat(...emas.map(x => x[1])).concat(levels).filter(v => v !== null);
    let lo = Math.min(...all), hi = Math.max(...all);
    if (hi === lo) { hi += 1; lo -= 1; }
    const span = hi - lo; lo -= span * 0.06; hi += span * 0.06;
    const xs = i => pad + i * (W - RB - 2 * pad) / Math.max(1, closes.length - 1);
    const ys = v => h - pad - (v - lo) / (hi - lo) * (h - 2 * pad);
    const path = arr => arr.map((v, i) => v === null ? null : `${xs(i).toFixed(1)},${ys(v).toFixed(1)}`).filter(Boolean).join(' ');
    let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(it.symbol)} price chart">`;
    for (let k = 1; k < 4; k++) svg += `<line x1="0" x2="${W}" y1="${(h * k / 4).toFixed(1)}" y2="${(h * k / 4).toFixed(1)}" stroke="var(--grid)" stroke-width="1"/>`;
    if (VB) {
      const vmax = Math.max(...vols.filter(v => v)), bw = Math.max(1.5, (W - 2 * pad) / closes.length - 1);
      vols.forEach((v, i) => {
        if (!v) return;
        const prior = vols.slice(Math.max(0, i - 20), i).filter(x => x);
        const avg = prior.length >= 5 ? prior.reduce((a, b) => a + b, 0) / prior.length : null;
        const hot = avg && v >= 2 * avg;
        const vh = Math.max(1, v / vmax * (VB - 3));
        svg += `<rect x="${(xs(i) - bw / 2).toFixed(1)}" y="${(H - XB - vh).toFixed(1)}" width="${bw.toFixed(1)}" height="${vh.toFixed(1)}" fill="${hot ? 'var(--act)' : 'var(--ink-3)'}" opacity="${hot ? '.85' : '.35'}"/>`;
      });
    }
    if (num(plan.sl) !== null && num(plan.entry) !== null) {
      const y1 = ys(plan.entry), y2 = ys(plan.sl);
      svg += `<rect x="0" y="${Math.min(y1, y2).toFixed(1)}" width="${W}" height="${Math.abs(y2 - y1).toFixed(1)}" fill="var(--loss)" opacity=".07"/>`;
    }
    const ri = ov ? null : num(c.reactionIndex);
    if (bi !== null) svg += `<line x1="${xs(bi)}" x2="${xs(bi)}" y1="0" y2="${H}" stroke="var(--gain)" stroke-width="1.5" stroke-dasharray="3 3"/>`;
    if (tgt !== null) svg += `<line x1="0" x2="${W}" y1="${ys(tgt).toFixed(1)}" y2="${ys(tgt).toFixed(1)}" stroke="var(--gain)" stroke-width="1.4" stroke-dasharray="5 3"/>`;
    if (ri !== null && ri >= 0 && ri < closes.length) svg += `<line x1="${xs(ri)}" x2="${xs(ri)}" y1="0" y2="${H}" stroke="var(--watch)" stroke-width="1.5" stroke-dasharray="3 3"/>`;
    if (!big) svg += `<polyline points="${path(ema)}" fill="none" stroke="var(--ema)" stroke-width="1.4" stroke-dasharray="4 3"/>`;
    for (const [n, arr] of emas) svg += `<polyline points="${path(arr)}" fill="none" stroke="${EMA_COL[n]}" stroke-width="1.5"/>`;
    svg += `<polyline points="${path(closes)}" fill="none" stroke="var(--price)" stroke-width="1.8" stroke-linejoin="round"/>`;
    if (num(plan.entry) !== null) svg += `<line x1="0" x2="${W}" y1="${ys(plan.entry).toFixed(1)}" y2="${ys(plan.entry).toFixed(1)}" stroke="var(--act)" stroke-width="1.6"/>`;
    if (num(plan.sl) !== null) svg += `<line x1="0" x2="${W}" y1="${ys(plan.sl).toFixed(1)}" y2="${ys(plan.sl).toFixed(1)}" stroke="var(--loss)" stroke-width="1.6"/>`;
    const li = closes.length - 1;
    if (closes[li] !== null) svg += `<circle cx="${xs(li)}" cy="${ys(closes[li])}" r="3.2" fill="var(--price)"/>`;
    if (big) {
      const lab = [[closes[li], 'var(--price)'], [num(plan.entry), 'var(--act)'], [num(plan.sl), 'var(--loss)'], [tgt, 'var(--gain)']].filter(x => x[0] !== null)
        .map(([v, col]) => ({ v, col, y: ys(v) })).sort((a, b) => a.y - b.y);
      for (let k = 1; k < lab.length; k++) if (lab[k].y - lab[k - 1].y < 13) lab[k].y = lab[k - 1].y + 13;     // no overlapping labels
      lab.forEach(l => { svg += `<text x="${W - RB + 4}" y="${(Math.min(h - 2, l.y) + 4).toFixed(1)}" font-size="11" fill="${l.col}" class="n">${esc(inr(l.v))}</text>`; });
      const d0 = c.from ? new Date(String(c.from).slice(0, 10) + 'T00:00:00') : null;
      if (d0 && Array.isArray(c.days) && c.days.length === closes.length)
        [0, Math.round(li / 3), Math.round(li * 2 / 3), li].forEach((i, k) => { const d = new Date(d0.getTime() + num(c.days[i]) * 864e5);
          svg += `<text x="${xs(i).toFixed(1)}" y="${H - 3}" font-size="10" fill="var(--ink-3)" text-anchor="${k === 0 ? 'start' : k === 3 ? 'end' : 'middle'}">${d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}</text>`; });
    }
    svg += '</svg>';
    const legend = `<div class="legend"><span><i></i>Close</span>${big ? emas.filter(x => x[1].some(v => v !== null)).map(([n]) => `<span><i style="background:${EMA_COL[n]}"></i>${n} EMA</span>`).join('') : '<span><i class="lm"></i>21 EMA</span>'}${ri !== null ? '<span><i style="background:var(--watch)"></i>Result day</span>' : ''}${bi !== null ? '<span><i style="background:var(--gain)"></i>Bought</span>' : ''}${num(plan.entry) !== null ? `<span><i class="le"></i>${esc((ov && ov.entryLabel) || 'Entry')}</span>` : ''}${num(plan.sl) !== null ? `<span><i class="ls"></i>${esc((ov && ov.slLabel) || 'Stop')}</span>` : ''}${tgt !== null ? `<span><i style="background:var(--gain)"></i>${esc(ov.tgtLabel || 'Target')}</span>` : ''}${VB ? '<span><i style="background:var(--act)"></i>Volume ≥2x avg</span>' : ''}</div>`;
    if (big) return svg + legend;
    const o = ov ? JSON.stringify({ entry: num(ov.entry), sl: num(ov.sl), tgt, mark: ov.mark || null, entryLabel: ov.entryLabel || null, slLabel: ov.slLabel || null, tgtLabel: ov.tgtLabel || null }) : '';
    return `<div class="chart-tap" role="button" tabindex="0" data-act="big-chart" data-sym="${esc(it.symbol)}" data-ov="${esc(o)}" aria-label="Open the ${esc(it.symbol)} chart full size">${svg}<span class="zoom" aria-hidden="true">⤢ Tap to enlarge</span></div>${legend}`;
  }
  // the full-width chart, opened from any small chart
  function openBig(sym, ovRaw) {
    const it = chartItem(sym); if (!it) return;
    let ov = null; try { ov = ovRaw ? JSON.parse(ovRaw) : null; } catch (e) { ov = null; }
    let box = document.getElementById('bigc');
    if (!box) {
      box = document.createElement('div'); box.id = 'bigc'; box.className = 'bigc'; box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true');
      document.body.appendChild(box);
      box.addEventListener('click', e => { if (e.target === box || e.target.closest('[data-act="big-close"]')) closeBig(); });
      document.addEventListener('keydown', e => { if (e.key === 'Escape' && !box.hidden) closeBig(); });
    }
    const seeded = !!(P(it).chart?.emaSeed);
    box.innerHTML = `<div class="bigc-in"><div class="bigc-h"><b>${esc(sym)}</b> <span class="meta">${esc(it.name || '')}</span><button type="button" class="bigc-x" data-act="big-close" aria-label="Close">✕</button></div>
      ${chart(it, Math.round(Math.min(420, Math.max(230, bigW() * 0.62))), ov, true)}
      <p class="meta">Last ${(P(it).chart?.close || []).length} sessions (about 3½ months) on daily closes.${seeded ? '' : ' The 50 EMA line starts partway in until the next engine run fills its history.'} For a longer view, open the interactive chart below.</p>${tvChart(it)}</div>`;
    box.hidden = false; document.body.classList.add('noscroll');
    const x = box.querySelector('.bigc-x'); if (x) x.focus();
  }
  function closeBig() { const box = document.getElementById('bigc'); if (box) { box.hidden = true; box.innerHTML = ''; } document.body.classList.remove('noscroll'); }

  // 2.9.146: the newest item for a symbol that has a price chart (page or page-more).
  const chartItem = sym => (S.data.items || []).find(x => x.symbol === sym && (P(x).chart?.close || []).length >= 5) || null;
  function tradeChart(p) {
    const it = chartItem(p.symbol);
    if (!it) return '<p class="meta">Price chart pending for this stock.</p>';
    const dv = p.strategy === 'DARVAS', off = ownExit(p), half = !dv || p.halfHit ? null : (num(p.halfTarget) ?? num(p.twoR));
    const tgt = dv ? half : off ? null : (p.oneRHit ? num(p.threeR) : num(p.oneR));
    return `<div class="tchart">${chart(it, 110, { entry: num(p.entryPrice), sl: stopNow(p), tgt, mark: p.entryDate, entryLabel: 'Your entry', slLabel: off ? 'Emergency stop' : 'Stop now',
      tgtLabel: dv ? 'Sell half (+2R)' : p.oneRHit ? '+3R' : '+1R' })}${tvChart(it)}</div>`;
  }
  // ---------- position size ----------
  function sizing(plan) {
    const e = num(plan.entry), s = num(plan.sl);
    const cap = num(store.get('cap', 1000000)), risk = num(store.get('risk', 1));
    if (e === null || s === null || e <= s || !cap || !risk) return '';
    const frac = num(plan.sizeFraction) ?? 1, rf = num(plan.regimeFactor) ?? 1;     // 2.9.109: x the market gauge
    if (rf === 0) return '<p class="qty warn-t">Bear market (gauge): no new trades.</p>';
    if (plan.evidenceBlock) return `<p class="qty warn-t">Watch only: evidence ${evNum(plan.evidence)} (a waiting entry is traded at +2 or more; in 2024-26 these made nothing).</p>`;   // 2.9.112
    if (plan.handsBlock) return '<p class="qty warn-t">Watch only: weak hands since the result (8 years: weak-hands entries made +0.17R a trade against +0.36R to +0.47R, and lost money in 2024-26).</p>';   // 2.9.113
    const fullQty = Math.floor(cap * risk / 100 / (e - s));
    const qty = Math.floor(fullQty * frac * rf);
    if (qty < 1) return '<p class="qty">Risk budget is smaller than one share’s stop distance.</p>';
    const atRisk = qty * (e - s), used = qty * e;
    const why = [plan.stage === 'STARTER' ? 'starter 1/3' : '', plan.rsHalf ? `half size: RS ${Math.round(num(plan.rsRating))} is under 50` : '',
      rf < 1 ? 'mixed market: half size' : rf > 1 ? 'bull market: 1.5x' : ''].filter(Boolean).join(', ');
    const lead = frac * rf !== 1 ? `${qty.toLocaleString('en-IN')} shares (${why}; normal size ${fullQty.toLocaleString('en-IN')})` : `${qty.toLocaleString('en-IN')} shares`;
    const capPct = num(store.get('pcap', 15)) ?? 15, budget = cap * capPct / 100, share = used / cap * 100;
    const over = used > budget;
    return `<p class="qty">${lead} risks ${inr(atRisk, 0)} and uses ${inr(used, 0)} (${share.toFixed(0)}% of capital).</p>
      <p class="qty ${over ? 'warn-t' : ''}">PEAD is the tactical part of the portfolio: keep all open PEAD trades within ${capPct}% of capital (${inr(budget, 0)}). ${over ? `This one trade alone is over that limit; take fewer shares (max ${Math.floor(budget / e).toLocaleString('en-IN')}).` : `This trade uses ${(used / budget * 100).toFixed(0)}% of that budget.`}</p>`;
  }

  // ---------- concall ----------
  const TD_ICON = { ok: '✓', warn: '!', bad: '✗', na: '–' };
  // 2.9.8: QoQ detects the change, YoY confirms it, YTD validates execution.
  function lensBlock(it) {
    const L = P(it).lens;
    if (!L) return '';
    const cell = v => `<td class="r n ${cls(v)}">${pct(v)}</td>`;
    const st = L.profitStatus ? (PAT_STATE[L.profitStatus] || [])[0] : null;
    const prow = st ? `<tr><th>Profit</th>${cell(L.profit.qoq)}<td class="r" colspan="2">${esc(st)}</td></tr>`
      : `<tr><th>Profit</th>${cell(L.profit.qoq)}${cell(L.profit.yoy)}${cell(L.profit.ytd)}</tr>`;
    return `<div class="lens"><table><thead><tr><th></th><th class="r" title="vs last quarter: is it improving now?">QoQ</th><th class="r" title="vs same quarter last year: is it real growth?">YoY</th><th class="r" title="April to date vs last year: is execution consistent?">YTD</th></tr></thead>
      <tbody><tr><th>Revenue</th>${cell(L.revenue.qoq)}${cell(L.revenue.yoy)}${cell(L.revenue.ytd)}</tr>${prow}</tbody></table>
      ${(L.notes || []).length ? `<ul class="lens-notes">${L.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}</div>`;
  }
  const checklistChips = cl => `<div class="td-row">${cl.checks.map(c => `<span class="tdc ${c.status}" title="${esc(c.note)}"><i aria-hidden="true">${TD_ICON[c.status] || '–'}</i>${esc(c.label)}</span>`).join('')}</div>
      <ul class="td-notes">${cl.checks.map(c => `<li><b>${esc(c.label)}:</b> ${esc(c.note)}</li>`).join('')}</ul>`;
  // 2.9.20: is the sector losing favour? (after @SureshKBN)
  const FAV = { IN_FAVOUR: ['In favour', 'go'], NEUTRAL: ['Neutral', ''], OUT_OF_FAVOUR: ['Out of favour', 'watch'],
    DETERIORATING: ['Deteriorating', 'bad'], NOT_ENOUGH: ['Not enough data', 'pending'] };
  const favTag = f => f ? `<span class="tag ${(FAV[f.status] || ['', ''])[1]}" title="${esc(f.note || '')}">${esc((FAV[f.status] || [f.status])[0])}</span>` : '—';
  function favourBlock(f, title = 'Sector favour') {
    if (!f || !(f.signals || []).length) return '';
    return `<div class="td"><div class="td-h"><b>${esc(title)}</b> ${favTag(f)} <span class="meta">${esc(f.note)}</span></div>
      ${checklistChips({ checks: f.signals })}<p class="meta"><b>Fundamentals:</b> ${esc(f.fundamentalsNote || '—')} Out of favour is not the same as fundamentals deteriorating.</p></div>`;
  }
  function sectorFavourLine(it) {
    const f = P(it).favour;
    if (!f || f.status === 'NOT_ENOUGH') return '';
    const sec = (S.data.sectors || []).find(r => r.sector === f.sector);
    return favourBlock(sec?.favour, `Sector favour: ${f.sector}`).replace('<ul class="td-notes">', '<details class="td-more"><summary>What each signal found</summary><ul class="td-notes">').replace(/<\/ul><p class="meta">/, '</ul></details><p class="meta">');
  }
  // 2.9.23: one folded row for the sector-level blocks (they repeat across every
  // stock of a sector); the company's own execution line stays visible.
  function sectorCompact(it) {
    const name = P(it).sectorKey, sec = (S.data.sectors || []).find(r => r.sector === name);
    const cl = sec?.checklist, fav = P(it).favour, ex = P(it).execution, rs = P(it).rsSector;
    if (!cl && !fav && !rs) return '';
    const EX = { AHEAD: ['Ahead of sector', 'go'], BEHIND: ['Behind sector', 'bad'], MIXED: ['In line / mixed', 'watch'] };
    const e = ex?.label ? EX[ex.label] : null;
    const pills = [cl && cl.measured ? `<span class="tag">Checklist ${cl.score}/${cl.measured}</span>` : '',
      fav && fav.status !== 'NOT_ENOUGH' ? favTag(fav) : '', e ? `<span class="tag ${e[1]}">${e[0]}</span>` : ''].filter(Boolean).join(' ');
    return `${rsLine(it)}<details class="td sect-c"><summary><b>Sector</b> <span class="meta">${esc(name || '—')}</span> ${pills}</summary>
      ${sectorFavourLine(it)}${sectorChecklist(it)}</details>`;
  }
  // 2.9.23: relative strength against the stock's own sector index (1 week / 1 month).
  function rsLine(it, r = P(it).rsSector) {
    if (!r) return '';
    const cell = (st, ix, rs) => `<b class="${cls(rs)}">${rs === null || rs === undefined ? '—' : (num(rs) > 0 ? '+' : '') + num(rs).toFixed(1) + ' pp'}</b> <span class="meta">(stock ${pct(st)}, index ${pct(ix)})</span>`;
    return `<p class="rsline"><b>Strength vs ${esc(r.index)}</b><br>1 week ${cell(r.stock1w, r.index1w, r.rs1w)} · 1 month ${cell(r.stock1m, r.index1m, r.rs1m)}</p>`;
  }
  function sectorChecklist(it) {
    const sec = (S.data.sectors || []).find(r => r.sector === P(it).sectorKey), cl = sec?.checklist, ex = P(it).execution;
    if (!cl) return '';
    const EX = { AHEAD: ['Ahead of sector', 'go'], BEHIND: ['Behind sector', 'bad'], MIXED: ['In line / mixed', 'watch'] };
    const e = ex?.label ? EX[ex.label] : null;
    return `<div class="td"><div class="td-h"><b>Sector checklist</b> <span class="meta">${esc(P(it).sectorKey)}: ${cl.score} of ${cl.measured} measured pass (5 questions; ${cl.reported} liquid ${cl.reported === 1 ? 'company has' : 'companies have'} reported)</span></div>
      ${checklistChips(cl).replace('<ul class="td-notes">', '<details class="td-more"><summary>What each question found</summary><ul class="td-notes">').replace(/<\/ul>$/, '</ul></details>')}
      ${ex ? `<p class="note"><b>Company execution:</b> ${e ? `<span class="tag ${e[1]}">${e[0]}</span> ` : ''}${esc(ex.note)} A strong sector does not make every stock a winner.</p>` : ''}</div>`;
  }
  function topDownStrip(it) {
    const td = P(it).topDown;
    if (!td || !(td.checks || []).length) return '';
    return `<div class="td" aria-label="Top-down check: ${td.passed} of ${td.checks.length} pass">
      <div class="td-h"><b>Top-down check</b> <span class="meta">${td.passed} of ${td.checks.length} pass</span></div>
      <div class="td-row">${td.checks.map(c => `<span class="tdc ${c.status}" title="${esc(c.note)}"><i aria-hidden="true">${TD_ICON[c.status] || '–'}</i>${esc(c.label)}</span>`).join('')}</div>
      <details class="td-more"><summary>What each check says</summary><ul class="td-notes">${td.checks.map(c => `<li><b>${esc(c.label)}:</b> ${esc(c.note)}</li>`).join('')}</ul></details></div>`;
  }
  // 2.9.45: "strong hands" checklist (how little a stock gives back after its
  // result). Display only: it does not change the plan or the Radar grade.
  const HANDS = { STRONG: ['Strong hands', 'good'], MIXED: ['Mixed hands', 'watch'], WEAK: ['Weak hands', 'bad'] };
  // 2.9.90: PEAD edge score (display only): beating the NIFTY 500 over 1 month, quiet result-day volume, risk <= 6%.
  // 2.9.103: out of 5 (Stage 2 trend template and growth vs last quarter added, owner 4 Dec)
  const edgeOf = e => num(e.of) || 3, edgeTone = e => e.score >= Math.ceil(edgeOf(e) * 0.6) ? 'good' : e.score === 0 && e.known === edgeOf(e) ? 'bad' : 'warn';
  const edgeTag = e => e ? ` <span class="tag ${edgeTone(e)}" title="Edge score: ${esc(e.checks.map(c => (c.ok === true ? '✓ ' : c.ok === false ? '✗ ' : '? ') + c.text).join('; '))}">Edge ${e.score}/${edgeOf(e)}${e.known < edgeOf(e) ? '?' : ''}</span>` : '';
  // 2.9.112 (owner, 5 Dec): the evidence score replaces the Edge on the page. Built from what made money in 8 years
  // (chosen on 2019-23, checked on 2024-26). An A grade, and a waiting PEAD entry that is traded, needs +2.
  const evTone = e => e.score >= 2 ? 'good' : e.score < 0 ? 'bad' : 'warn';
  const evNum = x => `${x > 0 ? '+' : ''}${x}`;
  const evTag = e => e ? ` <span class="tag ${evTone(e)}" title="Evidence: ${esc(e.checks.map(c => c.text).join('; '))}">Evidence ${evNum(e.score)}</span>` : '';
  function evLine(e) {
    if (!e) return '';
    return `<p class="meta smart"><span class="tag ${evTone(e)}">Evidence ${evNum(e.score)}</span> ${e.checks.map(c => `<b class="${c.pts > 0 ? 'up' : c.pts < 0 ? 'down' : ''}">${c.pts > 0 ? '+1' : c.pts < 0 ? '−1' : '0'}</b> ${esc(c.text.replace(/ \([+-]1[^)]*\)$/, ''))}`).join(' · ')}. <span class="meta">From the 8-year test (2019-26, true result days), checked on 2024-26 after being chosen on 2019-23: waiting PEAD entries at +2 or more made +0.13R a trade, at 0 to +1 nothing, below 0 −0.15R (a loss in each year); day-2 entries +0.31R / +0.23R / −0.08R. A needs +2; a waiting entry under +2 is watch only.</span></p>`;
  }
  function edgeLine(e) {
    if (!e) return '';
    const mark = c => c.ok === true ? '<b class="up">✓</b>' : c.ok === false ? '<b class="down">✗</b>' : '<b>?</b>';
    return `<p class="meta smart"><span class="tag ${edgeTone(e)}">Edge ${e.score}/${edgeOf(e)}</span> ${e.checks.map(c => `${mark(c)} ${esc(c.text)}`).join(' · ')}. <span class="meta">First three checks: this season entries with 2+ won 69% (+1.3R at 10 sessions), 3 of 3 won 86%; 0 of 3 lost. Added 4 Dec from the famous-trader backtest: Stage 2 trend template (logged entries +1.05R vs +0.55R) and revenue and profit both up on the last quarter (+0.46R vs +0.11R). Added 5 Dec from the 8-year backtest (2019-26, true result days): within 10% of the 52-week high (+0.43R a trade vs +0.17R for stocks 25%+ below it). Display only.</span></p>`;
  }
  function handsTag(h) {
    if (!h || !HANDS[h.label]) return '';
    return ` <span class="tag ${HANDS[h.label][1]}" title="Strong-hands checklist: ${h.passed} of ${h.known} pass">${HANDS[h.label][0]} ${h.passed}/${h.known}</span>`;
  }
  function handsStrip(h) {
    if (!h) return '';
    if (!(h.checks || []).length) return h.note ? `<p class="meta"><b>Strong hands:</b> ${esc(h.note)}</p>` : '';
    return `<div class="td" aria-label="Strong-hands check: ${h.passed} of ${h.known} pass">
      <div class="td-h"><b>Strong-hands check</b> <span class="meta">${h.passed} of ${h.known} pass · ${h.sessions} sessions since the result</span></div>
      <div class="td-row">${h.checks.map(c => `<span class="tdc ${c.status}" title="${esc(c.note)}"><i aria-hidden="true">${TD_ICON[c.status] || '–'}</i>${esc(c.label)}</span>`).join('')}</div>
      <details class="td-more"><summary>What each check says</summary><ul class="td-notes">${h.checks.map(c => `<li><b>${esc(c.label)}:</b> ${esc(c.note)}</li>`).join('')}</ul><p class="meta">A guide to how the stock is behaving, not a signal: it does not change the plan or the grade.</p></details></div>`;
  }
  // 2.9.48: Stage 2 check (the owner prefers stage 2 stocks) and the trade's progress bar.
  function stageTag(st) {
    if (!st || !st.label) return '';
    return ` <span class="tag ${st.stage === 2 ? 'good' : st.stage === 4 ? 'bad' : ''}" title="${esc(st.note || '')}">${esc(st.label)}</span>`;
  }
  function stageLine(st) {
    if (!st || !st.label) return '';
    return `<p class="meta stage-line"><span class="tag ${st.stage === 2 ? 'good' : st.stage === 4 ? 'bad' : ''}">${esc(st.label)}</span> ${esc(st.note || '')}${num(st.sma200) !== null ? ` <span class="n">50-day ${inr(st.sma50)}, 150-day ${inr(st.sma150)}, 200-day ${inr(st.sma200)}.</span>` : ''}</p>`;
  }
  function rBar(p) {
    const e = num(p.entryPrice), s0 = num(p.initialStop), last = num(p.last), r1 = num(p.oneR), r2 = num(p.twoR);
    if ([e, s0, last, r1, r2].some(v => v === null) || !(e > s0)) return '';
    const lo = Math.min(s0, last), hi = Math.max(r2, last), x = v => (v - lo) / (hi - lo) * 100;
    const a = Math.min(e, last), b = Math.max(e, last);
    return `<div class="rbar" role="img" aria-label="Price ${inr(last)} between the stop ${inr(s0)} and +2R ${inr(r2)}">
      <div class="rbar-track"><i class="rbar-fill ${last >= e ? 'up' : 'down'}" style="left:${x(a).toFixed(1)}%;width:${(x(b) - x(a)).toFixed(1)}%"></i>
        <i class="rbar-mark" style="left:${x(s0).toFixed(1)}%"></i><i class="rbar-mark cost" style="left:${x(e).toFixed(1)}%"></i><i class="rbar-mark" style="left:${x(r1).toFixed(1)}%"></i><i class="rbar-mark" style="left:${x(r2).toFixed(1)}%"></i>
        <i class="rbar-dot ${last >= e ? 'up' : 'down'}" style="left:${x(last).toFixed(1)}%"></i></div>
      <div class="rbar-lab n"><span style="left:${x(s0).toFixed(1)}%">Stop</span><span style="left:${x(e).toFixed(1)}%">Cost</span><span style="left:${x(r1).toFixed(1)}%">+1R</span><span style="left:${x(r2).toFixed(1)}%">+2R</span></div></div>`;
  }
  function peersLine(it) {
    const pe = P(it).peers;
    if (!pe || !pe.count) return '';
    const role = { LEADER: ['Sector leader', 'warn'], LAGGARD: ['Sector laggard', 'good'], MIDDLE: ['Mid-pack', ''] }[pe.role];
    const rep = (pe.reported || []).map(r => `${esc(r.symbol)} ${pct(r.reaction)}`).join(', ');
    const lead = (pe.leaders || []).map(r => `${esc(r.symbol)} ${pct(r.ret63, 0)}`).join(', ');
    const pf = P(it).peerFundamentals || {};
    const ord = n => n + (['th', 'st', 'nd', 'rd'][(n % 100 > 10 && n % 100 < 14) ? 0 : Math.min(n % 10, 4) % 4] || 'th');
    const fx = (k, label, unit = '%') => { const b = pf[k]; if (!b) return ''; return `<span class="pf"><b>${label}</b> ${k.endsWith('YoY') ? pct(b.value) : num(b.value).toFixed(1) + unit} <span class="meta">(${ord(b.rank)} of ${b.of}, median ${k.endsWith('YoY') ? pct(b.median) : num(b.median).toFixed(1) + unit})</span></span>`; };
    const mnote = P(it).margins?.opmNote;   // 2.9.23: margin beyond 100% is not ranked
    const fund = [fx('revenueYoY', 'Revenue'), fx('patYoY', 'Profit'), pf.margin ? fx('margin', 'Margin') : (mnote ? `<span class="pf"><b>Margin</b> n/m <span class="meta">(${esc(mnote.replace(/^n\/m /, ''))})</span></span>` : ''), fx('roe', 'ROE')].filter(Boolean).join('');
    return `<div class="peers"><b>Peers · ${esc(pe.sector)}</b>${role ? ` <span class="tag ${role[1]}">${role[0]}</span>` : ''}
      <span class="meta">${pe.rank ? `#${pe.rank} of ${pe.count} on 3-month move (${pct(pe.ret63)}; sector median ${pct(pe.sectorMedian63)}).` : ''}
      ${lead ? ` Leaders: ${lead}.` : ''}${rep ? ` Already reported: ${rep}${pe.reportedCount > (pe.reported || []).length ? '…' : ''} (avg reaction ${pct(pe.reportedAvgReaction)}).` : ' No peer has reported yet.'}</span>${fund ? `<div class="pfs"><b class="meta">Against sector peers</b>${fund}</div>` : ''}</div>`;
  }
  function homework(it) {
    const l = P(it).links || {};
    return `<p class="homework"><b>Your homework</b> (the screener can't judge these): capex and rerating, next growth triggers, FY27/FY28 EPS, fair value.${l.screener ? ` <a href="${esc(l.screener)}" target="_blank" rel="noopener">Screener</a>` : ''}${P(it).concall?.transcriptUrl ? ` · <a href="${esc(P(it).concall.transcriptUrl)}" target="_blank" rel="noopener">Concall transcript</a>` : ''}</p>`;
  }

  // 2.9.19: one price vocabulary on every card. A live quote shows a LIVE pill
  // and the close next to it is the previous session's ("prev close"); with
  // no live quote the price is the last close (CLOSED).
  const dayPct = (a, b) => num(a) !== null && num(b) ? (num(a) / num(b) - 1) * 100 : null;
  function priceState(live, at) {
    const t = at ? new Date(at).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' }) : '';
    return live ? `<span class="tag good">LIVE${t ? ' ' + t : ''}</span>` : `<span class="tag">Market closed</span> Last close`;
  }
  // 2.9.39: a close older than the market's last session says so (in season a
  // company is re-priced in rotation; a plan on an old close can be out of date).
  function oldClose(it) {
    const last = (P(it).price || {}).last_session, asOf = S.data.regime?.asOf;
    return last && asOf && String(last) < String(asOf) && !P(it).live ? ` <span class="tag warn">close of ${dt(last)}</span>` : '';
  }
  function liveLine(l, prevClose) {
    if (!l || num(l.price) === null) return '';
    const st = { ABOVE_TRIGGER: ['above entry', 'good'], NEAR_TRIGGER: ['near entry', 'warn'], BELOW_TRIGGER: ['below entry', ''] }[l.state];
    const d = dayPct(l.price, prevClose);
    return `<div class="meta">${priceState(true, l.at)} ${inr(l.price)}${d !== null ? ` · <span class="${cls(d)}">day ${pct(d)}</span>` : ''}${st ? ` · <span class="tag ${st[1]}">${pct(l.distancePct)} ${st[0]} ${inr(l.entry)}</span>` : ''}</div>`;
  }

  function concallLine(c) {
    if (!c) return '';
    const link = (url, label) => url ? ` <a href="${esc(url)}" target="_blank" rel="noopener">${label}</a>` : '';
    if (c.status === 'SCHEDULED') return `<p class="meta call">Concall ${c.callDate ? dt(c.callDate) : 'announced, date in filing'}.${link(c.noticeUrl, 'Notice')}</p>`;
    if (c.status === 'DONE') return `<p class="meta call">Concall held${c.callDate ? ' ' + dt(c.callDate) : ''}.${link(c.transcriptUrl, 'Transcript')}${link(c.audioUrl, 'Audio')}${!c.transcriptUrl && !c.audioUrl ? link(c.noticeUrl, 'Notice') : ''}</p>`;
    return '<p class="meta call">No concall filed yet.</p>';
  }

  // ---------- setup card ----------
  // 2.9.64: delivery % and bulk / block deals.
  function smartLine(sm) {
    if (!sm) return '';
    const bits = [];
    if (num(sm.reactionDelivPct) !== null) bits.push(`result-day delivery <b class="${sm.highDelivery ? 'up' : ''}">${num(sm.reactionDelivPct).toFixed(0)}%</b>${num(sm.usualDelivPct) !== null ? ` (usual ${num(sm.usualDelivPct).toFixed(0)}%)` : ''}`);
    if (num(sm.recentDelivPct) !== null) bits.push(`last 5 sessions ${num(sm.recentDelivPct).toFixed(0)}%`);
    const deals = (sm.deals || []).map(d => `${d.kind === 'BLOCK' ? 'Block' : 'Bulk'} ${String(d.side || '').toLowerCase().startsWith('b') ? 'buy' : 'sell'} ${num(d.qty) !== null ? num(d.qty).toLocaleString('en-IN') : ''}${num(d.price) !== null ? ' @ ' + inr(d.price) : ''}${d.client ? ' by ' + esc(d.client) : ''} (${dt(d.date)})`);
    return `<p class="meta smart">Smart money: ${bits.join(' · ') || 'no delivery data yet'}${deals.length ? `<br>${deals.join('<br>')}` : ''}</p>`;
  }
  // 2.9.66: what the concall said (read by Claude in the evening check).
  function verdictLine(v) {
    if (!v) return '';
    const tone = { POSITIVE: 'good', MIXED: 'warn', NEGATIVE: 'bad' }[v.verdict] || '';
    return `<div class="tnote"><div class="tnote-h"><span class="tag ${tone}">Concall ${esc(v.verdict.toLowerCase())}</span><span class="meta">${dt(v.date)}${v.source ? ` · <a href="${esc(v.source)}" target="_blank" rel="noopener">source</a>` : ''}</span></div>
      ${v.summary ? `<p>${esc(v.summary)}</p>` : ''}${(v.points || []).length ? `<ul class="wl">${v.points.map(x => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}${v.guidance ? `<p class="meta">Guidance: ${esc(v.guidance)}</p>` : ''}</div>`;
  }
  // 2.9.87: NSE surveillance (ASM / GSM / ESM) and tight price bands: a stop may not fill on a locked day.
  function survLine(sv) {
    if (!sv) return '';
    return `<p class="meta smart"><span class="tag ${sv.level === 'BLOCK' ? 'bad' : 'warn'}">${sv.level === 'BLOCK' ? 'Exchange surveillance' : 'Exchange caution'}</span> ${esc(String(sv.text || '').replace(/^Exchange (surveillance|caution): /, ''))}</p>`;
  }
  // 2.9.87: the next announced result of a stock you hold.
  function nextResultLine(nr) {
    if (!nr) return '';
    const when = nr.sessions === 1 ? 'next session' : nr.sessions !== null && nr.sessions !== undefined ? `in ${nr.sessions} sessions` : `in ${nr.days} days`;
    return `<p class="meta smart"><span class="tag ${nr.warn ? 'bad' : ''}">Results ${dt(nr.date)}</span> ${esc(when)}.${nr.warn ? ' A bad result can open below your stop, and the stop cannot protect a gap: decide before then (hold through it, cut half, or exit).' : ''}</p>`;
  }
  // 2.9.72: promoter / director trades and pledges (SEBI insider-trading disclosures).
  function insiderLine(ins) {
    if (!ins || !(ins.rows || []).length) return '';
    const cr = v => num(v) === null ? '' : ` ₹${(num(v) / 1e7).toLocaleString('en-IN', { maximumFractionDigits: 2 })} Cr`;
    const word = { BUY: 'bought', SELL: 'sold', PLEDGE: 'pledged', REVOKE: 'released a pledge on' };
    return `<p class="meta smart">Insiders: ${ins.rows.map(d => `${esc(d.person || d.role)} (${esc(d.role)}) ${word[d.kind] || ''} ${num(d.qty) !== null ? num(d.qty).toLocaleString('en-IN') + ' shares' : ''}${cr(d.value)} on ${dt(d.date)}`).join('<br>')}</p>`;
  }
  // 2.9.73: how the company's industry peers' results went this quarter (for stocks still to report).
  function readLine(rt) {
    if (!rt) return '';
    const tone = { STRONG: 'good', WEAK: 'bad', MIXED: 'warn' }[rt.label] || '';
    return `<p class="meta smart"><span class="tag ${tone}">Peers ${esc(rt.label.toLowerCase())}</span> ${rt.strong} of ${rt.reported} ${esc(rt.industry)} companies that reported had strong earnings; median reaction ${pct(rt.medianReaction)}. Best: ${rt.peers.map(x => `${esc(x.symbol)} ${pct(x.reaction)}`).join(', ')}.</p>`;
  }
  // 2.9.76: earnings quality from the result filing itself.
  function qualityLine(q) {
    if (!q) return '';
    const tone = { CLEAN: 'good', WATCH: 'warn', WEAK: 'bad' }[q.label] || '';
    const bits = [], fl = (q.flags || []).join(' ').toLowerCase();   // 2.9.111: a figure already in a warning is not repeated
    if (num(q.otherIncomePct) !== null && !fl.includes('other income')) bits.push(`other income ${num(q.otherIncomePct).toFixed(0)}% of pre-tax profit`);
    if (num(q.oneOffPct) !== null && !fl.includes('one-off')) bits.push(`one-offs ${num(q.oneOffPct) > 0 ? '+' : ''}${num(q.oneOffPct).toFixed(0)}%`);
    if (num(q.cashConversion) !== null && !/cash/.test(fl)) bits.push(`cash conversion ${(num(q.cashConversion) * 100).toFixed(0)}% (half year)`);
    if (num(q.receivablesGrowthPct) !== null && !fl.includes('receivable')) bits.push(`receivables ${pct(q.receivablesGrowthPct)} since March`);
    return `<p class="meta smart"><span class="tag ${tone}">Earnings ${q.label === 'CLEAN' ? 'clean' : q.label === 'WATCH' ? 'check' : 'weak'}</span> ${(q.flags || []).map(esc).join('; ') || 'No warning signs'}. <span class="meta">${bits.join(', ')}</span></p>`;
  }
  // 2.9.77: pre-trade check: your own rules against a buy at the latest price (same rules as the entry alerts).
  function pretradeBlock(it) {
    const p = P(it), plan = p.plan || {};
    if (num(plan.entry) === null || heldPos(it)) return '';
    const price = num(p.live?.price) ?? num(it.priceContext?.lastClose), entry = num(plan.entry), sl = num(plan.sl);   // 2.9.114: live.price (was .last, never set)
    const pos = S.data.positions || [], sector = p.sectorKey || it.sector, g = p.grade || {}, maxT = num(S.data.market?.maxTrades) ?? 5;
    const t = new Date(new Date().toLocaleString('en-US', { timeZone: 'Asia/Kolkata' })), hm = t.getHours() * 60 + t.getMinutes();
    const same = pos.filter(x => sector && x.sector === sector).map(x => x.symbol);
    const above = price !== null && entry ? (price / entry - 1) * 100 : null, risk = price !== null && sl !== null && price > sl ? (price - sl) / price * 100 : null;
    const checks = [
      [pos.length < maxT, `Open trades: ${pos.length} of ${maxT}${pos.length >= maxT && swapPick() ? ` (swap rule: sell ${swapPick().symbol} first)` : ''}`],   // 2.9.114: the gauge's limit
      [!same.length, same.length ? `Already holding ${same.join(', ')} in ${sector}` : 'No other trade in this sector'],
      [['A', 'B'].includes(g.tier), `Grade ${g.tier || '?'}${['A', 'B'].includes(g.tier) ? '' : ' (A or B only)'}`],
      [p.liquidity?.pass === true, p.liquidity?.pass === true ? 'Liquid enough' : 'Not liquid enough'],
      [above !== null && above >= 0 && above <= 3, above === null ? 'No price yet' : above < 0 ? `Below the trigger ${inr(entry)}` : `${above.toFixed(1)}% above the trigger (max 3%)`],
      [risk !== null && risk <= 10, risk === null ? 'Risk unknown' : `Risk ${risk.toFixed(1)}% to the stop (max 10%)`],
      ...((mk => mk && GZ[mk.regime]   // 2.9.149: the market gauge (the live rule), not the older regime read
        ? [[mk.regime !== 'BEAR', mk.regime === 'BEAR' ? 'Bear market: no new trades' : mk.regime === 'MIXED' ? `Mixed market: ${num(mk.riskFactor) ?? 0.75}x risk, PEAD half size` : 'Bull market']]
        : [[S.data.regime?.label !== 'RISK-OFF', S.data.regime?.label === 'RISK-OFF' ? 'Market risk-off: half size at most' : 'Market not risk-off']])(S.data.market)),
      [hm >= 915 && hm <= 925, hm >= 915 && hm <= 925 ? 'Inside 3:15-3:25 pm' : 'Outside 3:15-3:25 pm: wait for the close to confirm'],
    ];
    const bad = checks.filter(c => !c[0]).length;
    return `<details class="pretrade ${bad ? 'fail' : 'pass'}"><summary>${bad ? `Rule check: ${bad} rule${bad > 1 ? 's' : ''} broken at ${inr(price)}` : `Rule check: passes at ${inr(price)}`}</summary>
      <ul>${checks.map(([ok, txt]) => `<li class="${ok ? 'ok' : 'no'}">${ok ? '✓' : '✗'} ${esc(txt)}</li>`).join('')}</ul></details>`;
  }
  // 2.9.142 (owner, 13 Dec: "start with all three"): distance from the 10 / 20 / 50 EMA and the 200-day average,
  // and the RS rating week by week for 8 weeks. Display only: no rule reads either.
  const emaDist = (it, k) => { const l = scrLast(it), a = k === 'sma200' ? num(px(it).stage?.sma200) : num(px(it)[k]); return l && a ? (l / a - 1) * 100 : null; };
  const rsHist = it => { const h = P(it).rsHist; return Array.isArray(h) && h.filter(v => num(v) !== null).length >= 2 ? h : null; };
  const rs4w = it => { const h = rsHist(it); return h && num(h[h.length - 5]) !== null ? h[h.length - 1] - h[h.length - 5] : null; };
  function rsSpark(h) {
    const W = 96, H = 26, n = h.length, pts = h.map((v, i) => num(v) === null ? null : [(i / (n - 1)) * W, H - 2 - (num(v) / 99) * (H - 4)]).filter(Boolean);
    return `<svg class="rs-spark" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true"><line x1="0" x2="${W}" y1="${H - 2 - (80 / 99) * (H - 4)}" y2="${H - 2 - (80 / 99) * (H - 4)}" class="rs-80"/><polyline points="${pts.map(p => p.map(v => v.toFixed(1)).join(',')).join(' ')}"/><circle cx="${pts[pts.length - 1][0].toFixed(1)}" cy="${pts[pts.length - 1][1].toFixed(1)}" r="2.5"/></svg>`;
  }
  // 2.9.150 (owner, 14 Dec: "Top 3 and the check"): RS line and RS days chips. Display only, no rule reads them.
  // RS line = close / NIFTY 500. The 13 Dec site backtest (Darvas 4% day, 0.6% cost, 2019-23 / 2024-26) found an
  // edge for each: RS line at a 1-year high, beating the index on 60%+ of 20 days, rising on half the index's down days.
  function adrChip(it) {                                  // 2.9.153: average daily range, shown with or without an RS line
    const a = num(px(it).adr20); if (a === null) return '';
    return `<span class="emc ${a >= 4 ? 'up' : 'flat'}" title="Average daily range over 20 sessions (high / low). In the 2019-26 backtest, setups with 4%+ made the most a trade"><b>Daily range</b>${a.toFixed(1)}%</span>`;
  }
  function rslChips(it) {
    const r = px(it).rsl; if (!r || typeof r !== 'object') return adrChip(it);
    const out = [], months = Math.round(num(r.win) / 21), off = num(r.offPct);
    if (r.high === true) out.push(`<span class="emc up" title="Price divided by NIFTY 500 is at its highest of the last ${r.win} sessions (about ${months} months)"><b>RS line</b>new high</span>`);
    else if (off !== null) out.push(`<span class="emc ${off > -5 ? 'flat' : 'down'}" title="Price divided by NIFTY 500, below its highest of the last ${r.win} sessions"><b>RS line</b>${Math.abs(off).toFixed(1)}% off high</span>`);
    const d = num(r.days), n = num(r.daysN);
    if (d !== null && n) out.push(`<span class="emc ${d / n >= 0.6 ? 'up' : d / n < 0.4 ? 'down' : 'flat'}" title="Sessions out of the last ${n} where the stock did better than NIFTY 500"><b>Beat index</b>${d} of ${n} days</span>`);
    const u = num(r.dn), m = num(r.dnN);
    if (u !== null && m >= 4) out.push(`<span class="emc ${u / m >= 0.5 ? 'up' : u === 0 ? 'down' : 'flat'}" title="Of the last ${n || 20} sessions, NIFTY 500 fell on ${m}; the stock rose on ${u} of them"><b>Index down days</b>up on ${u} of ${m}</span>`);
    return out.join('') + adrChip(it);
  }
  function trendBlock(it) {
    const chips = [['ema10', '10 EMA'], ['ema20', '20 EMA'], ['ema50', '50 EMA'], ['sma200', '200 DMA']].map(([k, l]) => {
      const d = emaDist(it, k); return d === null ? '' : `<span class="emc ${d >= 0 ? 'up' : 'down'}" title="Price ${d >= 0 ? 'above' : 'below'} the ${l}"><b>${l}</b>${pct(d)}</span>`; }).join('') + rslChips(it);
    const h = rsHist(it), now = num(P(it).rsRating), ch = rs4w(it);
    const rs = h ? `<div class="rs-hist">${rsSpark(h)}<span>RS <b>${now ?? '—'}</b>${ch !== null ? ` <b class="${ch > 0 ? 'up' : ch < 0 ? 'down' : ''}">${ch > 0 ? '▲' : ch < 0 ? '▼' : ''}${Math.abs(ch)}</b> in 4 weeks` : ''}${num(h[0]) !== null ? ` · ${h[0]} eight weeks ago` : ''}</span></div>` : '';
    return chips || rs ? `<div class="trend">${chips ? `<div class="emas" aria-label="Distance from the moving averages">${chips}</div>` : ''}${rs}</div>` : '';
  }
  function card(it) {
    const p = P(it), x1 = px(it), plan = p.plan || {};
    const slimNote = p.slim ? '<p class="meta">Below the liquidity test: chart and checklists are left out of the page to keep it light on phones.</p>' : '';
    const [sLabel, sTone] = sig(it);
    const rail = { go: 's-go', watch: 's-watch', no: 's-no', pending: 's-pending' }[sTone] || 's-pending';
    const b = p.bucket, st = STRENGTH[p.strength], tail = p.sector?.tailwind, liq = p.liquidity || {};
    const tags = [];
    if (p.sectorKey) tags.push(`<span class="tag" title="${esc(it.industry || '')}">${esc(p.sectorKey)}${it.industry ? ` · ${esc(it.industry)}` : ''}</span>`);
    if (b) tags.push(`<span class="tag ${BUCKET_TONE[b.code] || ''}" title="${esc(b.why)}">${esc(b.label)}</span>`);
    if (st) tags.push(`<span class="tag ${st[1]}">${st[0]}</span>`);
    if (tail) tags.push(`<span class="tag ${TAIL_TONE[tail] || ''}">Sector ${tail.toLowerCase()}</span>`);
    const GROWTH = { ACCELERATING: ['Growth accelerating', 'good'], DECELERATING: ['Growth slowing', 'warn'], STEADY: ['Growth steady', ''] };
    const g = p.growth && GROWTH[p.growth.label];
    if (g) tags.push(`<span class="tag ${g[1]}" title="YoY growth vs last quarter: revenue ${p.growth.revenueDeltaPp ?? '—'} pp, profit ${p.growth.profitDeltaPp ?? '—'} pp">${g[0]}</span>`);
    if (num(p.rsRating) !== null) tags.push(`<span class="tag ${p.rsRating >= 80 ? 'good' : p.rsRating < 40 ? 'bad' : ''}" title="RS rating 1-99: 3-month move (counted twice) plus 6-month move, ranked against every stock">RS ${p.rsRating}</span>`);
    if (p.concallVerdict) tags.push(`<span class="tag ${{ POSITIVE: 'good', MIXED: 'warn', NEGATIVE: 'bad' }[p.concallVerdict.verdict] || ''}">Concall ${esc(p.concallVerdict.verdict.toLowerCase())}</span>`);
    if (p.earningsQuality && p.earningsQuality.label !== 'CLEAN') tags.push(`<span class="tag ${p.earningsQuality.label === 'WEAK' ? 'bad' : 'warn'}">Earnings ${p.earningsQuality.label === 'WEAK' ? 'quality weak' : 'quality: check'}</span>`);
    if (p.readThrough && p.readThrough.label !== 'MIXED') tags.push(`<span class="tag ${p.readThrough.label === 'STRONG' ? 'good' : 'bad'}">Peers ${p.readThrough.label === 'STRONG' ? 'reported strong' : 'reported weak'}</span>`);
    if (p.insider?.label) tags.push(`<span class="tag ${p.insider.label === 'BUYING' ? 'good' : 'bad'}">Promoter ${p.insider.label === 'BUYING' ? 'buying' : 'selling'}</span>`);
    if (p.insider?.pledge) tags.push('<span class="tag bad">Shares pledged</span>');
    if (p.smartMoney?.label) tags.push(`<span class="tag ${p.smartMoney.label === 'BUYING' ? 'good' : 'bad'}">Smart money ${p.smartMoney.label === 'BUYING' ? 'buying' : 'selling'}</span>`);
    if (x1.hv_label) tags.push(`<span class="tag good" title="Highest volume on the result session">${esc(x1.hv_label)}</span>`);
    if (liq.pass === false) tags.push(`<span class="tag bad">${esc(liq.label)}</span>`);
    const m = p.margins || {}, v = p.valuation || {};
    const pc = it.priceContext || {};
    const facts = `
      <div class="facts">
        ${resultFact(it, m)}
        <div class="fact"><h3>Market reaction</h3><p><span class="big ${cls(pc.resultDayPct)}">${pct(pc.resultDayPct)}</span>${num(pc.relativeVolume) !== null ? `on ${x(pc.relativeVolume)} usual volume` : 'result session'}</p>
          ${num(x1.sessions_since_reaction) > 0 ? `<p><span class="big ${cls(x1.return_since_result_pct)}">${pct(x1.return_since_result_pct)}</span>since result, ${x1.sessions_since_reaction} session${x1.sessions_since_reaction > 1 ? 's' : ''}</p>` : ''}${num(p.relativeStrength?.relativePct) !== null ? `<p><span class="big ${cls(p.relativeStrength.relativePct)}">${pct(p.relativeStrength.relativePct)}</span>vs NIFTY 500 (index ${pct(p.relativeStrength.indexReturnPct)})</p>` : ''}</div>
        <div class="fact"><h3>Expectations before</h3><p><span class="big ${cls(pc.pre20dPct)}">${pct(pc.pre20dPct)}</span>20-day run-up</p>
          <p><span class="big">${pct(pc.distanceFrom52wHighPct)}</span>from 52-week high</p></div>
        <div class="fact"><h3>Valuation</h3><p><span class="big">${num(v.pe) !== null ? num(v.pe).toFixed(1) + 'x' : '—'}</span>P/E${num(v.sectorPe) !== null && Math.abs(num(v.sectorPe) - (num(v.pe) ?? 0)) >= 0.05 ? ` vs sector ${num(v.sectorPe).toFixed(1)}x` : ''}</p>
          <p><span class="big">${v.tinyBook ? 'n/m' : num(v.roe) !== null ? num(v.roe).toFixed(1) + '%' : '—'}</span>${v.tinyBook ? `ROE (${esc(v.bookNote || 'tiny book value')}, P/B ${num(v.pb) !== null ? num(v.pb).toFixed(0) + 'x' : 'n/a'})` : 'ROE'}${num(it.marketCapCr) !== null ? `, market cap ${cr(it.marketCapCr)}` : ''}</p></div>
      </div>`;
    const lv = (label, val, k = '') => `<div class="lv ${k}"><span>${label}</span><b>${val}</b></div>`;
    const levels = num(plan.entry) !== null ? `<div class="levels">
        ${lv('Entry above', inr(plan.entry), 'e')}${lv('Stop loss', inr(plan.sl), 's')}
        ${lv('Risk', num(plan.entry) > num(plan.sl) && plan.signal !== 'RISK_TOO_WIDE' ? `${((num(plan.entry) - num(plan.sl)) / num(plan.entry) * 100).toFixed(1)}%` : pct(plan.riskPct).replace('+', ''))}${lv('Trail swing / position', `${inr(plan.tslSwing, 0)} / ${inr(plan.tslPosition, 0)}`)}
      </div><p class="qty">The stop stands until a close at +1R, then moves to cost. After that: sell half on a close below the 10 EMA and the rest on a close below the 20 EMA; from a close at +3R the lines are the 20 EMA (half) and the 50 EMA (rest).</p>${sizing(plan)}${pretradeBlock(it)}` : '';
    const reasons = (it.reasons || []).slice(0, 6), risks = (it.risks || []).slice(0, 6);
    const links = p.links || {};
    const linkHtml = [['screener', 'Screener'], ['tradingview', 'TradingView'], ['nse', 'NSE'], ['bse', 'BSE']]
      .filter(([k]) => links[k]).map(([k, l]) => `<a href="${esc(links[k])}" target="_blank" rel="noopener">${l}</a>`).join('');
    return `<article class="card ${rail} ${liq.pass === false ? 'dim' : ''}">
      <div class="head"><div><h2 class="sym">${esc(it.symbol)}</h2><div class="co">${esc(it.name)}</div></div>
        <div class="score"><div class="v">${num(it.convictionScore) ?? '—'}</div><div class="l">conviction</div></div></div>
      ${it.resultsReleased === false ? '' : (v => `<p class="vline">${vPill(v)} ${esc(v[1])}</p>`)(verdict(it))}
      <div class="tags">${(P(it).themes || []).map(t => `<span class="tag theme">${esc(t)}</span>`).join('')}${tags.join('')}</div>
      ${trendBlock(it)}
      <div class="meta">Result ${dt(it.resultDate)}${it.reactionSession ? `, reaction ${it.reactionWindowStart && it.reactionWindowStart !== it.reactionSession ? dt(it.reactionWindowStart) + '–' : ''}${dt(it.reactionSession)}` : ''}${it.reactionWindowStart && it.reactionWindowStart !== it.reactionSession ? ' (filed in market hours)' : ''}${num(pc.lastClose) !== null ? `, ${p.live && num(p.live.price) !== null ? 'prev close' : 'last close'} ${inr(pc.lastClose)}${oldClose(it)}` : ''}</div>
      ${survLine(p.surveillance)}
      ${p.evidence ? evLine(p.evidence) : edgeLine(p.edge)}
      ${concallLine(p.concall)}
      ${verdictLine(p.concallVerdict)}
      ${smartLine(p.smartMoney)}
      ${insiderLine(p.insider)}
      ${qualityLine(p.earningsQuality)}
      ${readLine(p.readThrough)}
      ${liveLine(p.live, pc.lastClose)}
      ${chart(it)}
      ${tvChart(it)}
      ${facts}
      ${lensBlock(it)}
      ${slimNote}${topDownStrip(it)}${stageLine(px(it).stage)}${handsStrip(P(it).hands)}
      ${sectorCompact(it)}
      ${peersLine(it)}
      <div class="plan"><div class="plan-top"><span class="plan-sig ${sTone}">${sLabel}${plan.stage === 'STARTER' && num(plan.entry) !== null ? ' <span class="tag warn">Starter, 1/3 size</span>' : plan.stage === 'FULL' && num(plan.entry) !== null && !plan.rsHalf ? ' <span class="tag go">Full size</span>' : ''}${plan.rsHalf && num(plan.entry) !== null ? ` <span class="tag warn" title="Owner 4 Dec: RS rating under 50 halves the size (logged entries: RS 50+ +0.96R a trade, under 50 +0.14R)">Half size: RS ${Math.round(num(plan.rsRating))}</span>` : ''}</span>${num(plan.rNow) !== null ? `<span class="n">${num(plan.rNow).toFixed(1)}R</span>` : ''}</div>
        <p class="plan-why">${esc(plan.why || 'Plan not computed yet.')}</p>${levels}</div>
      ${(reasons.length || risks.length) ? `<details class="why"><summary>Why it scores ${num(it.convictionScore) ?? '—'}</summary><div class="why-cols">
        <div class="pos"><h4>Supporting</h4><ul>${reasons.map(r => `<li>${esc(r)}</li>`).join('') || '<li>Nothing verified yet.</li>'}</ul></div>
        <div class="neg"><h4>Risks and gaps</h4><ul>${risks.map(r => `<li>${esc(r)}</li>`).join('') || '<li>None flagged.</li>'}</ul></div></div></details>` : ''}
      ${homework(it)}
      <div class="links">${linkHtml}</div>
    </article>`;
  }

  // ---------- views ----------
  const SORT_KEYS = {
    conviction: it => num(it.convictionScore),
    date: it => { const d = daysTo(it.resultDate); return d === null ? null : -d; },
    reaction: it => num(it.priceContext?.resultDayPct),
    rvol: it => num(it.priceContext?.relativeVolume),
    since: it => num(px(it).return_since_result_pct),
    revyoy: it => num(it.revenueYoY),
    patyoy: it => num(it.patYoY),
    price: it => num(it.priceContext?.lastClose),
    completeness: it => num(it.dataCompletenessPct),
    runup: it => num(it.priceContext?.pre20dPct),
    distance: it => { const d = num(P(it).plan?.distancePct); return d === null ? null : -Math.abs(d); },
    volume: it => { const r = { HVE: 3, HVY: 2, HVQ: 1 }[px(it).hv_label] || 0; return r * 1000 + (num(it.priceContext?.relativeVolume) ?? 0); },
    rs: it => num(P(it).relativeStrength?.relativePct),
    growth: it => { const g = { ACCELERATING: 2, STEADY: 1, DECELERATING: 0 }[P(it).growth?.label]; return g === undefined ? null : g * 1000 + (num(P(it).growth?.revenueDeltaPp) ?? 0); },
    topdown: it => { const t = P(it).topDown; return t ? t.passed * 10 + t.known : null; },
  };
  function sorted(list) {
    const key = SORT_KEYS[S.sort] || SORT_KEYS.conviction, dir = S.dir === 'asc' ? 1 : -1;
    // Missing values always sort last, whichever direction.
    return list.slice().sort((a, b) => {
      const ka = key(a), kb = key(b);
      if (ka === null && kb === null) return 0;
      if (ka === null) return 1;
      if (kb === null) return -1;
      return (ka - kb) * dir;
    });
  }

  function emptyHidden(total, shown, what) {
    const hidden = total - shown;
    if (hidden > 0 && S.liquid) return `<div class="empty">${hidden} ${what} hidden because they trade under ₹${S.data.thresholds?.liquidityTurnoverCr ?? 1} Cr a day or below ₹${S.data.thresholds?.liquidityMinPrice ?? 20}.<br><button type="button" data-act="show-illiquid">Show them</button></div>`;
    return `<div class="empty">No ${what} match this view yet.</div>`;
  }

  // 2.9.9: Radar = reaction done, setup still alive, screener watching for an entry.
  const RADAR = { ENTRY_EARLY: 0, ENTRY_PULLBACK: 0, ENTRY_BREAKOUT: 0, ENTRY_TRIGGERED: 1, NEAR_ENTRY: 1, PULLBACK_ZONE: 2, WATCH: 3,
    RISK_TOO_WIDE: 4, EXTENDED: 5, WAIT_CONCALL: 6, BELOW_MCAP: 7, SURVEILLANCE: 8 };
  // 2.9.14: setups below the ₹1,000 Cr minimum (or with unknown market cap) are
  // listed separately, labelled, so a live setup is never silently hidden; they
  // still do not qualify as trade candidates.
  const MIN_MCAP = () => num(S.data.thresholds?.minMarketCapCr) ?? 1000;
  const radarAll = () => declared().filter(it => {
    const s = P(it).plan?.signal;
    return s in RADAR && liquidOk(it) && !px(it).base_broken;
  }).sort((a, b) => RADAR[P(a).plan.signal] - RADAR[P(b).plan.signal] || (num(b.convictionScore) ?? 0) - (num(a.convictionScore) ?? 0));
  // 2.9.23: a stock you hold is never moved to the "not trade candidates" table.
  const heldPos = it => (S.data.positions || []).find(p => String(p.symbol).toUpperCase() === String(it.symbol).toUpperCase());
  const bigEnough = it => !!heldPos(it) || (num(it.marketCapCr) !== null && num(it.marketCapCr) >= MIN_MCAP());
  const radar = () => radarAll().filter(bigEnough);
  const radarSmall = () => radarAll().filter(it => !bigEnough(it));
  // 2.9.25: best to worst. Grade from the engine (pead_plus.radar_grade); stocks you
  // hold sit in their own section at the end.
  const TIER = { A: ['Best: take on the trigger', 'go'], B: ['Good: wait for the trigger', 'act'],
    C: ['Watch only', 'watch'], D: ['Weak: skip for now', 'pending'] };
  const grade = it => P(it).grade || { score: 0, tier: 'D', pros: [], cons: [] };
  // 2.9.114 (owner, 7 Dec: "the webpage has so many confusions"): one verdict a stock, Buy / Watch / Avoid, with one
  // reason; the grade, evidence, hands and stage stay in the card. Watch = can still become a buy; Avoid = not a buy
  // under the rules (it may still be rising: a missed entry is Avoid too). Buy = the phone's entry alert (live_prices): a live
  // entry signal, grade A (or B in Stage 2), at or up to 3% above the trigger, risk to the stop 10% or less, and not
  // blocked by the market, the evidence or weak hands. Display only: no grade, plan, alert or rule changes.
  const BUY_SIG = new Set(['ENTRY_EARLY', 'ENTRY_PULLBACK', 'ENTRY_BREAKOUT', 'NEAR_ENTRY', 'PULLBACK_ZONE']);
  const V_CLASS = { Buy: 'v-buy', Watch: 'v-watch', Avoid: 'v-avoid', Held: 'v-held' };
  const V_RANK = { Buy: 4, Held: 3, Watch: 2, Avoid: 1 };
  const lc1 = t => t ? String(t).charAt(0).toLowerCase() + String(t).slice(1) : '';
  // [verdict, reason, code]; code 'under' = passes everything but the price is still under the trigger
  // 2.9.149: the verdict is the PEAD (results) read. A stock with a live Darvas setup keeps its PEAD reason, labelled
  // as PEAD, with a pointer to the Darvas tab, so a PEAD "weak setup" no longer reads as "skip" for a Darvas buy.
  const DV_PEAD_ONLY = new Set(['d', 'ev', 'hands', 'late', 'grade', 'wait', 'under', 'past', 'risk']);
  function verdict(it) {
    const v = verdictPead(it);
    if (!DV_PEAD_ONLY.has(v[2])) return v;
    const dr = (((typeof S !== 'undefined' && S.data && S.data.darvas) || {}).rows || []).find(r => r.symbol === it.symbol);
    if (!dr || !(dr.watch || (dr.entry !== null && dr.entry !== undefined) || (dr.formedToday && dr.v2 && dr.v2.ok))) return v;
    return ['Watch', `Darvas setup (zone below the name). As a results trade: ${v[1]}`, 'dv'];
  }
  function verdictPead(it, ignoreHeld) {   // 2.9.157: ignoreHeld = would it be a buy if you did not hold it (Today's "already held" rows)
    const p = P(it), pl = p.plan || {}, g = p.grade || null, s = pl.signal || it.entrySignal, hp = ignoreHeld ? null : heldPos(it);
    if (hp) return ['Held', `in your trades since ${dt(hp.entryDate)}`, 'held'];
    const ev = p.evidence ? num(p.evidence.score) : null, e = num(pl.entry), sl = num(pl.sl);
    if (pl.regimeBlock) return ['Avoid', 'bear market: no new trades', 'bear'];
    if (px(it).base_broken) return ['Avoid', 'closed below the result-day low: the setup is broken', 'broken'];
    if (!liquidOk(it)) return ['Avoid', 'not liquid enough to trade', 'liq'];
    if (SIGNAL[s] && SIGNAL[s][1] === 'no') return ['Avoid', lc1(SIGNAL[s][0]), 'no'];
    if (p.surveillance && p.surveillance.level === 'BLOCK') return ['Avoid', 'exchange surveillance', 'surv'];
    if (ev !== null && ev < 0) return ['Avoid', `evidence score ${evNum(ev)}: it lacks what made money in the 8-year test`, 'ev'];
    if (pl.handsBlock) return ['Avoid', 'gave back too much since the result (weak hands)', 'hands'];
    if (g && g.tier === 'D') return ['Avoid', `weak setup${(g.cons || [])[0] ? ': ' + g.cons[0] : ''}`, 'd'];
    // evidence is fixed on the reaction day, so under +2 this result never becomes a buy (2024-26: those made nothing)
    if (pl.evidenceBlock || (ev !== null && ev < 2)) return ['Avoid', `evidence score ${evNum(ev)}; a buy needs +2 or more`, 'ev'];
    if (s === 'ENTRY_TRIGGERED') return ['Avoid', `missed: its entry was ${pl.triggeredOn ? dt(pl.triggeredOn) : 'earlier'}, buying now is late`, 'late'];
    if (e === null || sl === null || !BUY_SIG.has(s)) return ['Watch', lc1(sig(it)[0]), 'wait'];
    if (!g || !(g.tier === 'A' || (g.tier === 'B' && px(it).stage?.stage === 2)))
      return ['Watch', g && g.tier === 'B' ? 'grade B without a Stage 2 trend' : (g && (g.cons || [])[0]) || 'not graded yet', 'grade'];
    const price = num(p.live?.price) ?? num(it.priceContext?.lastClose);
    if (price === null) return ['Watch', 'no price yet', 'price'];
    if (p.liquidity?.pass !== true) return ['Watch', 'liquidity not checked yet', 'liq'];
    const above = (price / e - 1) * 100, risk = price > sl ? (price - sl) / price * 100 : null;
    if (above < 0) return ['Watch', `${(-above).toFixed(1)}% under its trigger ${inr(e)}`, 'under'];
    if (above > 3) return ['Watch', `${above.toFixed(1)}% past its trigger: wait for a pullback`, 'past'];
    if (risk === null || risk > 10) return ['Watch', `risk ${risk === null ? '—' : risk.toFixed(1) + '%'} to the stop (max 10%)`, 'risk'];
    return ['Buy', `at its trigger ${inr(e)}; stop ${inr(sl)}, risk ${risk.toFixed(1)}%`, 'buy'];
  }
  const vPill = v => `<span class="vpill ${V_CLASS[v[0]] || ''}">${v[0]}</span>`;
  // 2.9.49: Screener (owner request: "one page, easy to access, like a stock screener"). One sortable
  // table of every liquid declared result with quick filters. Display only: same data as the Radar.
  // 2.9.110 (owner, 5 Dec): the grade answers "a buy today, at today's price?", so a stock that ran past its buy
  // point falls from A to C. Show the grade it had on the day its entry triggered next to today's grade.
  function gradeWas(it, last, long) {
    const w = P(it).gradeAtEntry;
    if (!w || !w.tier) return '';
    const e = num(w.entry), l = num(last), ch = e && l ? (l / e - 1) * 100 : num(w.sincePct);
    const tip = 'Grade on the day its entry triggered (recorded since 23 Nov). Today\'s grade is about buying at today\'s price.';
    const tone = ch === null ? '' : ch >= 0 ? ' up' : ' down';
    return long
      ? `<span class="gwas" title="${tip}">${w.tier === grade(it).tier ? 'Also' : 'Was'} <b>${w.tier}</b> when it triggered ${dt(w.date)} at ${inr(e)}${ch !== null ? `: <b class="${tone.trim()}">${pct(ch)}</b> since` : ''}</span>`
      : `<span class="gwas" title="${tip}">was ${w.tier} ${dt(w.date)}${ch !== null ? ` <b class="${tone.trim()}">${pct(ch)}</b>` : ''}</span>`;
  }
  const SCR_FILTERS = [
    ['alive', 'Setup still valid', it => (P(it).plan?.signal in RADAR) && !['BELOW_MCAP', 'SURVEILLANCE'].includes(P(it).plan?.signal) && !px(it).base_broken],
    ['ab', 'Grade A or B', it => ['A', 'B'].includes(grade(it).tier)],
    ['wasab', 'Was A/B at trigger', it => ['A', 'B'].includes((P(it).gradeAtEntry || {}).tier)],     // 2.9.110
    ['entry', 'Buy now', it => /^ENTRY_(EARLY|PULLBACK|BREAKOUT)$/.test(P(it).plan?.signal || '')],
    ['near', 'Near entry', it => ['NEAR_ENTRY', 'PULLBACK_ZONE'].includes(P(it).plan?.signal)],
    ['stage2', 'Uptrend (Stage 2)', it => px(it).stage?.stage === 2],
    ['hands', 'Not weak hands', it => !!P(it).hands?.label && P(it).hands.label !== 'WEAK'],      // 2.9.113: strong is no better than mixed; weak is the warning
    ['rs80', 'RS 80+', it => num(P(it).rsRating) !== null && P(it).rsRating >= 80],
    ['rsup', 'RS rising', it => (rs4w(it) ?? -99) >= 10],                                           // 2.9.142: up 10+ in 4 weeks
    ['e50', 'Above 50 EMA', it => (emaDist(it, 'ema50') ?? -1) >= 0],                                // 2.9.142
    ['smart', 'Smart money buying', it => P(it).smartMoney?.label === 'BUYING'],
    ['clean', 'Clean earnings', it => P(it).earningsQuality?.label === 'CLEAN'],
    ['strong', 'Strong earnings', it => P(it).strength === 'STRONG'],
    ['risk5', 'Risk up to 5%', it => num(grade(it).riskNowPct) !== null && grade(it).riskNowPct <= 5],
    ['high', 'Near 52-week high', it => num(it.priceContext?.distanceFrom52wHighPct) !== null && it.priceContext.distanceFrom52wHighPct >= -10],
    ['fav', 'Sector not out of favour', it => !['OUT_OF_FAVOUR', 'DETERIORATING'].includes(P(it).favour?.status)],
    ['nothold', 'Hide my trades', it => !heldPos(it)],
    ['nosurv', 'No exchange flags', it => !P(it).surveillance],
    ['edge2', 'Evidence +2', it => (P(it).evidence?.score ?? -9) >= 2],      // 2.9.112
    ['freesec', 'Sector free (one per sector)', it => !heldSectors().has(secOf(it))]
  ];
  // 2.9.85 (owner: "create a sector option in screener"): pick one sector, then optionally one industry in it.
  const secOf = it => (it.sector && it.sector !== '-' ? it.sector : P(it).sectorKey) || 'Other';
  const indOf = it => {                                            // NSE mixes 'HOSPITAL' and 'Hospital'
    const x = it.industry && it.industry !== '-' ? String(it.industry).trim() : 'Other';
    return x === x.toUpperCase() ? x.toLowerCase().replace(/(^|[\s&(/-])\w/g, c => c.toUpperCase()) : x;
  };
  function heldSectors() {                                         // sector -> the open trades in it
    const by = new Map((S.data?.items || []).map(it => [String(it.symbol).toUpperCase(), it]));
    const m = new Map();
    for (const p of S.data?.positions || []) {
      const it = by.get(String(p.symbol).toUpperCase()), sec = it ? secOf(it) : p.sector;
      if (sec) m.set(sec, [...(m.get(sec) || []), p.symbol]);
    }
    return m;
  }
  const scrLast = it => num(P(it).live?.price) ?? num(it.priceContext?.lastClose);
  const SCR_COLS = [
    ['sym', 'Stock', it => it.symbol, 'text'],
    ['verdict', 'What to do', it => V_RANK[verdict(it)[0]] * 1000 + (num(grade(it).score) ?? 0)],     // 2.9.114
    ['grade', 'PEAD grade', it => { const g = grade(it); return g.score === undefined || g.score === null ? null : ('DCBA'.indexOf(g.tier) + 1) * 1000 + g.score; }],   // 2.9.111: tier first (a C 84 is not above a B 80)
    ['edge', 'Evidence', it => P(it).evidence ? P(it).evidence.score : null],      // 2.9.112
    ['rs', 'RS', it => num(P(it).rsRating)],
    ['rs4w', 'RS change 4 wk', rs4w],                                                                         // 2.9.142
    ['signal', 'Signal', it => -(RADAR[P(it).plan?.signal] ?? 99)],
    ['stage', 'Stage', it => px(it).stage?.stage === 2 ? 2 : px(it).stage?.stage === 4 ? -1 : px(it).stage ? 0 : null],
    ['e50', 'vs 50 EMA', it => emaDist(it, 'ema50')],                                                // 2.9.142
    ['hands', 'Hands', it => P(it).hands?.known ? P(it).hands.passed / P(it).hands.known : null],
    ['last', 'Price', scrLast],
    ['trig', 'Buy above', it => { const e = num(P(it).plan?.entry), l = scrLast(it); return e !== null && l ? (e / l - 1) * 100 : null; }],
    ['stop', 'Stop', it => num(P(it).plan?.sl)],
    ['risk', 'Risk', it => num(grade(it).riskNowPct)],
    ['t1', 'Target 1', it => { const e = num(P(it).plan?.entry), sl = num(P(it).plan?.sl); return e !== null && sl !== null ? e + (e - sl) : null; }],
    ['react', 'Reaction', it => num(it.priceContext?.resultDayPct)],
    ['rev', 'Rev YoY', it => num(it.revenueYoY)],
    ['pat', 'Profit YoY', it => num(it.patYoY)],
    ['high', 'vs 52w high', it => num(it.priceContext?.distanceFrom52wHighPct)],
    ['date', 'Result', it => it.resultDate, 'text']
  ];
  // 2.9.149: on a phone the screener opens with the core columns and chips; "More columns" / "More filters" show the rest
  const SCR_CORE = new Set(['sym', 'verdict', 'grade', 'rs', 'rs4w', 'last', 'trig', 'stop', 'risk']);
  const CHIP_CORE = new Set(['alive', 'ab', 'entry', 'near', 'stage2', 'rs80', 'rsup', 'e50']);
  // 2.9.141: a band of column groups over the screener head, as on the bigger screeners (display only)
  const SCR_GRP = { sym: 'Stock', verdict: 'Setup quality', grade: 'Setup quality', edge: 'Setup quality', rs: 'Setup quality', rs4w: 'Setup quality', e50: 'Setup quality', signal: 'Setup quality', stage: 'Setup quality', hands: 'Setup quality',
    last: 'Levels', trig: 'Levels', stop: 'Levels', risk: 'Levels', t1: 'Levels', react: 'Result', rev: 'Result', pat: 'Result', high: 'Result', date: 'Result' };
  function scrGroups(cols = SCR_COLS) {
    const out = [];
    cols.forEach(c => { const g = SCR_GRP[c[0]] || ''; const last = out[out.length - 1]; if (last && last[0] === g) last[1]++; else out.push([g, 1]); });
    return `<tr class="scr-grp">${out.map(([g, n]) => `<th scope="colgroup"${n > 1 ? ` colspan="${n}"` : ''}>${esc(g)}</th>`).join('')}</tr>`;
  }
  function scrState() {
    if (!S.scr) { let f = {}; const D = '{"stage2":true,"rs80":true,"e50":true}';   // 2.9.154: opens on Stage 2, RS 80+, above the 50 EMA
      try { f = JSON.parse(store.get('scr2', D)) || {}; } catch (e) { f = JSON.parse(D); }
      S.scr = { f, sort: store.get('scrSort', 'verdict'), dir: store.get('scrDir', 'desc'), shown: 60, all: store.get('scrAll', '') === '1', allF: store.get('scrAllF', '') === '1',
                sec: store.get('scrSec', ''), ind: store.get('scrInd', '') }; }
    return S.scr;
  }
  // 2.9.174 (owner, 26 Dec: "not showing price and buying range is problematic"): every Screener and PEAD row says its
  // levels on the line under the name, where a phone shows it, or plainly why it has none. Levels come only from the
  // data: your open trade, the PEAD plan, or the Darvas zone for the next session. Nothing is worked out here.
  const vTxt = t => String(t).replace(/\b(the|its) trigger\b/g, '$1 buy point');   // 2.9.174: plain word on the row
  function rowLevels(it) {
    const r = rowLevels0(it), same = heldPos(it) ? [] : (heldSectors().get(secOf(it)) || []).filter(x => x !== it.symbol);
    return same.length && !r.none ? Object.assign({}, r, { txt: `${r.txt} · skip: you hold ${same.join(', ')} in this sector`, skip: true }) : r;
  }
  function rowLevels0(it) {
    const hp = heldPos(it), pl = P(it).plan || {}, e = num(pl.entry), sl = num(pl.sl), sg = pl.signal || it.entrySignal;
    if (hp) { const st = stopNow(hp); return { txt: `You hold it · stop now ${inr(st)}`, stop: st }; }
    const dr = dvRowOf(it.symbol), z = dr && dr.next && dr.next.ok && !(dr.noEntry || []).length ? dr.next : null;
    const dvz = z ? { txt: `Darvas zone ${zoneTxt(z)} · stop ${inr(z.stop)}`, buy: num(z.low), stop: num(z.stop), dv: true } : null;
    if (dvz && verdict(it)[2] === 'dv') return dvz;   // the Darvas setup is the live one; the results levels are not a buy
    const no = verdictPead(it)[0] === 'Avoid';
    if (e !== null && sl !== null) return { txt: `${no ? 'Entry zone' : 'Buy'} ${inr(e)}–${inr(e * 1.03)} · stop ${inr(sl)}${no ? ' (not a buy now)' : ''}`, buy: e, stop: sl };
    if (dvz) return dvz;
    const rk = num(pl.riskPct);
    const why = px(it).base_broken ? 'No buy level: it closed below the result-day low'
      : sg === 'RISK_TOO_WIDE' ? `No buy level: the stop would be ${rk !== null ? rk.toFixed(1) + '% away' : 'too far away'} (max 10%)`
      : sg === 'WATCH' ? 'No buy level yet: no entry signal so far'
      : sg === 'WAIT_CONCALL' ? 'No buy level until the concall is out'
      : sg === 'ENTRY_TRIGGERED' ? 'No buy level: the entry has passed'
      : 'No buy level under your rules';
    return { txt: why, none: true };
  }
  function viewScreen() {
    const st = scrState();
    const base = declared().filter(it => P(it).grade && liquidOk(it)).filter(matches);
    const chipped = base.filter(it => SCR_FILTERS.every(([k, , fn]) => !st.f[k] || fn(it)));
    const held = heldSectors();
    // 2.9.86: strongest sector first (median RS rating of its liquid stocks, from sectorHeat); no rating last, A-Z
    const secRs = new Map((S.data.sectorHeat || []).filter(h => num(h.rs) !== null).map(h => [h.sector, num(h.rs)]));
    const secCount = new Map(), allSecs = [...new Set(base.map(secOf))]
      .sort((a, b) => (secRs.has(b) - secRs.has(a)) || ((secRs.get(b) ?? 0) - (secRs.get(a) ?? 0)) || a.localeCompare(b));
    chipped.forEach(it => secCount.set(secOf(it), (secCount.get(secOf(it)) || 0) + 1));
    if (st.sec && !allSecs.includes(st.sec)) st.sec = st.ind = '';
    const inSec = chipped.filter(it => !st.sec || secOf(it) === st.sec);
    const indCount = new Map(), allInds = st.sec ? [...new Set(base.filter(it => secOf(it) === st.sec).map(indOf))].sort((a, b) => a.localeCompare(b)) : [];
    inSec.forEach(it => indCount.set(indOf(it), (indCount.get(indOf(it)) || 0) + 1));
    if (st.ind && !allInds.includes(st.ind)) st.ind = '';
    let list = inSec.filter(it => !st.ind || indOf(it) === st.ind);
    const col = SCR_COLS.find(c => c[0] === st.sort) || SCR_COLS[1], sgn = st.dir === 'asc' ? 1 : -1;
    list = list.slice().sort((a, b) => {
      const x = col[2](a), y = col[2](b);
      if (x === null || x === undefined) return (y === null || y === undefined) ? 0 : 1;      // missing values last, either way
      if (y === null || y === undefined) return -1;
      return (col[3] === 'text' ? String(x).localeCompare(String(y)) : x - y) * sgn || grade(b).score - grade(a).score;
    });
    const n = SCR_FILTERS.filter(([k]) => st.f[k]).length + (st.sec ? 1 : 0) + (st.ind ? 1 : 0);
    const secFav = st.sec ? (base.find(it => secOf(it) === st.sec && P(it).favour?.status) ? P(base.find(it => secOf(it) === st.sec && P(it).favour?.status)).favour.status : null) : null;
    const opt = (v, label, on) => `<option value="${esc(v)}"${on ? ' selected' : ''}>${esc(label)}</option>`;
    const picker = `<div class="scr-pick">
        <label><span>Sector, strongest first</span><select class="scr-sel" data-scrsel="sec" aria-label="Sector">${opt('', `All sectors (${chipped.length})`, !st.sec)}${allSecs.filter(x => (secCount.get(x) || 0) > 0 || st.sec === x).map(x => opt(x, `${secRs.has(x) ? `RS ${Math.round(secRs.get(x))} · ` : ''}${x} (${secCount.get(x) || 0})${held.has(x) ? ' · held' : ''}`, st.sec === x)).join('')}</select></label>
        ${st.sec ? `<label><span>Industry</span><select class="scr-sel" data-scrsel="ind" aria-label="Industry">${opt('', `All in ${st.sec} (${inSec.length})`, !st.ind)}${allInds.map(x => opt(x, `${x} (${indCount.get(x) || 0})`, st.ind === x)).join('')}</select></label>` : ''}
      </div>${st.sec ? `<p class="note keep scr-secnote">${held.has(st.sec) ? `<span class="tag watch">You hold ${esc(held.get(st.sec).join(', '))} here</span> One trade per sector: a new one in ${esc(st.sec)} breaks that rule.` : `<span class="tag go">No open trade here</span> A new trade in ${esc(st.sec)} keeps one per sector.`}${secFav && FAV[secFav] ? ` Sector favour: <b>${esc(FAV[secFav][0])}</b>.` : ''}${(() => { const h = (S.data.sectorHeat || []).find(x => x.sector === st.sec), r = [...secRs.keys()].indexOf(st.sec); return h ? ` Strength: rank <b>${r + 1} of ${secRs.size}</b>, median RS ${Math.round(num(h.rs))}, 1 month ${pct(h.m1)}, 3 months ${pct(h.m3)}.` : ''; })()}</p>` : ''}`;
    const cell = (it, k) => {
      const pl = P(it).plan || {}, g = grade(it), h = P(it).hands, sg = px(it).stage, last = scrLast(it), e = num(pl.entry), sl = num(pl.sl), s = sig(it);
      switch (k) {
        case 'sym': { const lv = rowLevels(it); return `<td class="scr-sym"><b>${esc(it.symbol)}</b>${heldPos(it) ? ' <span class="tag go">held</span>' : ''}<span>${esc(st.sec ? indOf(it) : secOf(it))}</span><span class="scr-lv${lv.none ? ' none' : lv.skip ? ' skip' : ''}">${inr(last)}${lv.none ? '' : ' now'} · ${esc(lv.txt)}</span></td>`; }
        case 'verdict': { const v = verdict(it); return `<td class="scr-v">${vPill(v)}<span>${esc(vTxt(v[1]))}</span></td>`; }
        case 'grade': return `<td><span class="gpill g${g.tier}" title="PEAD (results) grade; it does not judge Darvas setups">${g.tier} ${g.score}</span>${gradeWas(it, last, false)}</td>`;
        case 'edge': return `<td>${P(it).evidence ? evTag(P(it).evidence).trim() : '—'}</td>`;
        case 'rs': { const r = num(P(it).rsRating); return `<td class="n">${r === null ? '—' : `<b class="${r >= 80 ? 'up' : r < 40 ? 'down' : ''}">${r}</b>`}</td>`; }
        case 'rs4w': { const c = rs4w(it); return `<td class="n">${c === null ? '—' : `<b class="${c > 0 ? 'up' : c < 0 ? 'down' : ''}">${c > 0 ? '+' : c < 0 ? '−' : ''}${Math.abs(c)}</b>`}</td>`; }
        case 'e50': { const d = emaDist(it, 'ema50'); return `<td class="n ${cls(d)}">${pct(d)}</td>`; }
        case 'signal': return `<td><span class="tag ${s[1]}">${esc(s[0])}</span></td>`;
        case 'stage': return `<td>${sg ? `<span class="tag ${sg.stage === 2 ? 'good' : sg.stage === 4 ? 'bad' : ''}">${sg.stage === 2 ? 'Stage 2' : sg.stage === 4 ? 'Stage 4' : 'No'}</span>` : '—'}</td>`;
        case 'hands': return `<td>${h && HANDS[h.label] ? `<span class="tag ${HANDS[h.label][1]}">${h.passed}/${h.known}</span>` : '—'}</td>`;
        case 'last': return `<td class="n">${inr(last)}</td>`;
        case 'trig': { const lv = rowLevels(it), b = e ?? lv.buy ?? null; return `<td class="n">${b !== null ? `${inr(b)}<span>${lv.dv && e === null ? 'Darvas zone' : last ? (b > last ? `${((b / last - 1) * 100).toFixed(1)}% away` : `${((last / b - 1) * 100).toFixed(1)}% above`) : ''}</span>` : '—'}</td>`; }
        case 'stop': { const lv = rowLevels(it); return `<td class="n">${inr(sl ?? lv.stop ?? null)}</td>`; }
        case 'risk': return `<td class="n">${num(g.riskNowPct) !== null ? num(g.riskNowPct).toFixed(1) + '%' : '—'}</td>`;
        case 't1': return `<td class="n">${e !== null && sl !== null ? inr(e + (e - sl)) : '—'}</td>`;
        case 'react': return `<td class="n"><b class="mv ${cls(it.priceContext?.resultDayPct)}">${pct(it.priceContext?.resultDayPct)}</b><span>${num(it.priceContext?.relativeVolume) !== null ? num(it.priceContext.relativeVolume).toFixed(1) + 'x vol' : ''}</span></td>`;
        case 'rev': return `<td class="n ${cls(it.revenueYoY)}">${pct(it.revenueYoY)}</td>`;
        case 'pat': return `<td class="n ${cls(it.patYoY)}">${it.patYoYTurnaround ? 'turnaround' : pct(it.patYoY)}</td>`;
        case 'high': return `<td class="n">${pct(it.priceContext?.distanceFrom52wHighPct)}</td>`;
        case 'date': return `<td class="n">${dt(it.resultDate)}</td>`;
        default: return '<td></td>';
      }
    };
    const cols = st.all ? SCR_COLS : SCR_COLS.filter(c => SCR_CORE.has(c[0]) || c[0] === st.sort);
    const rows = list.slice(0, st.shown).map(it => {
      const open = S.open.has(it.eventId);
      return `<tr class="scr-row" role="button" tabindex="0" aria-expanded="${open}" data-id="${esc(it.eventId)}">${cols.map(c => cell(it, c[0])).join('')}</tr>${open ? `<tr class="scr-detail"><td colspan="${cols.length}"><div class="scr-detail-in">${radarLevels(it)}${card(it)}</div></td></tr>` : ''}`;
    }).join('');
    return `${picker}<div class="scr-chips" role="group" aria-label="Quick filters">${SCR_FILTERS.filter(([k]) => st.allF || CHIP_CORE.has(k) || st.f[k]).map(([k, label]) => `<button type="button" class="scr-chip" data-scr="${k}" aria-pressed="${!!st.f[k]}">${label}</button>`).join('')}<button type="button" class="scr-chip clear" data-scr="__chips">${st.allF ? 'Fewer filters' : `More filters (${SCR_FILTERS.filter(([k]) => !CHIP_CORE.has(k)).length})`}</button>${n ? '<button type="button" class="scr-chip clear" data-scr="__clear">Clear</button>' : ''}</div>
      <p class="note"><b>${list.length}</b> of ${base.length} liquid results${n ? ` match ${n} filter${n > 1 ? 's' : ''}` : ''}. Tap a column to sort, tap a stock for its plan and chart. <button type="button" class="linkbtn" data-scr="__cols">${st.all ? 'Show fewer columns' : `Show all ${SCR_COLS.length} columns`}</button></p>
      <div class="scr-status"><span>Results ${S.data.liveQuarter ? esc(S.data.liveQuarter) + ' · ' : ''}<b>${list.length}</b> stocks match</span><span>Sorted by <b>${esc(col[1])}</b>, ${st.dir === 'asc' ? 'low to high' : 'high to low'}</span></div>
      ${copyBar(list, 'screen')}
      ${list.length ? `<div class="tscroll scr-wrap"><table class="scr"><thead>${scrGroups(cols)}<tr>${cols.map(c => `<th data-scrsort="${c[0]}" role="button" tabindex="0" aria-sort="${st.sort === c[0] ? (st.dir === 'asc' ? 'ascending' : 'descending') : 'none'}">${c[1]}${st.sort === c[0] ? (st.dir === 'asc' ? ' ▲' : ' ▼') : ''}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>
      ${list.length > st.shown ? `<button type="button" class="scr-more" data-scr="__more">Show ${Math.min(60, list.length - st.shown)} more</button>` : ''}` : '<div class="empty">No stock passes every filter. Remove one to widen the list.</div>'}`;
  }
  function viewRadar() {
    const all = radarAll().filter(matches);
    const held = all.filter(it => heldPos(it)), rest = all.filter(it => !heldPos(it));
    if (!all.length) return `<div class="empty">Nothing on the radar yet. A stock lands here once its reaction session has traded and the setup is still alive (base intact, earnings good enough, liquid).</div>`;
    // 2.9.114: grouped by the one verdict (Buy / Watch / Avoid); inside a group the best grade first
    const tierRank = it => 'DCBA'.indexOf(grade(it).tier);
    const toBuy = it => { const e = num(P(it).plan?.entry), l = scrLast(it); if (e === null || !l) return 999; return l < e ? (e / l - 1) * 100 : l > e * 1.03 ? (l / (e * 1.03) - 1) * 100 : 0; };
    const by = v => rest.filter(it => verdict(it)[0] === v).sort((x, y) => (v === 'Watch' ? toBuy(x) - toBuy(y) : 0)   // Watch: closest to a buy first
      || tierRank(y) - tierRank(x) || grade(y).score - grade(x).score);
    const buy = by('Buy'), watch = by('Watch'), avoid = by('Avoid');
    const led = l => `<div class="ledger">${l.map(radarRow).join('')}</div>`;
    return copyBar(rest, 'radar') + `<details class="about"><summary>How the verdict works</summary>
      <p><b>Buy</b>: the same test as the phone alert. A live entry signal, grade A (or B in a Stage 2 trend), price at or up to 3% above the trigger, risk to the stop 10% or less, and nothing blocking it (bear market, evidence under +2, weak hands). Buy only 3:15-3:25 pm if it is still above the trigger. <b>Watch</b>: can still become a buy; the line under the name says what is missing (usually the price: under the trigger, or run too far past it). <b>Avoid</b>: not a buy under your rules: evidence under +2 (fixed on the result day), the entry already missed, weak hands, a D grade or a broken base. Some Avoid stocks keep rising; the rules pass on them because, over 8 years, that kind made little or lost. Tap a stock for its grade, evidence, levels and chart.</p>
      <p>The grade (inside each stock) ranks best to worst for taking only a few trades: how ready the setup is, earnings quality, risk from today's price to the stop, the reaction and where the result day closed, distance from the 52-week high, climax volume, run-up before the result, volume since, strength against its sector index, sector favour and red flags. Tap a row for the full card. A ranking to help you choose, not a rule.</p><p>Weak hands since the result also makes a waiting entry watch only and keeps a stock out of A (8 years: weak-hands entries made about a third of the others; strong hands was no better than mixed).</p><p>Since 5 Dec the grade also needs <b>evidence</b>: an A needs evidence +2 or more (near the 52-week high, Stage 2, RS 80+; minus points for 25%+ below the high, RS under 50, a falling 60 days, a bottom-third industry). A waiting entry under +2 is watch only: in 2024-26 those made nothing, and those under 0 lost money every year.</p><p>The grade is about buying <b>today, at today's price</b>. A stock that ran more than 3% past its trigger drops to C ("wait for a pullback") even while it keeps winning; "was A" under the name shows the grade it had when its entry triggered and the move since.</p></details>
      <h3 class="radar-sub">${vPill(['Buy'])} at the trigger now <span class="meta">(${buy.length})</span></h3>
      ${buy.length ? led(buy) : '<p class="meta">None right now. The phone alert comes the moment one gets there.</p>'}
      <h3 class="radar-sub">${vPill(['Watch'])} can still become a buy <span class="meta">(${watch.length})</span></h3>
      ${watch.length ? led(watch) : '<p class="meta">None.</p>'}
      ${avoid.length ? `<details class="td"><summary>${vPill(['Avoid'])} ${avoid.length} not a buy under your rules</summary>${led(avoid)}</details>` : ''}
      ${held.length ? `<h3 class="radar-sub">${vPill(['Held'])} already in your trades <span class="meta">(${held.length})</span></h3>${led(held)}` : ''}
      ${epPaper()}${earlyPaper(['PEAD_DAY0', 'PEAD_DAY1'])}`;
  }
  // 2.9.103 (owner, 4 Dec: "the gap-up result-day entry on paper only"): Qullamaggie / Stockbee's Episodic Pivot
  // 2.9.105 (owner, 5 Dec: "go for 1 2 and 3"): paper tests of the earlier entries from the 8-year backtest.
  function earlyPaper(kinds) {
    const ep = S.data.earlyPaper;
    if (!ep || !ep.kinds) return '';
    const R = v => num(v) === null ? '—' : `${num(v) > 0 ? '+' : ''}${num(v).toFixed(2)}R`, ru = ep.rules || {};
    const about = { PEAD_DAY0: `Bought at the result-reaction day's close (in practice 3:15-3:25 pm) when it closed +${ru.minReactPct}% or more and within ${ru.nearHighPct}% of its 52-week high; stop 1% under that day's low (at least one day's average range), risk at most ${ru.peadMaxRiskPct}%; your exit rule with the +3R wide trail. 8-year backtest: +0.64R a trade, positive in every year 2019-2026.`,
      PEAD_DAY1: `The same result, bought on day 2's close when it holds at or above the reaction close. 8-year backtest: +0.68R a trade, 59% won.`,
      DV_4PCT: `Bought at the close of the 4% screen day itself instead of waiting for the 10 EMA pullback: Stage 2, NIFTY 500 above its 50 EMA, stop under the day's low (at least one day's average range), risk at most ${ru.dvMaxRiskPct}%; Darvas v2 exit (half at +2R, 10 EMA trail after +0.5R). 8-year backtest: +0.34R a trade vs +0.20R for the pullback entry; as a portfolio +20% a year vs +12.6%.` };
    const row = r => `<div class="dv-row"><div class="dv-top"><b class="dv-name">${esc(r.symbol)}</b><span class="meta">${dt(r.date)}${r.replayed ? ' · replayed' : ' · live'}</span><span class="dv-px n ${cls(r.r)}">${R(r.r)}</span></div>
      <div class="dv-sub">${r.kind === 'DV_4PCT' ? `4% day${num(r.gapPct) !== null ? `, opened ${pct(r.gapPct)}` : ''}` : `Result day ${pct(r.reactPct)}, ${num(r.belowHighPct) !== null ? num(r.belowHighPct).toFixed(1) + '% under the 52-week high' : ''}`} · bought ${inr(r.entry)}, stop ${inr(r.stop)} (${num(r.riskPct) !== null ? num(r.riskPct).toFixed(1) : '—'}%) · ${r.closed ? (r.how === 'STOP' ? 'stopped' : 'closed') + (r.exitOn ? ' ' + dt(r.exitOn) : '') : `open, last ${inr(r.last)}`}${r.halfOn ? ` · half sold ${dt(r.halfOn)}` : ''}</div></div>`;
    return kinds.map(k => {
      const g = ep.kinds[k];
      if (!g) return '';
      return `<details class="td"><summary>Paper test: ${esc(g.label)} (${g.trades} trades, ${R(g.totalR)})</summary>
        <p class="note">${about[k] || ''} Paper only, no alerts: it does not change ${k === 'DV_4PCT' ? 'Darvas' : 'PEAD'}. ${ep.costPct}% costs.</p>
        <p class="meta">Since ${dt(ep.since)}: ${g.trades} trades (${g.closed} closed, ${g.open} open), ${g.won} up, total <b class="${cls(g.totalR)}">${R(g.totalR)}</b>, average ${R(g.avgR)}, median ${R(g.medianR)}; ${g.live} logged on the day ("live"), the rest replayed from this season.</p>
        <div class="dv-list">${(g.rows || []).map(row).join('') || '<p class="meta">No trade yet.</p>'}</div></details>`;
    }).join('');
  }
  function epPaper() {
    const ep = S.data.epPaper;
    if (!ep || !ep.summary) return '';
    const s = ep.summary, R = v => num(v) === null ? '—' : `${num(v) > 0 ? '+' : ''}${num(v).toFixed(2)}R`;
    const row = r => `<div class="dv-row"><div class="dv-top"><b class="dv-name">${esc(r.symbol)}</b><span class="meta">${dt(r.date)}${r.replayed ? ' · replayed' : ' · live'}</span><span class="dv-px n ${cls(r.r)}">${R(r.r)}</span></div>
      <div class="dv-sub">Gap ${pct(r.gapPct)} on ${num(r.rvol) !== null ? num(r.rvol).toFixed(1) : '—'}x volume · bought ${inr(r.entry)}, stop ${inr(r.stop)} (${num(r.riskPct) !== null ? num(r.riskPct).toFixed(1) : '—'}%) · ${r.closed ? (r.how === 'STOP' ? 'stopped' : 'closed') + (r.exitOn ? ' ' + dt(r.exitOn) : '') : `open, last ${inr(r.last)}`}${r.strength ? ' · ' + esc(String(r.strength).toLowerCase()) + ' results' : ''}</div></div>`;
    return `<details class="td"><summary>Paper test: buying the gap-up result day (${s.trades} trades, ${R(s.totalR)})</summary>
      <p class="note">Kullamägi's / Stockbee's "episodic pivot": the result day gapped up ${ep.rules.gapPct}%+ on ${ep.rules.rvol}x+ volume and closed in the upper half of its range. Bought at that day's close (in practice 3:15-3:25), stop 1% under its low (at most ${ep.rules.maxRiskPct}% risk), then your exit rule; ${ep.rules.costPct}% costs. Paper only, no alerts: it does not change PEAD. Backtest over 4 seasons: 107 trades, positive in every season, median +0.23R.</p>
      <p class="meta">Since ${dt(s.since)}: ${s.trades} trades (${s.closed} closed, ${s.open} open), ${s.won} up, total <b class="${cls(s.totalR)}">${R(s.totalR)}</b>, average ${R(s.avgR)}, median ${R(s.medianR)}. "Replayed" rows were found after the day (this season's back-fill); "live" rows were logged on the day.</p>
      <div class="dv-list">${(ep.rows || []).map(row).join('')}</div></details>`;
  }
  // 2.9.44: the owner asked for targets and the trailing stop on every Radar
  // row. Display only, from the existing rules: target 1 = +1R (stop moves to
  // cost on a close above it), target 2 = +2R; trail on the 21 EMA after +1R.
  function radarLevels(it) {
    const pl = P(it).plan || {}, e = num(pl.entry), sl = num(pl.sl);
    if (e === null || sl === null || !(e > sl)) return '';
    const r = e - sl, e10 = num(px(it).ema10), e20 = num(px(it).ema20);
    // 2.9.46: shares to buy from the capital and risk-per-trade set at the top of the page (this browser only)
    const cap = num(store.get('cap', 1000000)), rk = num(store.get('risk', 1)), rf = num(pl.regimeFactor) ?? 1, frac = (num(pl.sizeFraction) ?? 1) * rf;   // 2.9.109
    const byRisk = cap && rk ? Math.floor(Math.floor(cap * rk / 100 / r) * frac) : 0;
    const capPct = num(store.get('pcap', 15)) ?? 15, byCap = cap ? Math.floor(cap * capPct / 100 / e) : 0;   // one trade never above the PEAD budget
    const qty = Math.min(byRisk, byCap);
    const size = rf === 0 ? '<br><span class="meta"><span class="tag bad">Bear market: no new trades</span></span>' : pl.evidenceBlock ? `<br><span class="meta"><span class="tag warn">Watch only: evidence ${evNum(pl.evidence)}</span> a waiting entry is traded at +2 or more.</span>` : pl.handsBlock ? '<br><span class="meta"><span class="tag warn">Watch only: weak hands</span> since the result; a waiting entry is not traded with weak hands.</span>' : qty >= 1 ? `<br><span class="meta">Size: <b>${qty.toLocaleString('en-IN')} shares</b>${pl.stage === 'STARTER' ? ' (starter 1/3)' : ''}${pl.rsHalf ? ` (half size: RS ${Math.round(num(pl.rsRating))} under 50)` : ''}${rf < 1 ? ' (mixed market: half size)' : rf > 1 ? ' (bull market: 1.5x)' : ''} ≈ ${inr(qty * e, 0)}, risking ${inr(qty * r, 0)}${byCap < byRisk ? ` (held to ${capPct}% of capital)` : ` (${(rk * frac).toFixed(2).replace(/\.?0+$/, '')}% of capital)`}. Set capital and risk with the ⚙ button at the top.</span>` : '';
    return `<div class="radar-why radar-lv">Entry <b>${inr(e)}</b> · Stop <b>${inr(sl)}</b> <span class="meta">(${(r / e * 100).toFixed(1)}%)</span> · Target 1 <b>${inr(e + r)}</b> <span class="meta">+1R</span> · Target 2 <b>${inr(e + 2 * r)}</b> <span class="meta">+2R</span><br><span class="meta">TSL: the stop above until a close over Target 1; then cost ${inr(e)}. After that sell half on a close below the 10 EMA${e10 !== null ? ` (now ${inr(e10)})` : ''} and the rest below the 20 EMA${e20 !== null ? ` (now ${inr(e20)})` : ''}; from +3R (${inr(e + 3 * r)}) the 20 / 50 EMA.</span>${size}</div>`;
  }
  function radarRow(it) {
        const pl = P(it).plan || {}, s = sig(it), pc = it.priceContext || {}, live = P(it).live;
        const last = num(live?.price) ?? num(pc.lastClose), low = num(it.resultDayLow);
        const toBase = last !== null && low ? (last / low - 1) * 100 : null;
        const hp = heldPos(it);
        // 2.9.23: in a stock you hold, the levels are your fill's, not the theoretical trigger's.
        const trig = hp ? num(hp.oneR) : num(pl.entry), toTrig = last !== null && trig ? (trig / last - 1) * 100 : null;
        const open = S.open.has(it.eventId);
        const v = verdict(it);
        return `<div class="row radar-row" role="button" tabindex="0" aria-expanded="${open}" data-id="${esc(it.eventId)}">
          <div><div class="s">${esc(it.symbol)} ${vPill(v)}</div><div class="nm vreason">${esc(hp ? `you hold it: ${lc1(tradeAction(hp)[0])}` : vTxt(v[1]))}</div>${(lv => `<div class="nm scr-lv${lv.none ? ' none' : lv.skip ? ' skip' : ''}">${esc(lv.txt)}</div>`)(rowLevels(it))}</div>
          <div><div class="k">Reaction</div><div class="v ${cls(pc.resultDayPct)}">${pct(pc.resultDayPct)}${num(pc.relativeVolume) !== null ? ` <span class="meta">${num(pc.relativeVolume).toFixed(1)}x vol</span>` : ''}</div></div>
          <div><div class="k">${live?.price ? 'Live' : 'Last close'}</div><div class="v">${inr(last)}${oldClose(it)}</div></div>
          <div class="opt"><div class="k">Result-day low</div><div class="v">${inr(low)}${toBase !== null ? ` <span class="meta">${pct(toBase)}</span>` : ''}</div></div>
          <div><div class="k">${hp ? 'Your +1R' : trig ? 'Buy above' : 'Risk'}</div><div class="v">${trig ? `${inr(trig)}${toTrig !== null ? ` <span class="meta">${toTrig > 0 ? pct(toTrig) + ' away' : `${((last / trig - 1) * 100).toFixed(1)}% above`}</span>` : ''}` : (num(pl.riskPct) !== null ? `${num(pl.riskPct).toFixed(1)}%` : '—')}</div></div>
          <div class="chev" aria-hidden="true">›</div></div>
          ${open ? `<div class="row-detail"><div class="radar-tags"><span class="gpill g${grade(it).tier}" title="PEAD (results) grade: a results buy today, at today's price? It does not judge Darvas setups.">PEAD ${grade(it).tier} ${grade(it).score}</span>${P(it).gradeAtEntry ? `<span class="gwas-row">${gradeWas(it, last, true)}</span>` : ''} <span class="tag ${s[1]}">${esc(s[0])}</span>${(P(it).themes || []).map(t => ` <span class="tag theme">${esc(t)}</span>`).join('')}${stageTag(px(it).stage)}${handsTag(P(it).hands)}${P(it).evidence ? evTag(P(it).evidence) : edgeTag(P(it).edge)}${hp ? ' <span class="tag go">You hold</span>' : ''}${pl.stage === 'STARTER' ? ' <span class="tag watch">Starter 1/3</span>' : ''}${pl.rsHalf ? ` <span class="tag warn" title="RS rating under 50: half size (owner 4 Dec; logged entries RS 50+ +0.96R a trade, under 50 +0.14R)">Half size · RS ${Math.round(num(pl.rsRating))}</span>` : ''}${bigEnough(it) ? '' : ` <span class="tag pending">${num(it.marketCapCr) !== null ? `₹${Math.round(num(it.marketCapCr)).toLocaleString('en-IN')} Cr` : 'Mcap unknown'}</span>`}</div>
          ${(grade(it).pros.length || grade(it).cons.length) && !hp ? `<div class="radar-why grade-why">${grade(it).pros.length ? `<span class="up">+ ${esc(grade(it).pros.join(', '))}</span>` : ''}${grade(it).cons.length ? `${grade(it).pros.length ? '<br>' : ''}<span class="down">− ${esc(grade(it).cons.join(', '))}</span>` : ''}</div>` : ''}${hp ? '' : radarLevels(it)}
          <div class="radar-why">${P(it).rsSector && num(P(it).rsSector.rs1m) !== null ? `<span class="${cls(P(it).rsSector.rs1m)}">RS 1M ${num(P(it).rsSector.rs1m) > 0 ? '+' : ''}${num(P(it).rsSector.rs1m).toFixed(1)} pp vs ${esc(P(it).rsSector.index)}</span>. ` : ''}${hp ? `<b>You hold</b> since ${dt(hp.entryDate)} at ${inr(hp.entryPrice)}: stop ${inr(num(hp.swingStop) ?? num(hp.initialStop))}, +1R ${inr(hp.oneR)}${num(hp.rNow) !== null ? ` (now ${num(hp.rNow).toFixed(2)}R)` : ''}.` : ''}${hp && pl.signal === 'ENTRY_TRIGGERED' ? '' : (hp ? ' Screener: ' : '') + esc(pl.why || '')}</div>${card(it)}</div>` : ''}`;
  }
  // 2.9.12: My trades. Entry/stop come from master/positions.json (public repo:
  // symbol, date, price only); quantity is kept in this browser only.
  const POS = { HOLD: ['Hold', 'go'], TRAILING: ['Trailing (past +1R)', 'go'], BELOW_ENTRY: ['Below entry', 'watch'],
    SELL_HALF: ['Sell half: closed below the half line', 'warn'], EXIT_SWING: ['Exit', 'bad'], EXIT: ['Exit: closed below the stop', 'bad'], NO_DATA: ['Waiting for data', 'pending'] };
  // 2.9.68: one line per trade with what the rule says right now (live price; the rule acts on the close).
  // 2.9.147 (owner, 13 Dec: "All three", the action box): how far the price is from the line that sells and from the
  // next target, in %, so a glance shows what is close. Same lines as tradeAction; display only.
  function lineGaps(p) {
    const last = num(p.last); if (last === null || p.status === 'EXIT') return null;
    const dv = p.strategy === 'DARVAS', sold = (p.partialExits || []).length > 0;
    let below, bname, above = null, aname = '';
    if (dv) { below = num(p.trailStop) ?? num(p.swingStop) ?? num(p.initialStop); bname = p.trailArmed ? '10 EMA trail' : 'stop';
      if (!p.halfHit && !p.halfTouched) { above = num(p.halfTarget) ?? num(p.twoR); aname = 'sell half (+2R)'; } }
    else if (ownExit(p)) { below = sold ? num(p.ema20) : num(p.ema10); bname = sold ? '20 EMA (rest)' : '10 EMA (half)'; }
    else if (!p.oneRHit) { below = num(p.swingStop) ?? num(p.initialStop); bname = 'stop'; above = num(p.oneR); aname = '+1R'; }
    else { const restOnly = sold || p.halfHit; below = restOnly ? num(p.restStop) : num(p.halfStop);
      bname = restOnly ? 'rest line' : (p.halfLine || '10 EMA') + ' (half)'; if (!p.threeRHit) { above = num(p.threeR); aname = '+3R'; } }
    // 2.9.163: % of today's price, the same number as the card's "To stop" (was % of the line: 6.0% here, 5.7% there)
    return { below, bname, bpct: below ? (last - below) / last * 100 : null, above, aname, apct: above && above > last ? (above / last - 1) * 100 : null };
  }
  const gapText = g => !g ? '' : [g.bpct !== null ? `${g.bpct >= 0 ? g.bpct.toFixed(1) + '% above' : Math.abs(g.bpct).toFixed(1) + '% below'} ${esc(g.bname)}` : '', g.apct !== null ? `${g.apct.toFixed(1)}% to ${esc(g.aname)}` : ''].filter(Boolean).join(' · ');
  // on every tab but Today and My trades (which list every trade): only the trades that need a look now
  function actionStrip() {
    if (['today', 'trades'].includes(S.tab)) return '';
    const rows = (S.data.positions || []).map(p => ({ p, a: tradeAction(p), g: lineGaps(p) }))
      .filter(x => x.a[1] === 'bad' || x.a[1] === 'warn' || (x.g && x.g.bpct !== null && x.g.bpct < 3) || (x.g && x.g.apct !== null && x.g.apct < 1.5));
    if (!rows.length) return '';
    return `<section class="astrip" aria-label="Trades that need a look"><b>Needs a look</b>${rows.map(({ p, a, g }) => `<a href="#t-${esc(p.symbol)}"><span class="act ${a[1]}">${esc(p.symbol)}</span> ${esc(a[0])}<small>${gapText(g)}</small>${(t => t ? `<small class="prov">${esc(t)}</small>` : '')(provTag(p, a, true))}</a>`).join('')}</section>`;
  }
  // 2.9.149 (owner, 13 Dec review): an off-rule trade follows the exit the owner set when buying (MARSONS: half on a close
  // below the 10 EMA, the rest below the 20 EMA, an emergency stop), not the PEAD +1R plan. Display only.
  // 2.9.163 (owner, 19 Dec review): after the close (or on a weekend) the price is the close itself, so "if it closes
  // here" became wrong: CMLL closed under its 10 EMA on Fri 18 Dec and Saturday still said "Sell half if it closes
  // here". Once the price is a close, the line says it closed below and that the sell is due at the next session.
  const sessionOpenNow = () => { const hm = istHM(); return sessionDay() && hm >= 555 && hm < 930; };
  const atClose = p => !p.live || !sessionOpenNow();
  const lastSessionName = () => { const d = String(((S.data || {}).regime || {}).asOf || ''); if (!d) return 'last'; const wd = new Date(d + 'T00:00:00Z').toLocaleDateString('en-IN', { weekday: 'short', timeZone: 'UTC' }); return `${wd} ${dt(d)}`; };
  function tradeAction(p) {
    const a = tradeActionNow(p);
    if (/ if it closes here$/.test(a[0]) && atClose(p))
      return [a[0].replace(/ if it closes here$/, ': it closed below'), a[1], `${a[2]} · on the ${esc(lastSessionName())} close, so it is due at the next session; already done? tell Claude`];
    return a;
  }
  function tradeActionNow(p) {
    const last = num(p.last), stop = num(p.swingStop) ?? num(p.initialStop), half = num(p.halfStop), rest = num(p.restStop), oneR = num(p.oneR);
    if (last === null) return ['No price', '', '—'];
    if (p.status === 'EXIT') return ['Exit', 'bad', `closed below ${inr(rest ?? stop)}`];
    if (ownExit(p)) {
      const e10 = num(p.ema10), e20 = num(p.ema20), es = num(p.initialStop), sold = (p.partialExits || []).length > 0;
      if (es !== null && last < es) return ['Exit if it closes here', 'bad', `emergency stop ${inr(es)}`];
      if (e20 !== null && last < e20) return [sold ? 'Sell rest if it closes here' : 'Sell all if it closes here', 'bad', `20 EMA ${inr(e20)} (your exit)`];
      if (!sold && e10 !== null && last < e10) return ['Sell half if it closes here', 'bad', `10 EMA ${inr(e10)}; rest below the 20 EMA ${inr(e20)}`];
      if (sold) return ['Half sold; hold rest', 'good', `rest below the 20 EMA ${inr(e20)}`];
      if (e10 !== null && last < e10 * 1.01) return ['Near 10 EMA', 'warn', `half below ${inr(e10)} (your exit)`];
      return ['Hold', 'good', `your exit: half below the 10 EMA ${inr(e10)}, rest below the 20 EMA ${inr(e20)}`];
    }
    if (p.strategy === 'DARVAS') {                                   // 2.9.89 rules v2
      const tr = num(p.trailStop) ?? stop, ht = num(p.halfTarget), what = p.trailArmed ? '10 EMA trail' : 'stop';
      if (last < tr) return ['Exit if it closes here', 'bad', `${what} ${inr(tr)}`];
      if (ht !== null && last >= ht && !p.halfHit) return ['Sell half (+2R)', 'good', `+2R ${inr(ht)}`];
      // 2.9.163: the half sells with a limit order, so a high through +2R means it would have filled (ATHERENERG 18 Dec)
      if (p.halfTouched && !p.halfHit && !(p.partialExits || []).length) return ['+2R reached: half sold?', 'warn', `the high ${inr(p.halfTouched.high)} on ${dt(p.halfTouched.date)} went through the +2R limit ${inr(ht ?? p.halfTouched.target)}. Filled? tell Claude. If not, keep the limit there. The rest sells on a close below the ${what} ${inr(tr)}`];
      if (last < tr * 1.015) return [`Near ${what}`, 'warn', `${what} ${inr(tr)}`];
      return ['Hold', 'good', `${what} ${inr(tr)}${ht !== null && !p.halfHit ? `, half at ${inr(ht)}` : ''}`];
    }
    if (!p.oneRHit) {
      if (stop !== null && last < stop) return ['Exit if it closes here', 'bad', `stop ${inr(stop)}`];
      if (stop !== null && last < stop * 1.015) return ['Near stop', 'warn', `stop ${inr(stop)}`];
      if (oneR !== null && last >= oneR) return ['+1R: stop to cost on close', 'good', `cost ${inr(p.entryPrice)}`];
      return ['Hold', '', `stop ${inr(stop)}, +1R ${inr(oneR)}`];
    }
    if (rest !== null && last < rest) return ['Sell rest if it closes here', 'bad', `${esc(p.restLine && p.restLine !== 'cost' ? p.restLine + ' / cost' : '20 EMA / cost')} ${inr(rest)}`];
    const soldPart = (p.partialExits || []).length > 0;
    if (soldPart) return ['Half sold; hold rest', 'good', `rest below ${inr(rest)}`];
    // 2.9.94: INDHOTEL closed under the 10 EMA on 18 and 26-27 Nov after +1R; the row still said "Hold"
    if (p.halfHit) return ['Half was due: sell half', 'warn', `${p.halfHitAt?.date ? 'since ' + dt(p.halfHitAt.date) + ' · ' : ''}already sold? tell Claude · rest below ${inr(rest)}`];
    if (half !== null && last < half) return ['Sell half if it closes here', 'bad', `rest below ${inr(rest)}`];
    if (half !== null && last < half * 1.01) return [`Near ${esc(p.halfLine || '10 EMA')}`, 'warn', `half below ${inr(half)}`];
    return ['Hold', 'good', `half below ${inr(half)}${p.wideTrail ? ' (wide trail: +3R reached)' : ''}`];
  }
  // 2.9.149 (owner, 13 Dec review): each card shows the exit lines of its own plan. Darvas: stop or 10 EMA trail, the
  // +0.5R arm level and half at +2R (no +1R/+3R PEAD lines). Off-rule: the owner's exit. PEAD: unchanged.
  function tradeLevels(p, lv) {
    if (p.strategy === 'DARVAS') {
      const tr = num(p.trailStop) ?? num(p.swingStop) ?? num(p.initialStop);
      return lv(p.trailArmed ? 'Stop now (10 EMA trail)' : 'Stop now', inr(tr), 's')
        + lv(p.trailArmed ? 'Trail started (+0.5R)' : 'Trail starts at +0.5R', inr(p.armAt), p.trailArmed ? '' : 'e')
        + lv(p.halfHit || (p.partialExits || []).length ? 'Half target reached' : 'Sell half at +2R', inr(num(p.halfTarget) ?? num(p.twoR)), 'e')
        + lv('Rest trails the 10 EMA', inr(p.ema10));
    }
    if (ownExit(p)) {
      const sold = (p.partialExits || []).length > 0;
      return lv('Emergency stop', inr(p.initialStop), 's')
        + lv(sold ? 'Half sold' : 'Sell half below (10 EMA)', sold ? '—' : inr(p.ema10), 's')
        + lv('Sell rest below (20 EMA)', inr(p.ema20), 's')
        + lv('Exit plan', 'yours (off-rule)');
    }
    return lv(p.oneRHit ? `Sell half below (${esc(p.halfLine || '10 EMA')})` : 'Stop now', inr(p.oneRHit ? p.halfStop : p.swingStop), 's')
      + lv(p.oneRHit ? `Sell rest below (${esc(p.restLine && p.restLine !== 'cost' ? p.restLine + ' / cost' : p.restLine === 'cost' ? 'cost' : '20 EMA / cost')})` : 'After +1R: stop at', inr(p.oneRHit ? p.restStop : p.entryPrice), 's')
      + lv(p.oneRHit ? '+1R reached' : '+1R (stop to cost)', inr(p.oneR), 'e') + lv(p.threeRHit ? '+3R reached: wide trail' : '+3R (trail widens)', inr(p.threeR));
  }
  // the card's plan line: an off-rule trade gets its own exit in words (the engine's note gives the PEAD plan)
  function planNote(p) {
    if (!ownExit(p)) return p.note || '';
    if ((p.partialExits || []).length) return `Off-rule: your own exit. Half sold; sell the rest on a close below the 20 EMA (${inr(p.ema20)}); emergency stop ${inr(p.initialStop)}.`;   // 2.9.152
    return `Off-rule: your own exit. Sell half on a close below the 10 EMA (${inr(p.ema10)}) and the rest on a close below the 20 EMA (${inr(p.ema20)}); emergency stop ${inr(p.initialStop)}.`;
  }
  // 2.9.157 (owner, 16 Dec: "Build all 7"): an exit or sell line worked out from a live price before 3:30 pm is
  // provisional: the rule acts on the close. Said on every place the line shows.
  function provTag(p, a, plain) {
    if (!p || !p.live || !p.at || !a) return '';
    const hm = istHM();
    if (!sessionDay() || hm < 555 || hm >= 930) return '';
    if (!(a[1] === 'bad' || a[1] === 'warn' || /sell|exit|stop to cost/i.test(a[0]))) return '';
    const t = new Date(p.at).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata' });
    return plain ? `live price ${t}, not the close` : `<small class="prov">From the live price at ${esc(t)}, not the close</small>`;
  }
  // 2.9.163: the trade cards follow the blotter's order (the one that needs action first), not the file order
  const URG = { bad: 0, warn: 1, good: 2, '': 3 };
  const byUrgency = list => list.map(p => ({ p, a: tradeAction(p) })).sort((x, y) => (URG[x.a[1]] ?? 3) - (URG[y.a[1]] ?? 3)).map(x => x.p);
  function blotter(list) {
    const order = URG;
    const rows = list.map(p => ({ p, a: tradeAction(p) })).sort((x, y) => order[x.a[1]] - order[y.a[1]]);
    return `<section class="blotter" aria-label="What each trade needs now"><div class="bl-h"><span>Trade</span><span class="r">Price</span><span>Rule now</span></div>
      ${rows.map(({ p, a }) => `<a class="bl-row" href="#t-${esc(p.symbol)}"><span class="bl-sym">${esc(p.symbol)}<small>${p.live ? 'live' : 'close'} ${p.at ? new Date(p.at).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kolkata' }) : ''}</small></span>
        <span class="r n">${inr(p.last)}<small class="${cls(p.pnlPct)}">${pct(p.pnlPct)}</small></span>
        <span class="bl-act"><b class="act ${/^Hold/.test(a[0]) ? '' : a[1]}">${esc(a[0])}</b><small>${a[2]}</small>${provTag(p, a)}${(t => t ? `<small class="gap">${t}</small>` : '')(gapText(lineGaps(p)))}${p.nextResult?.warn ? `<small class="down">Results ${dt(p.nextResult.date)}: decide before</small>` : ''}${(() => { const e = num(p.entryPrice), s0 = num(p.initialStop), l = num(p.last), h = num(p.sessionsHeld); if (e === null || s0 === null || l === null || h === null || e <= s0 || h < 10) return ''; const r = (l - e) / (e - s0); return r < 0.5 ? `<small class="warn-t" title="Swap rule (2.9.112): at the trade limit, a board signal replaces the weakest trade held 10+ sessions under +0.5R">Swap candidate: ${h} sessions, ${r >= 0 ? '+' : ''}${r.toFixed(1)}R</small>` : ''; })()}${p.surveillance ? `<small class="down">${esc(p.surveillance.tags.join(', '))}</small>` : ''}</span></a>`).join('')}
      <p class="meta">${list.some(p => p.live) ? 'Live prices' : `Prices are the ${esc(lastSessionName())} close`}; your rule acts on the daily close. Tap a trade for its full card.</p></section>`;
  }
  // 2.9.70: money after costs, the tax estimate and the spreadsheet export. Quantities never leave this device.
  // Groww equity delivery, NSE (groww.in/pricing/stocks, checked 23 Nov 2026): brokerage 0.1% capped at Rs 20,
  // minimum Rs 5 an order; STT 0.1% each side; exchange 0.00307%; SEBI 0.0001%; IPFT 0.0001%; stamp 0.015% on
  // the buy; DP Rs 20 (16.5 + 3.5) a sell; GST 18% on brokerage, exchange, SEBI, IPFT and DP.
  // Short-term gains on listed shares: 20% (s.111A, sales from 23 Jul 2024) plus 4% cess.
  const COST = { brokPct: 0.001, brokMax: 20, brokMin: 5, stt: 0.001, exch: 0.0000307, sebi: 0.000001, ipft: 0.000001, stamp: 0.00015, dp: 20, gst: 0.18, stcg: 0.208 };
  function orderCost(value, side) {
    if (!(value > 0)) return 0;
    const brok = Math.max(COST.brokMin, Math.min(COST.brokMax, value * COST.brokPct));
    const fees = value * (COST.exch + COST.sebi + COST.ipft), dp = side === 'sell' ? COST.dp : 0;
    return brok + fees + dp + (brok + fees + dp) * COST.gst + value * COST.stt + (side === 'buy' ? value * COST.stamp : 0);
  }
  const fyStart = d => { const x = new Date(d); const y = x.getMonth() >= 3 ? x.getFullYear() : x.getFullYear() - 1; return `${y}-04-01`; };
  function tradeRows() {
    const q = sym => { try { return num(localStorage.getItem('qty:' + sym)); } catch (e) { return null; } };
    const rows = [];
    for (const c of S.data.closedPositions || []) {
      const n = q(c.symbol), gross = n ? (num(c.exitPrice) - num(c.entryPrice)) * n : null;
      const cost = n ? orderCost(num(c.entryPrice) * n, 'buy') + orderCost(num(c.exitPrice) * n, 'sell') : null;
      rows.push({ symbol: c.symbol, status: 'Closed', entryDate: c.entryDate, entryPrice: c.entryPrice, stop: c.stop, exitDate: c.exitDate, exitPrice: c.exitPrice,
        r: c.r, pnlPct: c.pnlPct, qty: n, gross, cost, net: gross !== null ? gross - cost : null, note: c.exitNote || '' });
    }
    for (const p of S.data.positions || []) {
      const n = q(p.symbol);
      let soldQty = 0;
      for (const x of p.partialExits || []) {
        const sq = n && num(x.fraction) ? Math.round(n * num(x.fraction)) : null;
        if (sq) soldQty += sq;
        const gross = sq ? (num(x.price) - (num(p.avgPrice) ?? num(p.entryPrice))) * sq : null;
        const cost = sq ? orderCost((num(p.avgPrice) ?? num(p.entryPrice)) * sq, 'buy') + orderCost(num(x.price) * sq, 'sell') : null;
        rows.push({ symbol: p.symbol, status: `Part sold (${Math.round(num(x.fraction) * 100)}%)`, entryDate: p.entryDate, entryPrice: p.entryPrice, stop: p.initialStop,
          exitDate: x.date, exitPrice: x.price, r: num(p.riskPerShare) ? (num(x.price) - num(p.entryPrice)) / num(p.riskPerShare) : null,
          pnlPct: (num(x.price) / (num(p.avgPrice) ?? num(p.entryPrice)) - 1) * 100, qty: sq, gross, cost, net: gross !== null ? gross - cost : null, note: x.note || '' });
      }
      const left = n ? n - soldQty : null, gross = left && num(p.last) !== null ? (num(p.last) - (num(p.avgPrice) ?? num(p.entryPrice))) * left : null;
      rows.push({ symbol: p.symbol, status: 'Open', entryDate: p.entryDate, entryPrice: p.entryPrice, stop: p.initialStop, exitDate: '', exitPrice: p.last,
        r: p.rNow, pnlPct: p.pnlPct, qty: left, gross, cost: left ? orderCost((num(p.avgPrice) ?? num(p.entryPrice)) * left, 'buy') : null, net: null, note: 'Open: price is the latest' });
    }
    return rows;
  }
  function moneyBlock() {
    const rows = tradeRows(), fy = fyStart(Date.now());
    const real = rows.filter(r => r.status !== 'Open' && r.net !== null && String(r.exitDate) >= fy);
    const missing = rows.filter(r => r.status !== 'Open' && r.qty === null).map(r => r.symbol);
    const rs = v => v === null ? '—' : `${v >= 0 ? '+' : '−'}₹${Math.abs(Math.round(v)).toLocaleString('en-IN')}`;
    const gross = real.reduce((a, r) => a + r.gross, 0), cost = real.reduce((a, r) => a + r.cost, 0), net = gross - cost;
    const tax = Math.max(0, net) * COST.stcg;
    return `<section class="card gm money"><h3>Money after costs <span class="meta">this financial year, from ${dt(fy)}</span></h3>
      ${real.length ? `<div class="jtiles"><div><span>Gross P&amp;L</span><b class="n ${cls(gross)}">${rs(gross)}</b></div><div><span>Charges and STT</span><b class="n">−₹${Math.round(cost).toLocaleString('en-IN')}</b></div>
        <div><span>Net P&amp;L</span><b class="n ${cls(net)}">${rs(net)}</b></div><div><span>Tax estimate (STCG 20.8%)</span><b class="n">${net > 0 ? '₹' + Math.round(tax).toLocaleString('en-IN') : '₹0'}</b></div></div>`
        : '<p class="meta">Enter quantities for your closed trades (in each card, or with "Move quantities") to see rupee figures.</p>'}
      ${missing.length ? `<p class="meta">No quantity on this device for: ${esc([...new Set(missing)].join(', '))}. Rupee figures leave them out.</p>` : ''}
      <p class="meta">Charges use Groww's delivery rates with one order a side; partial sales use the share of your bought quantity. The tax figure is an estimate before other income and set-offs; confirm with your CA.</p>
      <button type="button" class="scr-chip" data-act="export-trades">Download all trades (spreadsheet)</button></section>`;
  }
  function exportTrades() {
    const cols = [['symbol', 'Symbol'], ['status', 'Status'], ['entryDate', 'Bought'], ['entryPrice', 'Buy price'], ['stop', 'Initial stop'], ['exitDate', 'Sold'], ['exitPrice', 'Sell / last price'],
      ['qty', 'Quantity'], ['r', 'R'], ['pnlPct', 'P&L %'], ['gross', 'Gross P&L'], ['cost', 'Charges'], ['net', 'Net P&L'], ['note', 'Note']];
    const cell = v => { if (v === null || v === undefined) return ''; const s = typeof v === 'number' ? String(Math.round(v * 100) / 100) : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
    const csv = [cols.map(c => c[1]).join(','), ...tradeRows().map(r => cols.map(c => cell(r[c[0]])).join(','))].join('\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8' }));
    a.download = `pead-trades-${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
  }
  // 2.9.78: Darvas radar (the owner's 4% screen and 10 EMA rules), computed once a day from closing prices.
  const DV_LABEL = { REVERSAL: '10 EMA reversal', BREAKOUT: 'Breakout (extended)', WATCH: 'Near 10 EMA', CAUTION: 'Extended', FAILED: 'Failed' };
  const DV_ACTION = { REVERSAL: 'Reversal at the 10 EMA (v2 buys at that day\'s close, from the 3:15 pm alert).', BREAKOUT: 'Reversal and PDH done; wait for a pullback to the 10 EMA.',
    WATCH: 'Wait for a reversal candle at the 10 EMA.', CAUTION: 'Too far above the 10 EMA: no fresh entry.', FAILED: 'Lost the 20 EMA or not Stage 2: skip.' };
  // 2.9.79: the 4% screen's list for each of the last 3 sessions, with what each stock is doing now.
  function darvasSessions(dv, rows) {
    const sess = (dv.sessions || []).slice(-3).reverse();
    if (!sess.length) return '';
    return `<h2 class="day">Screener results, last 3 sessions</h2>
      <div class="dv-sess">${sess.map(d => {
        const list = rows.map(r => ({ r, h: (r.hitDays || []).find(x => x.date === d) })).filter(x => x.h)
          .sort((a, b) => num(b.h.changePct) - num(a.h.changePct));
        return `<details class="dv-day" ${d === sess[0] ? 'open' : ''}><summary><b>${dt(d)}</b> <span class="meta">${list.length} stock${list.length === 1 ? '' : 's'}</span></summary>
          ${list.length ? `<div class="tscroll"><table class="sectbl"><thead><tr><th>Stock</th><th class="r">That day</th><th class="r">Volume</th><th>Now</th></tr></thead><tbody>
          ${list.map(({ r, h }) => `<tr><td><b>${esc(r.symbol)}</b>${heldPos(r) ? ' <span class="tag go">held</span>' : ''}<div class="meta">${esc(r.sector || '')}</div></td>
            <td class="r n">${inr(h.close)}<div class="meta up">${pct(h.changePct)}</div></td>
            <td class="r n">${num(h.volX) !== null ? num(h.volX).toFixed(1) + 'x' : '—'}<div class="meta">vs day before</div></td>
            <td><span class="dv-sig ${r.signal}">${DV_LABEL[r.signal]}</span><div class="meta n">${inr(r.close)}, 10 EMA ${pct(r.distPct)}</div></td></tr>`).join('')}
          </tbody></table></div>` : '<p class="meta">No stock passed the screen at this close.</p>'}</details>`;
      }).join('')}</div>`;
  }
  // 2.9.88: the strategy's own record, from your exact rules replayed on daily bars.
  function darvasRecord(bt, old) {
    if (!bt) return '';
    if (!bt.trades) return `<p class="note">Track record: no completed trade yet on these rules.</p>`;
    const n1 = v => num(v) === null ? '—' : num(v).toFixed(2);
    const verdict = num(bt.avgR) > 0.15 ? ['Making money', 'good'] : num(bt.avgR) >= 0 ? ['About break-even', 'warn'] : ['Losing money', 'bad'];
    const tile = (l, v, k = '') => `<div class="lv ${k}"><span>${l}</span><b>${v}</b></div>`;
    return `<section class="card dv-rec"><h3>Track record <span class="tag ${verdict[1]}">${verdict[0]}</span> <span class="meta">${dt(bt.from)} – ${dt(bt.to)}</span></h3>
      <div class="levels">${tile('Trades', bt.trades)}${tile('Won', num(bt.winRate).toFixed(0) + '%')}${tile('Average per trade', n1(bt.avgR) + 'R', num(bt.avgR) < 0 ? 's' : 'e')}${tile('Profit factor', n1(bt.profitFactor))}
        ${tile('Average win', n1(bt.avgWinR) + 'R')}${tile('Average loss', n1(bt.avgLossR) + 'R')}${tile('Held', num(bt.avgSessions) === null ? '—' : num(bt.avgSessions).toFixed(1) + ' sessions')}${tile('Worst losing run', bt.worstStreak)}</div>
      <p class="meta">Rules v2 replayed on daily bars: bought at the setup day's close, half sold at +2R, the rest out on the first close below the stop or, after +0.5R, the 10 EMA. R = profit ÷ the risk to the stop, after about 0.25% costs. Surveillance and results dates are not replayed, and the stocks are today's ₹1,000 Cr+ list. Recomputed at every close.${old && old.trades ? ` Your previous rule (next day above the candle's high, 10 EMA trail from day 1, before costs): ${old.trades} trades, ${num(old.winRate).toFixed(0)}% won, ${n1(old.avgR)}R a trade.` : ''}</p>
      <details class="td"><summary>By month and the last ${bt.recent.length} trades</summary>
        <div class="tscroll"><table class="scr"><thead><tr><th>Month</th><th>Trades</th><th>Won</th><th>Average</th></tr></thead><tbody>${(bt.byMonth || []).map(m => `<tr><td>${esc(m.month)}</td><td class="n">${m.trades}</td><td class="n">${num(m.winRate).toFixed(0)}%</td><td class="n ${cls(m.avgR)}">${n1(m.avgR)}R</td></tr>`).join('')}</tbody></table></div>
        <div class="tscroll"><table class="scr"><thead><tr><th>Stock</th><th>Bought</th><th>Entry</th><th>Stop</th><th>Sold</th><th>Exit</th><th>R</th></tr></thead><tbody>${(bt.recent || []).map(t => `<tr><td><b>${esc(t.symbol)}</b></td><td class="n">${dt(t.entryDate)}</td><td class="n">${inr(t.entry)}</td><td class="n">${inr(t.stop)}</td><td class="n">${dt(t.exitDate)}</td><td class="n">${inr(t.exit)}</td><td class="n ${cls(t.r)}">${n1(t.r)}</td></tr>`).join('')}</tbody></table></div>
        ${(bt.open || []).length ? `<p class="meta">Still open: ${bt.open.map(t => `${esc(t.symbol)} from ${dt(t.entryDate)} (${n1(t.r)}R)`).join(', ')}.</p>` : ''}</details></section>`;
  }
  const dvBlock = r => (r.noEntry || []).length ? `<div class="dv-sub"><span class="tag bad">No entry</span> ${esc(r.noEntry.join('; '))}</div>` : '';
  const dvFlags = r => `${r.surveillance && r.surveillance.level !== 'BLOCK' ? `<div class="dv-sub"><span class="tag warn">Exchange caution</span> ${esc(r.surveillance.tags.join(', '))}</div>` : ''}${(nr => nr && !(r.noEntry || []).length && resDays(nr) !== null && resDays(nr) > 7 ? `<div class="dv-sub">Results ${dt(nr.date)} (${nr.sessions} session${nr.sessions === 1 ? '' : 's'})</div>` : '')(nextResOf(r.symbol))}`;   // 2.9.165: within 7 days the badge at the top   // 2.9.157: also the engine's stockInfo
  // 2.9.96 (owner, 2 Dec: "Darvas is confusing, just below this above this; do it properly"): one plain
  // instruction per stock. What happened today first, then the next session's buy zone worked out from the
  // rule itself (engine: darvas_next_zone), the live 3 pm check from live.json, and the detail folded away.
  const istDate = () => new Date(Date.now() + 330 * 60000).toISOString().slice(0, 10);   // 2.9.96
  // 2.9.182: a weekday that is not an exchange holiday (page.json holidays, from master/nse_holidays.json)
  function sessionDay(iso) { const d = iso || istDate(), w = new Date(d + 'T00:00:00Z').getUTCDay(); return w >= 1 && w <= 5 && !((S.data || {}).holidays || []).includes(d); }
  function viewDarvas() {
    const dv = S.data.darvas;
    if (!dv || !(dv.rows || []).length) return `<p class="empty">The Darvas radar fills after the day's closing prices (about 4 pm on trading days).</p>`;
    const q = (S.q || '').toUpperCase();
    const rows = dv.rows.filter(r => !q || r.symbol.includes(q) || String(r.name || '').toUpperCase().includes(q));
    const rs = l => l ? `<span class="tag ${{ STRONG: 'good', POSITIVE: 'good', WEAK: 'bad' }[l] || ''}">${l.charAt(0) + l.slice(1).toLowerCase()}</span>` : '';
    const mk = dv.market || {}, today = istDate(), asToday = dv.asOf === today;
    const formed = rows.filter(r => r.formedToday);
    const lvD = S.liveRaw || {}, liveList = (lvD.darvasList || {}).date === today ? (lvD.darvasList.rows || []) : [],
      liveSet = (lvD.darvasSetups || {}).date === today ? Object.entries(lvD.darvasSetups.setups || {}) : [];
    const watch = rows.filter(r => r.watch && !heldPos(r) && !(r.noEntry || []).length).map(r => {
      const z = r.next || {}, c = num(r.close);
      let st, k, ord;
      if (!r.next) { st = 'Not possible next session: zone not worked out yet (next update)'; k = ''; ord = 3; }
      else if (!z.ok) { st = 'Not possible next session: ' + (z.why || []).join('; '); k = 'bad'; ord = 3; }
      else if (c >= z.low && c <= z.high) { st = 'Closed inside the zone'; k = 'good'; ord = 0; }
      else if (c > z.high) { const d = (c / z.high - 1) * 100; st = `Needs a ${d.toFixed(1)}% dip into the zone`; k = d <= 2 ? 'watch' : ''; ord = d <= 2 ? 1 : 2; }
      else { const d = (z.low / c - 1) * 100; st = `${d.toFixed(1)}% below the zone: needs a bounce`; k = ''; ord = 2; }
      return { r, z, st, k, ord, gap: z.ok ? Math.abs(c / (c > z.high ? z.high : z.low) - 1) : 99 };
    }).sort((x, y) => x.ord - y.ord || rsLevel(y.r.symbol) - rsLevel(x.r.symbol) || x.gap - y.gap);
    const possible = watch.filter(w => w.z.ok), impossible = watch.filter(w => !w.z.ok);
    const mkLine = mk.ok === true ? '<span class="tag good">ON</span> NIFTY 500 is above its 50 EMA: Darvas buys are allowed.'
      : mk.ok === false ? '<span class="tag bad">OFF</span> NIFTY 500 is below its 50 EMA: no Darvas buys until it is back above.' : 'Market state unknown.';
    const dataLine = `Prices: ${asToday ? "today's" : dt(dv.asOf)} close${dv.provisional ? ' (3:30 pm prices from Upstox; the exchange file at about 6:30 pm confirms them)' : ''}.`;
    const liveBlock = (liveList.length || liveSet.length) ? `<section class="card dv-now"><h3>Live 3 pm check today</h3>
      ${liveSet.length ? `<p><b>Confirmed at 3:15-3:27 pm:</b> ${liveSet.map(([s_, v]) => `${esc(s_)} at ${inr(v.price)} (stop ${inr(v.stop)})`).join(', ')}.</p>` : '<p class="meta">No setup confirmed in the 3:15-3:27 pm check.</p>'}
      ${liveList.length ? `<details class="td"><summary>The 3 pm list (${liveList.length})</summary><div class="tscroll"><table class="scr"><thead><tr><th>Stock</th><th>At 3 pm</th><th>Buy zone</th><th>Stop</th></tr></thead><tbody>${liveList.map(z => `<tr><td><b>${esc(z.symbol)}</b></td><td class="n">${inr(z.now)}</td><td class="n">${inr(z.low)} – ${inr(z.high)}</td><td class="n">${inr(z.stop)}</td></tr>`).join('')}</tbody></table></div></details>` : ''}</section>` : '';
    const closeWord = asToday ? "today's close" : 'the ' + dt(dv.asOf) + ' close';
    const formedBlock = formed.length ? `<h2 class="day">Formed at ${closeWord} (${formed.length})</h2>
      <p class="meta">The buy was at that day's 3:15-3:25 pm price. Bought one? Tell Claude the price and it is tracked. Missed it? It is not a buy the next day; it has to form again.</p>
      <div class="dv-list">${formed.map(r => { const c = num(r.close), stp = num(r.v2?.stop); return `<div class="dv-row dv-ok">
        <div class="dv-top"><b class="dv-name">${esc(r.symbol)}</b>${rsBadge(r.symbol)}${ageTag(r)}${rowBadges(r.symbol)}${heldPos(r) ? ' <span class="tag go">held</span>' : ''}<span class="meta">${esc(r.sector || '')}</span></div>
        <div class="dv-line">Buy price (close) <b class="n">${inr(c)}</b> · stop <b class="n">${inr(stp)}</b> <span class="meta">(risk ${num(r.v2?.riskPct) !== null ? num(r.v2.riskPct).toFixed(1) + '%' : '—'})</span></div>
        <div class="dv-line">Sell half at <b class="n">${c !== null && stp !== null ? inr(c + 2 * (c - stp)) : '—'}</b> (+2R); the rest trails the 10 EMA after +0.5R.</div></div>`; }).join('')}</div>`
      : `<p class="note">No setup formed at ${closeWord}.</p>`;
    const cards = watch.map(w => ({ w, x: dvLive(w.r, dv) })).sort((a, b) => a.x.o - b.x.o || rsLevel(b.w.r.symbol) - rsLevel(a.w.r.symbol) || (num(rsOf(b.w.r.symbol)) || 0) - (num(rsOf(a.w.r.symbol)) || 0));
    const anyLive = cards.some(c => c.x.live);
    // 2.9.165 (owner, 21 Dec: "All four"): quick filter by breakout age (sessions since the 4% day)
    const ageIs = (c, k) => k === 'all' || (k === '5' ? c.x.ago !== null && c.x.ago >= 5 : c.x.ago === Number(k));
    const ageOpts = [['all', 'All'], ['0', 'T'], ['1', 'T-1'], ['2', 'T-2'], ['3', 'T-3'], ['4', 'T-4'], ['5', 'T-5+']].map(([k, l]) => [k, l, cards.filter(c => ageIs(c, k)).length]);
    const [ageK0] = segs('dvage', ageOpts, 'all'), ageK = ageOpts.some(o => o[0] === ageK0 && (o[2] || o[0] === 'all')) ? ageK0 : 'all';
    const ageSeg = cards.length ? `<div class="dv-agef"><span class="meta">4% day:</span>${segs('dvage', ageOpts.filter(o => o[0] === 'all' || o[2]), ageK)[1]}<p class="meta">T = the latest session with a price (today in market hours, otherwise the last close); T-2 = the 4% day was 2 sessions before it.</p></div>` : '';
    const cardsA = cards.filter(c => ageIs(c, ageK));
    const G = [[anyLive ? 'In the buy zone now' : 'In the zone for the next session', c => c.x.key === 'zone'], ['Just above the zone', c => c.x.key === 'ext' && c.x.o === 2],
      ['Too high: wait for a dip', c => c.x.key === 'ext' && c.x.o === 3], ['Under the zone', c => c.x.key === 'under'],
      ['Weakening: below the 20 EMA', c => c.x.key === 'fail'], ['Not possible this session', c => c.x.key === 'off']];
    const zoneTable = cardsA.length ? G.map(([t, f], gi) => { const l = cardsA.filter(f); return l.length ? `<h3 class="dvx-h">${t} <span class="meta">${l.length}</span></h3>${gi === 0 && anyLive && istHM() < 915 ? pauseNote('early') : ''}<div class="dv-list">${l.map(c => dvCard(c.w.r, dv)).join('')}</div>` : ''; }).join('')
      : '<p class="meta">No stock on the Darvas watch list now. Nothing to do on this strategy.</p>';
    return `<section class="card dv-now"><h3>Darvas now</h3>
        <p>${mkLine}</p><p class="meta">${dataLine}</p>
        <p><b>${formed.length}</b> setup${formed.length === 1 ? '' : 's'} formed at ${closeWord} · <b>${possible.length}</b> stock${possible.length === 1 ? '' : 's'} can give a buy next session${possible.filter(w => w.ord === 0).length ? ` (${possible.filter(w => w.ord === 0).length} are in their zone now)` : ''}.</p></section>
      ${liveBlock}${formedBlock}
      <h2 class="day">Darvas watch list: where each stock is (${watch.length})</h2>
      ${hint(`Each stock had a 4% breakout and is pulling back. The buy is a <b>10 EMA reversal</b>: the price dips to the 10 EMA and closes back up in its buy zone at 3:15-3:25 pm. "Now" is the live price during market hours. Your phone gets the 3 pm list and the 3:15 confirmation with the exact stop. ${RS_NOTE}`, 'How the Darvas pullback works')}
      ${ageSeg}${zoneTable}
      ${darvasRecord(dv.backtest, dv.oldRule)}${earlyPaper(['DV_4PCT'])}
      ${darvasSessions(dv, rows)}
      <details class="td"><summary>All ${rows.length} stocks on the Darvas radar</summary>
      <div class="dv-list">${rows.map(r => `<div class="dv-row">
        <div class="dv-top"><b class="dv-name">${esc(r.symbol)}</b>${rsBadge(r.symbol)}${ageTag(r)}${rowBadges(r.symbol)}${heldPos(r) ? ' <span class="tag go">held</span>' : ''}<span class="dv-sig ${r.signal}">${DV_LABEL[r.signal]}</span>
          <span class="dv-px n">${inr(r.close)} <small class="${cls(r.ret1mPct)}">1M ${pct(r.ret1mPct)}</small></span></div>
        <div class="dv-sub">${esc(DV_ACTION[r.signal])}</div>
        <div class="dv-sub n">10 EMA ${inr(r.ema10)} (${pct(r.distPct)}) · 20 EMA ${inr(r.ema20)}${r.formedToday ? ` · <b class="up">setup formed</b>, stop ${inr(r.v2?.stop)}` : r.watch ? ' · <b>on the watch list</b>' : ''}</div>
        <div class="dv-sub">${esc(r.sector || '—')} ${rs(r.sectorRs)} · hit ${r.hits.map(dt).join(', ')}${r.newListing ? ' · recent listing' : ''}</div>${dvBlock(r)}${dvFlags(r)}</div>`).join('')}</div></details>
      <details class="td"><summary>The rules (v2, 30 Nov)</summary><p class="note">Your 4% screen (up 4%+ on higher volume, top quarter of the range after a red day, at a 20-day high, above the 50-day average, market cap over ₹1,000 Cr) runs on every stock at each close; a stock stays on the list ${8} sessions after a hit. Buy at the close (3:15-3:25 pm) of a day whose low touches the 10 EMA and that closes in the upper half, at most 2.5% above the 10 EMA (2% until 10 Dec), Stage 2, above the 20 EMA, within 15% of the 52-week high, with the NIFTY 500 above its 50 EMA. Stop: the lower of the day's low and 1% under the 20 EMA (risk at most 5%). Sell half at +2R; the rest keeps the stop until a close at +0.5R, then trails the 10 EMA on the close. ${dv.scanned} stocks scanned.</p></details>`;
  }
  // 2.9.98 (owner, 3 Dec: "Can we add this to our webpage?"): the intraday stocks-in-play breakout. The live job
  // picks 3 F&O stocks at 9:20 from the first 5-minute candle (its volume against a normal day) and replays their
  // candles with the backtest's rules every 5 minutes; nothing is ordered. The paper record is master/intraday_log.json.
  const ID_STATE = { WAITING: ['Order waiting', 'watch'], OPEN: ['In the trade', 'go'], STOPPED: ['Stopped out', 'bad'],
    CLOSED: ['Closed at 3:15', 'good'], NOT_TRIGGERED: ['Not filled', ''], SKIP: ['No trade', ''] };
  const ID_BT = { trades: 518, winPct: 55, avgR: 0.19, avgPct: 0.45, costPct: 0.15, pf: 1.6, monthsUp: '12 of 13', maxDdR: 11.8, redDaysPct: 44, stocks: 218, period: '2 Dec 2025 - 2 Dec 2026' };
  const rTxt = v => num(v) === null ? '—' : `${num(v) > 0 ? '+' : ''}${num(v).toFixed(2)}R`;
  // 2.9.99 (owner, 3 Dec: "does the sector play a role?"): half size when the sector moves against the trade at 9:20
  function idSector(p) {
    if (!p.side || !p.sector) return '';
    if (!p.sectorWay) return `<div class="dv-sub">Sector ${esc(p.sector)}: no other F&amp;O stock to compare; full size.</div>`;
    const mv = pct(p.sectorMovePct, 2);
    const txt = { SAME: `moving the same way (${mv} at 9:20): <b>full size</b>`, FLAT: `flat (${mv} at 9:20): <b>full size</b>`,
      AGAINST: `moving against the trade (${mv} at 9:20): <b>half size</b>` }[p.sectorWay];
    return `<div class="dv-line">${p.sectorWay === 'AGAINST' ? '<span class="tag warn">Half size</span> ' : ''}Sector ${esc(p.sector)} ${txt}.</div>`;
  }
  function idStatus(p) {
    const st = p.status || {}, res = `${pct(st.pnlPct, 2)}, ${rTxt(st.r)}`;
    switch (st.state) {
      case 'OPEN': return `Entered ${esc(st.entryAt)} at <b class="n">${inr(st.entry)}</b>. Now <b class="n">${inr(st.last)}</b> <span class="${cls(st.pnlPct)}">(${res})</span>. The stop stays at ${inr(p.stop)}; exit at 3:10-3:15.`;
      case 'STOPPED': return `Entered ${esc(st.entryAt)} at ${inr(st.entry)}, stopped ${esc(st.exitAt)} at ${inr(st.exit)} <span class="down">(${res})</span>.`;
      case 'CLOSED': return `Entered ${esc(st.entryAt)} at ${inr(st.entry)}, out at 3:15 at ${inr(st.exit)} <span class="${cls(st.pnlPct)}">(${res})</span>.`;
      case 'NOT_TRIGGERED': return 'The price never reached the level by 10:15, so the order was cancelled. No trade.';
      case 'SKIP': return 'The first candle closed where it opened (no colour): no trade.';
      default: return `Waiting for the price to go ${p.side === 'BUY' ? 'above' : 'below'} ${inr(p.level)}. The order is valid till 10:15.`;
    }
  }
  // ---------- 2.9.109 Today: the market gauge, today's buys and the playbook (owner, 5 Dec: "yes to all") ----------
  const GZ = { BULL: ['Bull', 'on'], MIXED: ['Mixed', 'mixed'], BEAR: ['Bear', 'off'] };
  // 2.9.114 (owner, 7 Dec: "4 tabs"): Today, My trades, Stocks, Records. Every older view is a sub-tab; nothing removed.
  // 2.9.173 (owner, 26 Dec: "segregation of different kind of trades"): the four kinds of trade first, then the tools
  const SUBS = { stocks: [['radar', 'PEAD'], ['darvas', 'Darvas'], ['newlist', 'New listings'], ['setup2', 'Setup 2'], ['screen', 'Screener'], ['setups', 'All results'], ['news', 'News'], ['drivers', 'Global']],
    records: [['record', 'Market & rules'], ['score', 'Scorecard'], ['intraday', 'Intraday'], ['watch', 'Upcoming'], ['sectors', 'Sectors'], ['health', 'Data health']] };
  const TOP_OF = { today: 'today', trades: 'trades' };
  Object.entries(SUBS).forEach(([top, l]) => l.forEach(([k]) => { TOP_OF[k] = top; }));
  const istHM = () => { const n = new Date(Date.now() + 330 * 60000); return n.getUTCHours() * 60 + n.getUTCMinutes(); };
  const riskSet = () => ({ cap: num(store.get('cap', 1000000)), rk: num(store.get('risk', 1)), pcap: num(store.get('pcap', 15)) ?? 15 });
  function boardQty(price, stop, factor) {
    const { cap, rk, pcap } = riskSet(), e = num(price), s = num(stop), f = num(factor);
    if (!cap || !rk || e === null || s === null || !(e > s) || !f) return null;
    const byRisk = Math.floor(cap * rk * f / 100 / (e - s)), byCap = Math.floor(cap * pcap / 100 / e), qty = Math.min(byRisk, byCap);
    return qty >= 1 ? { qty, capped: byCap < byRisk, riskRs: qty * (e - s), usedRs: qty * e } : null;
  }
  const qtyTxt = (q, f) => q ? `<b>${q.qty.toLocaleString('en-IN')} shares</b> ≈ ${inr(q.usedRs, 0)}, risking ${inr(q.riskRs, 0)}${q.capped ? ` (held to ${riskSet().pcap}% of capital)` : ` (${(riskSet().rk * f).toFixed(2).replace(/\.?0+$/, '')}% of capital)`}` : '<span class="meta">Set capital and risk with the ⚙ button at the top for a share count.</span>';
  function gaugeCard(g) {
    if (!g) return `<section class="card gz"><h3>Market gauge</h3><p>The gauge appears after the next engine run.</p></section>`;
    const ix = g.index || {}, a50 = num(g.above50Pct), need = num(g.bullAbove50) ?? 55, { cap, rk } = riskSet();
    const f = num(g.riskFactor) ?? 0, lab = GZ[g.regime] || ['?', ''];
    const yes = ok => ok ? '<span class="tag good">yes</span>' : '<span class="tag bad">no</span>';
    const meter = a50 === null ? '' : `<div class="gz-meter" role="img" aria-label="${a50.toFixed(0)}% of liquid stocks above their 50-day average; bull at ${need}%"><i class="${GZ[g.regime][1]}" style="width:${Math.max(0, Math.min(100, a50))}%"></i><b style="left:${need}%"></b></div>`;
    const means = g.regime === 'BEAR'
      ? '<p class="gz-means"><b>No new trades.</b> Most breakouts fail in a bear market. Manage the open trades with their stops; the board stays quiet.</p>'
      : `<p class="gz-means"><b>Risk ${(rk * f).toFixed(2).replace(/\.?0+$/, '')}% of capital a trade</b>${cap ? ` (${inr(cap * rk * f / 100, 0)})` : ''} on the three early entries, up to <b>${g.maxTrades} open trades</b>. The waiting PEAD entries (Stocks → PEAD) ${g.regime === 'BULL' ? 'at the same full size' : `at half the normal size (${(rk * 0.5).toFixed(2).replace(/\.?0+$/, '')}%)`}.</p>`;
    return `<section class="card gz s-${g.regime === 'BULL' ? 'go' : g.regime === 'BEAR' ? 'no' : 'watch'}">
      <div class="gz-head"><h3><span class="dot ${lab[1]}"></span>${lab[0]} market</h3><span class="meta">as of ${dt(g.asOf)} close</span></div>
      <div class="gz-scale">${['BEAR', 'MIXED', 'BULL'].map(k => `<span class="${k === g.regime ? 'on ' + GZ[k][1] : ''}">${GZ[k][0]}</span>`).join('')}</div>
      ${means}
      <div class="gz-facts">
        <div class="gz-fact"><span>Liquid stocks above their 50-day average</span><b class="n">${a50 === null ? '—' : a50.toFixed(0) + '%'}</b><span class="meta">bull needs ${need}%</span>${meter}</div>
        <div class="gz-fact"><span>NIFTY 500 above its 200-day average</span>${yes(ix.aboveSma200)}<span class="meta n">${num(ix.close) !== null ? num(ix.close).toLocaleString('en-IN', { maximumFractionDigits: 0 }) : '—'} vs ${num(ix.sma200) !== null ? num(ix.sma200).toLocaleString('en-IN', { maximumFractionDigits: 0 }) : '—'}</span></div>
        <div class="gz-fact"><span>NIFTY 500 above its 50-day EMA</span>${yes(ix.aboveEma50)}<span class="meta n">${num(ix.close) !== null ? num(ix.close).toLocaleString('en-IN', { maximumFractionDigits: 0 }) : '—'} vs ${num(ix.ema50) !== null ? num(ix.ema50).toLocaleString('en-IN', { maximumFractionDigits: 0 }) : '—'}</span></div>
        <div class="gz-fact"><span>Up 4% vs down 4% on volume, last 10 sessions</span><b class="n">${g.up4_10d ?? '—'} / ${g.dn4_10d ?? '—'}</b><span class="meta">${num(g.ratio10) !== null ? num(g.ratio10).toFixed(1) + ' to 1' : ''}</span></div>
        <div class="gz-fact"><span>New 52-week highs / lows, last 10 sessions</span><b class="n">${g.highs10d ?? '—'} / ${g.lows10d ?? '—'}</b><span class="meta">${g.liquid ?? '—'} liquid stocks</span></div>
      </div>
      ${(g.toBull || []).length ? `<p class="meta">Turns bull with ${(g.toBull || []).map(esc).join(' and ')}.</p>` : ''}
      <p class="meta">Bull: NIFTY 500 above its 200-day and 50-day averages and ${need}%+ of liquid stocks above their 50-day. Bear: NIFTY 500 below both. Mixed: anything between. Re-read every evening; a change comes to your phone.</p></section>`;
  }
  function boardCard(g) {
    const lv = S.liveRaw || {}, today = istDate(), hm = istHM(), bb = S.data.buyBoard || null;
    const b = lv.board && lv.board.date === today ? lv.board : null, rows = (b && b.rows) || [];
    const f = num(g && g.riskFactor) ?? 1, bear = g && g.regime === 'BEAR';
    const forToday = bb && String(bb.asOf) < today, kindTag = { peg: 'good', d2: 'go', dv4: '' };
    let live;
    if (rows.length) {
      live = `<div class="dv-list">${rows.map(r => { const q = boardQty(r.price, r.stop, f), R = num(r.price) - num(r.stop);
        return `<div class="dv-row${(r.problems || []).length ? '' : ' dv-ok'}" id="b-${esc(r.symbol)}">
        <div class="dv-top"><b class="dv-name">${esc(r.symbol)}</b><span class="tag ${kindTag[r.kind] || ''}">${esc(r.label)}</span>${resBadge(r.symbol)}${r.evidence !== null && r.evidence !== undefined ? ` <span class="tag ${r.evidence >= 2 ? 'good' : r.evidence < 0 ? 'bad' : ''}">Evidence ${evNum(r.evidence)}</span>` : ''}<span class="dv-px n">${inr(r.price)}</span></div>
        <div class="dv-line">Buy 3:15-3:25 pm near <b class="n">${inr(r.price)}</b> · stop <b class="n">${inr(r.stop)}</b> <span class="meta">(risk ${num(r.riskPct).toFixed(1)}%)</span></div>
        <div class="dv-line">${bear ? '<span class="tag bad">Bear market: no new trades</span>' : qtyTxt(q, f)}</div>
        <div class="dv-sub">${esc(r.why)}.</div>
        <div class="dv-sub">${r.kind === 'dv4' ? `Exit: half at +2R ${inr(r.halfTarget)}; the rest trails the 10 EMA after a close at +0.5R.` : `Exit: stop until a close at +1R ${inr(r.oneR)}, then cost; half below the 10 EMA, the rest below the 20 EMA; from +3R ${inr(num(r.price) + 3 * R)} the 20 / 50 EMA.`}</div>
        ${(r.problems || []).length ? `<div class="dv-sub">${r.problems.map(x => `<span class="tag warn">${esc(x)}</span>`).join(' ')}</div>` : ''}</div>`; }).join('')}</div>
        <p class="meta">Checked ${b.checked} stocks at ${esc(b.at)} IST with today's candle so far; it re-checks every 5 minutes until 3:27. Buy only if the row is still here at 3:15-3:25 (limit order), then place the stop.</p>`;
    } else if (b && hm >= 870) {
      live = `<p>Checked ${b.checked} stock${b.checked === 1 ? '' : 's'} at ${esc(b.at)} IST: ${b.checked ? 'none qualifies right now.' : 'no candidates today.'} ${hm > 927 ? 'No board buy today.' : 'It re-checks every 5 minutes until 3:27.'}</p>`;
    } else {
      live = `<p>The board checks today's candles from <b>2:30 pm</b> and sends a phone alert from <b>3:08 pm</b> for each stock that qualifies, with the stop and size. The buy is <b>3:15-3:25 pm</b>, at the close.</p>`;
    }
    const d2 = (bb && bb.d2) || [], dv4 = (bb && bb.dv4) || [];
    const resultToday = (S.data.items || []).filter(it => String(it.reactionSession || '').slice(0, 10) === today && (bb && bb.vol50 || {})[it.symbol]).length;
    const when = forToday ? 'today' : 'the next session';
    const cands = bb ? `<h4 class="radar-sub">Candidates for ${when}</h4>
      <div class="dv-list">
        <div class="dv-row"><div class="dv-top"><b>PEAD day 2</b><span class="tag go">${d2.length}</span></div>
          ${d2.length ? d2.map(c => { const q = boardQty(c.reactionClose, c.stopAtClose, f); return `<div class="dv-line"><b>${esc(c.symbol)}</b>: buy ${when} 3:15-3:25 pm if it holds at or above <b class="n">${inr(c.reactionClose)}</b>; stop about <b class="n">${inr(c.stopAtClose)}</b> <span class="meta">(${num(c.riskAtClosePct).toFixed(1)}%; result day ${pct(c.reactPct)}, ${num(c.belowHighPct).toFixed(1)}% under the 52-week high${c.evidence !== null && c.evidence !== undefined ? `; evidence ${evNum(c.evidence)}` : ''})</span>${q && !bear ? ` · about ${q.qty.toLocaleString('en-IN')} shares` : ''}</div>`; }).join('') : `<div class="dv-sub">None: no liquid stock had its result day ${forToday ? 'yesterday' : 'today'} up 2%+ within 10% of its 52-week high.</div>`}</div>
        <div class="dv-row"><div class="dv-top"><b>Power earnings gap</b><span class="tag good">${forToday ? resultToday : '—'}</span></div>
          <div class="dv-sub">${forToday ? (resultToday ? `${resultToday} stock${resultToday === 1 ? ' has' : 's have'} ${resultToday === 1 ? 'its' : 'their'} result day today; each qualifies if it opened 5%+ up, trades 3x its normal volume and holds the upper half of the day's range.` : 'No liquid stock has its result day today.') : 'Checked live on each stock\'s result day.'}</div></div>
        <div class="dv-row"><div class="dv-top"><b>Darvas 4% day</b><span class="tag">${dv4.length}</span></div>
          <div class="dv-sub">${dv4.length} Stage 2 stocks closed red or flat; any of them closing 4%+ up on higher volume above its 20-day high ${when} is a buy${(S.data.darvas || {}).market && (S.data.darvas || {}).market.ok === false ? ' (only once NIFTY 500 is back above its 50 EMA)' : ''}.</div>
          ${dv4.length ? `<details class="td"><summary>Show the ${dv4.length} stocks</summary><p class="note">${dv4.slice().sort((a, b) => rsLevel(b.symbol) - rsLevel(a.symbol) || String(a.symbol).localeCompare(b.symbol)).map(x => esc(x.symbol) + rsBadge(x.symbol)).join(', ')}</p></details>` : ''}</div>
      </div>
      ${!d2.length && !resultToday ? '<p class="meta">The day-2 and gap entries need fresh results; the next results season starts in mid-January. Until then the Darvas 4% day carries the board.</p>' : ''}
      <p class="meta">Day 2 and gap entries are listed only with evidence 0 or better; when there are more than you have room for, the higher evidence goes first, then the gap, day 2, the 4% day.</p>` : '';
    return `<section class="card dv-now" id="today-board"><h3>Today's buys</h3>${(S.data.positions || []).length >= (num(g && g.maxTrades) ?? 5) && !bear ? `<p class="note warn-t">${(S.data.positions || []).length} trades open, the limit${g ? ' in a ' + String(g.label).toLowerCase() + ' market' : ''}. A board buy means selling a trade first: the swap rule picks one held 10+ sessions and still under +0.5R (the alert names it).</p>` : ''}${bear ? '<p><span class="tag bad">Bear market</span> The gauge says no new trades, so the board sends no buy alerts. The rows still show what qualified.</p>' : ''}${live}${cands}</section>`;
  }
  // 2.9.112: every board entry that still qualified at 3:15 pm, logged on the day and followed with its exit rule.
  const Rv = v => num(v) === null ? '—' : `${num(v) > 0 ? '+' : ''}${num(v).toFixed(2)}R`;     // 2.9.112
  function boardRecord() {
    const L = S.data.boardLog, R = Rv;
    if (!L) return '';
    const a = L.all || {}, K = { peg: 'Power earnings gap', d2: 'PEAD day 2', dv4: 'Darvas 4% day' };
    const head = a.trades ? `${a.trades} trade${a.trades === 1 ? '' : 's'} (${a.closed} closed), ${a.won} up, total <b class="${cls(a.totalR)}">${R(a.totalR)}</b>, average ${R(a.avgR)}` : 'no board entry has qualified at 3:15 pm yet';
    const rows = (L.rows || []).map(r => `<div class="dv-line"><b>${esc(r.symbol)}</b> ${esc(K[r.kind] || r.kind)} ${dt(r.date)} at ${inr(r.entry)} (${esc(r.at || '')}), stop ${inr(r.stop)}: <b class="${cls(r.r)}">${R(r.r)}</b> ${r.closed ? `closed ${r.exitOn ? dt(r.exitOn) : ''}` : 'open'}${r.alerted === false ? ' <span class="meta">(no alert: bear market or held)</span>' : ''}</div>`).join('');
    return `<section class="card"><h3>The board's live record</h3><p class="note">Every board entry that still qualified at 3:15 pm or later, at that price, followed with its exit rule on daily closes (${L.costPct ?? 0.25}% costs). This is the real test: the 8-year numbers are a backtest.</p>
      <p class="meta">Since ${L.since ? dt(L.since) : 'today'}: ${head}.</p>${rows ? `<div class="dv-list">${rows}</div>` : ''}</section>`;
  }
  function playbookCard(g) {
    const reg = g ? g.regime : null, { rk } = riskSet(), v = x => (rk * x).toFixed(2).replace(/\.?0+$/, '') + '%';
    const col = k => k === reg ? ' class="gz-cur"' : '';
    const rowsT = [
      ['Risk a trade', v(1.5), v(0.75), 'none'],
      ['Open trades', 'up to 8', 'up to 5', 'hold only'],
      ['Gap / day 2 / Darvas 4%', 'yes', 'yes', 'no'],
      ['Waiting PEAD entries', 'evidence +2 only, ' + v(1.5), 'evidence +2 only, ' + v(0.5), 'no'],
      ['Day 2 / gap need evidence', '0 or better', '0 or better', '—'],
    ];
    return `<section class="card"><h3>The playbook</h3>
      <div class="tscroll"><table class="gz-tbl"><thead><tr><th></th><th${col('BULL')}>Bull</th><th${col('MIXED')}>Mixed</th><th${col('BEAR')}>Bear</th></tr></thead>
      <tbody>${rowsT.map(r => `<tr><td>${r[0]}</td><td${col('BULL')}>${r[1]}</td><td${col('MIXED')}>${r[2]}</td><td${col('BEAR')}>${r[3]}</td></tr>`).join('')}</tbody></table></div>
      <p class="meta">Percentages are your risk setting (${rk}%) times 1.5, 0.75 or 0.5.</p>
      <h4 class="radar-sub">At 3:10 pm</h4><ol class="steps">
        <li>Open Today (or the phone alert): every buy row is a stock that qualifies on today's candle so far.</li>
        <li>3:15-3:25 pm: buy with a limit order near the shown price, only if the row is still here. Not above it by more than 1-2%.</li>
        <li>Place the stop at once. Tap "I bought" on the Telegram alert so the trade is tracked.</li>
        <li>Best first when there are more rows than room: the higher evidence, then the power earnings gap, day 2, the Darvas 4% day.</li>
        <li>At the trade limit: sell the weakest trade held 10+ sessions that is still under +0.5R, then buy (the swap rule; the alert names the trade).</li></ol>
      <h4 class="radar-sub">Letting winners run</h4>
      <p class="note">PEAD trades (gap, day 2, waiting entries): the stop holds until a close at +1R, then moves to cost; half goes on a close below the 10 EMA and the rest below the 20 EMA. From a close at +3R the lines widen to the 20 and 50 EMA, so a big winner is not shaken out by a normal pullback. Darvas 4% trades: half at +2R, the rest trails the 10 EMA after a close at +0.5R.</p>
      <details class="td"><summary>The 8-year test behind it</summary>
        <p class="note">2019-2026 daily bars of every Rs 1,000 Cr+ stock, true BSE result dates, 0.25% costs a trade. Power earnings gap: +0.78R a trade, 60% won, positive in every year. Day-2 close near the 52-week high: +0.68R, every year positive. Darvas 4% day: +0.30R in bull markets, +0.48R in mixed ones. The waiting PEAD entries: +0.52R in bull markets but only +0.06R in mixed ones, hence half size there.</p>
        <p class="note">One account with this sizing and these limits (8 trades in a bull market, 5 otherwise), 2019-2026: the set as it was on 5 Dec made about 15.6% a year (worst fall 24%; 2024-26 about 7.5% a year); with the evidence rules (day 2 and gap at 0+, taken best first; waiting PEAD entries only at +2 and last) about 26.7% (worst fall 19%; 2024-26 about 22%); with the swap rule as well about 31% (worst fall 17%; 2024-26 about 28%). Every swap setting from 8 to 12 sessions and from 0 to +1R helped. The evidence rules were chosen on 2019-23 and checked on 2024-26; the account test uses all eight years. A backtest is not a promise: stocks that no longer trade are missing from the data, which flatters every result, and most of the profit comes from the best tenth of trades, so cutting winners early costs more than it looks. Expect less live; the record above shows how much.</p></details></section>`;
  }
  // 2.9.114: the gauge, the board's detail, its live record and the playbook live under Records → Market & rules
  function viewRecord() {
    const g = S.data.market || null;
    return gaugeCard(g) + boardCard(g) + boardRecord() + playbookCard(g);
  }
  // 2.9.114 (owner, 7 Dec: "so many confusions, so many things"): Today is the decision page. The market in one line,
  // what each trade needs, what to buy at 3:15-3:25 pm with the stop and shares, and what to watch next. Nothing new
  // is worked out here: every line comes from the same data as the other tabs and the phone alerts.
  function swapPick() {                     // pead_plus.swap_candidate: held 10+ sessions, under +0.5R, lowest R first
    let best = null;
    for (const p of S.data.positions || []) {
      const e = num(p.entryPrice), s0 = num(p.initialStop), h = num(p.sessionsHeld), l = num(p.last) ?? num(p.lastClose);
      if (e === null || s0 === null || h === null || l === null || !(e > s0) || h < 10) continue;
      const r = (l - e) / (e - s0);
      if (r < 0.5 && (!best || r < best.r)) best = { symbol: p.symbol, held: h, r };
    }
    return best;
  }
  // 2.9.120 (owner, 8 Dec: "he goes through all the news"): exchange news that is a business catalyst, and the owner's
  // own watchlist zones (Telegram /watch). Both are information for judgement, not rule signals.
  const CAT_LABEL = { GUIDANCE: 'Guidance / investor meet', ORDER: 'Order', EXPANSION: 'Expansion', DEAL: 'Deal', RATING: 'Rating up', CAPITAL: 'Capital' };
  // 2.9.121 (owner, 8 Dec: "give such stocks only"): the news that the market is acting on: up 3%+ today on 1.5x+
  // its 20-day average volume (today's volume so far, so it is strict during the day). Only the last two days' news.
  const REACT_PCT = 3, REACT_VOL = 1.5;
  const volX = sym => { const q = ((S.liveRaw || {}).prices || {})[sym], it = (S.data.items || []).find(x => x.symbol === sym);
    const to = it && num(it.avgTurnover20dCr), px = q && num(q[0]), v = q && num(q[2]);
    return to && px && v ? v / (to * 1e7 / px) : null; };
  const reacting = c => { const ch = dayChg(c.symbol), vx = volX(c.symbol); return ch !== null && ch >= REACT_PCT && (vx === null || vx >= REACT_VOL); };
  const recentNews = () => { const days = [...new Set((S.data.catalysts || []).map(c => String(c.at || '').slice(0, 10)))].sort().reverse().slice(0, 2);
    return (S.data.catalysts || []).filter(c => days.includes(String(c.at || '').slice(0, 10))); };
  const reactingNews = () => { const seen = new Set(); return recentNews().filter(c => reacting(c) && !seen.has(c.symbol) && seen.add(c.symbol)); };
  const dayChg = sym => { const q = ((S.liveRaw || {}).prices || {})[sym]; return q && num(q[0]) && num(q[1]) ? (q[0] / q[1] - 1) * 100 : null; };
  const catRow = c => { const ch = dayChg(c.symbol), vx = volX(c.symbol), t = c.at ? new Date(/[+Z]/.test(String(c.at).slice(10)) ? c.at : c.at + '+05:30') : null;
    return `<div class="wrow"><div class="wtop"><b>${esc(c.symbol)}</b><span class="tag">${esc(CAT_LABEL[c.kind] || c.kind)}</span>${ch !== null ? `<span class="n ${cls(ch)}" style="margin-left:auto">${pct(ch)} today${vx !== null ? ` · ${vx.toFixed(1)}x vol` : ''}</span>` : ''}</div>
      <div class="wlev"><span>${esc(c.text)}</span></div>
      <div class="meta">${t ? t.toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata' }) : ''}${c.url ? ` · <a href="${esc(c.url)}" target="_blank" rel="noopener">Read the filing</a>` : ''}</div></div>`; };
  function viewNews() {
    const rows = S.data.catalysts || [];
    const note = '<p class="paper-note"><b>News is information, not a buy signal.</b> Business announcements from the exchange (orders, guidance and investor meets, expansion, deals, rating upgrades, buybacks and fund raises) for the stocks on this page, last 7 days. Over 8 years, buying every big non-result up-day blindly lost money in 2024-26, so use this with your own judgement, then add a zone with /watch in Telegram.</p>';
    if (!rows.length) return note + '<div class="empty">No business news read yet. The engine reads the exchange every run; this fills during market days.</div>';
    const hot = reactingNews();
    const top = `<h3 class="radar-sub">Reacting: news the market is acting on <span class="meta">(${hot.length})</span></h3>${hot.length ? `<div class="dv-list wlist">${hot.map(catRow).join('')}</div>` : `<p class="meta">No stock with news in the last two days is up ${REACT_PCT}%+ on ${REACT_VOL}x volume right now.</p>`}`;
    const byDay = {};
    rows.forEach(c => { const k = String(c.at || '').slice(0, 10); (byDay[k] = byDay[k] || []).push(c); });
    return note + top + `<details class="td"><summary>All business news, last 7 days (${rows.length})</summary>` + Object.keys(byDay).sort().reverse().map(k => `<h3 class="radar-sub">${dt(k)} <span class="meta">(${byDay[k].length})</span></h3><div class="dv-list wlist">${byDay[k].map(catRow).join('')}</div>`).join('') + '</details>';
  }
  // 2.9.123 (owner, 8 Dec: "if DXY goes down good for metals; Shanti Gold moves with gold"): global drivers and the
  // stocks MEASURED to move with them (2019-23, checked on 2024-26; market move removed). Information, not a signal.
  const DRV_BIG = 1.0;            // a driver move of 1%+ since the Indian close is worth a look (US 10Y: 0.1 point = 1% of the yield ~ use the % too)
  function driverRows() {
    const dv = S.data.drivers || {}, links = dv.links || {};
    return (dv.moves || []).map(m => ({ ...m, linked: (links[m.ticker] || []).filter(z => Math.abs(z.c_test ?? 0) >= 0.1 || z.c_train !== null) }));
  }
  const drvStock = (z, m) => { const ch = dayChg(z.sym), exp = m.chgPct !== null ? Math.sign(m.chgPct) * Math.sign(z.beta) : 0;
    const moved = ch === null ? null : Math.sign(ch) === exp && Math.abs(ch) >= 1;
    return `<span class="drv-st"><b>${esc(z.sym)}</b>${rsBadge(z.sym)} ${ch !== null ? `<span class="n ${cls(ch)}">${pct(ch)}</span>` : ''}${moved === false && exp ? ' <span class="tag warn">not moved yet</span>' : ''}</span>`; };
  function driverCard(m, short) {
    const l = m.linked.slice(0, short ? 6 : 20);
    const up = l.filter(z => Math.sign(z.beta) * Math.sign(m.chgPct || 0) > 0), dn = l.filter(z => Math.sign(z.beta) * Math.sign(m.chgPct || 0) < 0);
    return `<div class="wrow"><div class="wtop"><b>${esc(m.name)}</b><span class="n ${cls(m.chgPct)}">${pct(m.chgPct)}</span><span class="meta">5 days ${pct(m.chg5Pct)} · ${dt(m.date)}</span></div>
      ${up.length ? `<div class="wlev"><span class="meta">Tends to help:</span> ${up.map(z => drvStock(z, m)).join('')}</div>` : ''}
      ${dn.length ? `<div class="wlev"><span class="meta">Tends to hurt:</span> ${dn.map(z => drvStock(z, m)).join('')}</div>` : ''}
      ${!l.length ? `<div class="meta">${Object.keys((S.data.drivers || {}).links || {}).length ? 'No NSE stock moves reliably with it.' : 'Its linked stocks are being measured.'}</div>` : ''}</div>`;
  }
  function viewDrivers() {
    const rows = driverRows();
    const note = '<p class="paper-note"><b>Measured, not assumed, and not a buy signal.</b> Each stock here moved with the driver after taking out the whole market\'s move, in both 2019-21 and 2021-23, and the link is checked on 2024-26. The driver move is since the last Indian close (global markets trade overnight), so most of it shows up in the stock at the open.</p>';
    if (!rows.length) return note + '<div class="empty">The driver prices arrive with the next engine run.</div>';
    return note + `<div class="dv-list wlist">${rows.sort((a, b) => Math.abs(b.chgPct || 0) - Math.abs(a.chgPct || 0)).map(m => driverCard(m, false)).join('')}</div>`;
  }
  function driverGroup() {
    const big = driverRows().filter(m => m.linked.length && Math.abs(m.chgPct || 0) >= DRV_BIG).sort((a, b) => Math.abs(b.chgPct) - Math.abs(a.chgPct));
    return `<div class="bl-grp"><h4><span class="vpill v-held">G</span> Global moves to watch <span class="meta">${big.length || ''}</span></h4>${big.length ? `<div class="dv-list wlist">${big.slice(0, 4).map(m => driverCard(m, true)).join('')}</div>` : `<p class="meta">No global driver moved ${DRV_BIG}%+ since the last close.</p>`}<p class="meta">Gold, silver, copper, aluminium, crude, gas, dollar, rupee, US yields, cotton, sugar. ${goLink('drivers', 'All drivers and their stocks')}.</p></div>`;
  }
  function zoneGroup() {
    const z = (S.liveRaw || {}).watchZones;
    if (!z || !z.length) return `<div class="bl-grp"><h4><span class="vpill v-held">★</span> Your watchlist</h4><p class="meta">Add your own zones in Telegram: <b>/watch PARAGMILK 290 300 support</b>. The phone alert comes when the price is in the zone; /unwatch and /watchlist manage it.</p></div>`;
    const rows = z.map(r => { const px = num(r.price), inside = px !== null && px >= r.low && px <= r.high, gap = px === null ? null : px > r.high ? (px / r.high - 1) * 100 : px < r.low ? (px / r.low - 1) * 100 : 0;
      return { g: gap === null ? 999 : Math.abs(gap), h: `<div class="wrow"><div class="wtop"><b>${esc(r.symbol)}</b>${inside ? '<span class="vpill v-buy">In your zone</span>' : ''}<span class="n" style="margin-left:auto">${px !== null ? inr(px) : '—'}</span></div>
        <div class="wlev"><span>Zone <b class="n">${inr(r.low)}–${inr(r.high)}</b></span>${gap ? `<span>${gap > 0 ? `${gap.toFixed(1)}% above` : `${(-gap).toFixed(1)}% below`}</span>` : ''}</div>${r.note ? `<div class="meta">${esc(r.note)}</div>` : ''}</div>` }; }).sort((a, b) => a.g - b.g);
    return `<div class="bl-grp"><h4><span class="vpill v-held">★</span> Your watchlist <span class="meta">${rows.length}</span></h4><div class="dv-list wlist">${rows.map(x => x.h).join('')}</div><p class="meta">Your own picks, not rule signals. Manage with /watch, /unwatch, /watchlist in Telegram.</p></div>`;
  }
  const goLink = (tab, label) => `<a href="#${tab}" data-go="${tab}">${label}</a>`;
  // 2.9.138 (owner, 11 Dec: "clean, professional"): long explanations fold into a small "How this works"
  // 2.9.139 (owner, 11 Dec: "can't switch ... not segregated"): Today and My trades get their own section pills
  function segs(key, list, def) {
    const cur = store.get('seg.' + key, def), k = list.some(x => x[0] === cur) ? cur : def;
    return [k, `<div class="subtabs segs" role="tablist">${list.map(([v, l, c]) => `<button type="button" class="stab" data-seg="${key}" data-v="${v}" aria-pressed="${v === k}">${l}${c ? ` <span class="c">${c}</span>` : ''}</button>`).join('')}</div>`];
  }
  function hint(html, label) { return html ? `<details class="hint"><summary>${label || 'How this works'}</summary><div class="hint-b">${html}</div></details>` : ''; }
  function viewToday() {
    const d = S.data, g = d.market || null, lv = S.liveRaw || {}, today = istDate(), hm = istHM();
    const pos = d.positions || [], bear = !!g && g.regime === 'BEAR', f = num(g && g.riskFactor) ?? 1;
    const maxT = num(g && g.maxTrades) ?? 5, full = pos.length >= maxT, sw = full ? swapPick() : null;
    const tradingDay = sessionDay(today);      // 2.9.182: exchange holidays too
    // 1 what each open trade needs (the market line is at the top of every tab) (tradeAction, the same line as My trades)
    const order = { bad: 0, warn: 1, good: 2, '': 3 };
    const acts = pos.map(p => ({ p, a: tradeAction(p) })).sort((x, y) => order[x.a[1]] - order[y.a[1]]);
    const todo = acts.filter(x => x.a[1] === 'bad' || x.a[1] === 'warn' || /sell|exit|stop to cost/i.test(x.a[0])).length;
    const trades = `<section class="td-sec"><h3>Your trades <span class="meta">${pos.length ? (todo ? `${todo} need${todo === 1 ? 's' : ''} a look` : 'nothing to do: hold') : ''}</span></h3>
      ${pos.length ? `<div class="blotter">${acts.map(({ p, a }) => `<a class="bl-row" href="#t-${esc(p.symbol)}"><span class="bl-sym">${esc(p.symbol)}<small>${p.strategy === 'DARVAS' ? 'Darvas' : isOffRule(p) ? 'Off-rule' : p.entryKind === 'NEWLIST' ? 'New listing' : 'PEAD'} · ${num(p.sessionsHeld) ?? '—'} session${num(p.sessionsHeld) === 1 ? '' : 's'}</small></span>
        <span class="r n">${inr(p.last)}<small class="${cls(p.pnlPct)}">${pct(p.pnlPct)}${num(p.rNow) !== null ? ` · ${num(p.rNow).toFixed(2)}R` : ''}</small></span>
        <span class="bl-act"><b class="act ${/^Hold/.test(a[0]) ? '' : a[1]}">${esc(a[0])}</b><small>${a[2]}</small>${provTag(p, a)}${(t => t ? `<small class="gap">${t}</small>` : '')(gapText(lineGaps(p)))}${p.nextResult?.warn ? `<small class="down">Results ${dt(p.nextResult.date)}: decide before</small>` : ''}</span></a>`).join('')}</div>
      <p class="meta">Sell rules act on the close, 3:15-3:25 pm. "It closed below" means the sell is due at the next session. Tap a trade for its levels.</p>` : '<p class="meta">No open trade.</p>'}</section>`;
    // 2 buys: the board (gap / day 2 / Darvas 4%), the Darvas pullbacks confirmed at 3:15, PEAD waiting entries at the trigger
    const b = lv.board && lv.board.date === today ? lv.board : null;
    const K = { peg: 'Power earnings gap', d2: 'PEAD day 2', dv4: 'Darvas 4% day' };
    const notLimit = x => !/\(limit \d+\)/.test(x);
    const secOfSym = sym => { const r = ((d.darvas || {}).rows || []).find(x => x.symbol === sym); const it = (d.items || []).find(x => x.symbol === sym); return (it && (P(it).sectorKey || it.sector)) || (r && r.sector) || null; };
    const sameSec = (sym, sec0) => { const sec = sec0 || secOfSym(sym), same = pos.filter(p => sec && p.sector === sec && p.symbol !== sym).map(p => p.symbol); return same.length ? [`already holding ${same.join(', ')} in ${sec}`] : []; };
    const buys = [];
    // 2.9.149 (owner, 13 Dec review): every Today row says its risk, a sector already held, exchange surveillance and PEAD half size
    const survOf = sym => { const r = ((d.darvas || {}).rows || []).find(x => x.symbol === sym), it = (d.items || []).find(x => x.symbol === sym); return (r && r.surveillance) || (it && P(it).surveillance) || null; };
    const rowTags = (sym, risk, pead, sec, half, rl = 'Risk') => {
      const t = [], cap = pead ? 10 : 5;
      if (risk !== null && risk !== undefined && Number.isFinite(risk)) t.push(`<span class="tag ${risk > cap ? 'bad' : ''}">${rl} ${risk.toFixed(1)}%${risk > cap ? ` (max ${cap}%)` : ''}</span>`);
      for (const x of sameSec(sym, sec)) t.push(`<span class="tag warn">${esc(x)}</span>`);
      const sv = survOf(sym); if (sv) t.push(`<span class="tag ${sv.level === 'BLOCK' ? 'bad' : 'warn'}" title="${esc(sv.text || '')}">${esc((sv.tags || []).join(', ') || 'Exchange caution')}${sv.level === 'BLOCK' ? ': no new entry' : ''}</span>`);
      if (half) t.push('<span class="tag">Half size: mixed market</span>');
      const ft = factTags(sym); if (ft) t.push(ft);   // 2.9.157
      return t.join(' ');
    };
    // 2.9.173 (owner, 26 Dec: "still many confusing words ... same sector but not showing price and buying range ...
    // segregation of different kind of trades"): every row shows its levels and one plain line on what to do; a rule
    // that skips it is said in plain words; industry, trend, liquidity and the rest sit behind "More". Display only.
    const plainWhy = t => String(t).replace(/^already holding (.+) in (.+)$/, 'you already hold $1 in $2 (one trade per sector)').replace(/^exchange surveillance: ?(.*)$/, 'the exchange blocks new buys ($1)');
    const skipOf = (sym, sec) => { const w = sameSec(sym, sec).map(plainWhy), sv = survOf(sym);
      if (sv && sv.level === 'BLOCK') w.push(`the exchange blocks new buys (${(sv.tags || []).join(', ') || 'surveillance'})`);
      return w; };
    const riskTxt = (risk, cap) => risk !== null && risk !== undefined && Number.isFinite(risk) ? `<span class="${risk > cap ? 'down' : ''}">Risk <b class="n">${risk.toFixed(1)}%</b>${risk > cap ? ` (max ${cap}%)` : ''}</span>` : '';
    const moreTags = sym => { const t = [], sv = survOf(sym);
      if (sv && sv.level !== 'BLOCK') t.push(`<span class="tag warn" title="${esc(sv.text || '')}">${esc((sv.tags || []).join(', ') || 'Exchange caution')}</span>`);
      const it = indTag(sym), ft = factTags(sym); if (it) t.push(it.trim()); if (ft) t.push(ft);
      return t.join(' '); };
    for (const r of (b && b.rows) || []) buys.push({ sym: r.symbol, kind: K[r.kind] || r.label, price: num(r.price), stop: num(r.stop), f, ev: r.evidence, held: !!r.held || pos.some(p => p.symbol === r.symbol),
      exit: r.kind === 'dv4' ? `half at +2R ${inr(r.halfTarget)}, then the 10 EMA trail` : `stop to cost at +1R ${inr(r.oneR)}`, probs: (r.problems || []).filter(notLimit).filter(x => x !== 'already held' && !/^already holding /.test(x)).concat(sameSec(r.symbol, r.sector)) });
    const ds = lv.darvasSetups && lv.darvasSetups.date === today ? lv.darvasSetups.setups || {} : {};
    for (const [sym, v] of Object.entries(ds)) if (!buys.some(x => x.sym === sym)) buys.push({ sym, kind: 'Darvas pullback', price: num(v.price), stop: num(v.stop), f, held: pos.some(p => p.symbol === sym),
      exit: `half at +2R ${inr(v.halfTarget)}, then the 10 EMA trail`, probs: sameSec(sym) });
    for (const it of radarAll()) {
      // 2.9.157 (owner, 16 Dec: "Build all 7"): a stock you hold that shows a fresh PEAD buy (2.9.156 releases a new
      // pullback zone after an earlier entry) is listed as "already held", never as a new buy
      const hp = heldPos(it), v = hp ? verdictPead(it, true) : verdict(it); if (v[0] !== 'Buy') continue;
      const pl = P(it).plan || {};
      buys.push({ sym: it.symbol, held: !!hp, kind: 'PEAD at its trigger', price: scrLast(it), stop: num(pl.sl), f: (num(pl.regimeFactor) ?? 1) * (num(pl.sizeFraction) ?? 1), ev: P(it).evidence ? P(it).evidence.score : null,
        exit: `stop to cost at +1R ${inr(num(pl.entry) + (num(pl.entry) - num(pl.sl)))}`, probs: sameSec(it.symbol), note: `trigger ${inr(pl.entry)}; buy only if still above at 3:15-3:25 pm` });
    }
    // 2.9.149 (owner, 13 Dec review): on a weekend "Were buys today 0" hid Friday's buys. Show the setups that formed at
    // the last session's official close (the engine's Darvas pullback check, and the live board if it is from that day).
    const lastDay = String((d.darvas || {}).asOf || (lv.board || {}).date || '');
    const lastWd = lastDay ? new Date(lastDay + 'T00:00:00Z').toLocaleDateString('en-IN', { weekday: 'short', timeZone: 'UTC' }) : '';
    const lastName = lastDay ? `${lastWd} ${dt(lastDay)}` : 'the last session';
    if (!tradingDay && lastDay && lastDay < today) {
      const lb = lv.board && lv.board.date === lastDay ? lv.board : null;
      for (const r of (lb && lb.rows) || []) if (!buys.some(x => x.sym === r.symbol)) buys.push({ sym: r.symbol, kind: K[r.kind] || r.label, price: num(r.price), stop: num(r.stop), f, ev: r.evidence, held: !!r.held || pos.some(p => p.symbol === r.symbol),
        exit: r.kind === 'dv4' ? `half at +2R ${inr(r.halfTarget)}, then the 10 EMA trail` : `stop to cost at +1R ${inr(r.oneR)}`, probs: (r.problems || []).filter(notLimit).filter(x => x !== 'already held' && !/^already holding /.test(x)).concat(sameSec(r.symbol, r.sector)) });
      for (const r of ((d.darvas || {}).rows || [])) {
        if (!r.formedToday || !(r.v2 && r.v2.ok) || String(r.asOf) !== lastDay || buys.some(x => x.sym === r.symbol)) continue;
        const c = num(r.close), stp = num(r.v2.stop);
        buys.push({ sym: r.symbol, kind: 'Darvas pullback', price: c, stop: stp, f, held: pos.some(p => p.symbol === r.symbol), sec: r.sector, surv: r.surveillance,
          exit: `half at +2R ${c !== null && stp !== null ? inr(c + 2 * (c - stp)) : '—'}, then the 10 EMA trail`, probs: sameSec(r.symbol, r.sector),
          note: r.next && r.next.ok ? `Next session it is judged again: zone ${zoneTxt(r.next)}, stop ${inr(r.next.stop)} (risk up to ${num(r.next.riskPct) !== null ? num(r.next.riskPct).toFixed(1) + '%' : '—'})` : 'No buy zone for the next session' });
      }
    }
    // 2.9.150 (owner, 14 Dec: "Top 3 and the check"): buys in RS rating order, highest first, unrated last. Display
    // only: the 13 Dec site backtest (Darvas only, 10 seeds) grew the account 20.3% a year taking the highest RS first
    // vs 12.7% in random order. Which to pick when there are more buys than slots stays a February review question.
    // 2.9.153 (owner, 14 Dec: "Add the display"): daily range band first (4%+, 3-4%, under 3%, unknown), RS inside each band.
    const rsKey = x => rsOf(x.sym) ?? -1;
    // 2.9.163 (owner, 19 Dec review): a signal that fails a rule (exchange surveillance block, a sector already held,
    // results too close) is not a buy. It was listed and counted with a share size (BLISSGVS 18 Dec: long-term ASM stage
    // 4, BE series, closed at its 5% upper circuit). Now it goes to its own short list with the reason. Display only:
    // the same checks the phone alert prints as "RULE CHECK"; an exchange caution (ASM stage 1, 5% band) stays a buy.
    const blockers = x => { const b = (x.probs || []).filter(t => !/^exchange caution/.test(t)); const sv = survOf(x.sym);
      if (sv && sv.level === 'BLOCK' && !b.some(t => /^exchange surveillance/.test(t))) b.push('exchange surveillance: ' + (sv.tags || []).join(', '));
      return b; };
    const sortBuys = l => l.sort((a, z) => adrBand(z.sym) - adrBand(a.sym) || rsKey(z) - rsKey(a));
    const open = sortBuys(buys.filter(x => !x.held && !blockers(x).length)), failed = sortBuys(buys.filter(x => !x.held && blockers(x).length)), done = buys.filter(x => x.held);
    const closed = hm > 930 || !tradingDay;
    const buyRow = x => { const q = bear ? null : boardQty(x.price, x.stop, x.f), risk = x.price && x.stop && x.price > x.stop ? (x.price - x.stop) / x.price * 100 : null;
      const ex = [/^Darvas pullback/.test(x.kind) ? ageTag(dvRowOf(x.sym)) : '', adrTag(x.sym), x.ev !== null && x.ev !== undefined ? ` <span class="tag ${x.ev >= 2 ? 'good' : x.ev < 0 ? 'bad' : ''}">Evidence ${evNum(x.ev)}</span>` : '', moreTags(x.sym)].filter(Boolean).join(' ');
      return `<div class="dv-row${x.probs.length ? '' : ' dv-ok'}"><div class="dv-top"><b class="dv-name">${esc(x.sym)}</b><span class="tag">${esc(x.kind)}</span>${resBadge(x.sym)}${rsBadge(x.sym)}<span class="dv-px n">${inr(x.price)}</span></div>
        <div class="dv-line">${!tradingDay ? `Was a buy at the ${esc(lastName)} close` : closed ? 'Was a buy' : 'Buy 3:15-3:25 pm'} near <b class="n">${inr(x.price)}</b> · stop <b class="n">${inr(x.stop)}</b>${risk !== null ? ` <span class="meta">(risk ${risk.toFixed(1)}% at this price)</span>` : ''}</div>
        <div class="dv-line">${bear ? '<span class="tag bad">Bear market: no new trades</span>' : qtyTxt(q, x.f)}</div>
        <div class="dv-sub">${x.note ? esc(x.note) + '. ' : ''}Exit: ${x.exit}.</div>
        ${x.probs.length ? `<div class="dv-sub">${x.probs.map(t => `<span class="tag warn">${esc(plainWhy(t))}</span>`).join(' ')}</div>` : ''}
        ${ex ? `<details class="wmore"><summary>More</summary><div>${ex}</div></details>` : ''}</div>`; };
    const limitNote = !bear && full && open.length ? `<p class="note warn-t">${pos.length} of ${maxT} trades open. ${sw ? `To take a buy, sell <b>${esc(sw.symbol)}</b> first (held ${sw.held} sessions, ${sw.r >= 0 ? '+' : ''}${sw.r.toFixed(1)}R; the swap rule).` : 'No trade fits the swap rule (held 10+ sessions and under +0.5R), so no new buy.'}</p>` : '';
    const free = Math.max(0, maxT - pos.length);
    const slotNote = !bear && !full && open.length ? `<p class="meta slots"><b>${free} of ${maxT} slots free</b>${open.length > free ? `, ${open.length} buys` : ''}. Widest daily range first (4%+, then 3-4%, then under 3%), highest RS inside each; one trade per sector.</p>` : '';
    // 2.9.157 (owner, 16 Dec: "Build all 7"): a buy signal in a stock you already hold gets its own red row so it is
    // never bought twice; "Bought today" only for a position opened today
    const heldRows = l => { if (!l.length) return '';
      const bt = l.filter(x => (pos.find(p => p.symbol === x.sym) || {}).entryDate === today), ah = l.filter(x => !bt.includes(x));
      return (ah.length ? `<div class="dv-list">${ah.map(x => { const hp = pos.find(p => p.symbol === x.sym) || {};
        return `<div class="dv-row held-row"><div class="dv-top"><b class="dv-name">${esc(x.sym)}</b><span class="tag bad">Already held: not a new buy</span><span class="tag">${esc(x.kind)}</span><span class="dv-px n">${inr(x.price)}</span></div>
          <div class="dv-sub">You hold it since ${dt(hp.entryDate)} at ${inr(num(hp.avgPrice) ?? num(hp.entryPrice))}. The signal is the same stock again; buying it would double the position. Manage it on ${goLink('trades', 'My trades')}.</div></div>`; }).join('')}</div>` : '')
        + (bt.length ? `<p class="meta">Bought today: ${bt.map(x => `<b>${esc(x.sym)}</b> (${esc(x.kind)})`).join(', ')}.</p>` : ''); };
    let status;
    if (!tradingDay) status = open.length ? `Market closed today. These formed at the ${esc(lastName)} close, and that close was the buy. Missed one? It is not a buy on the next session unless it qualifies again then (see Near entry).` : `Market closed today. No buy ${failed.length ? 'passed your rules' : 'formed'} at the ${esc(lastName)} close.`;
    else if (closed) status = open.length ? 'The market has closed; these were today\'s buys.' : 'The market has closed. No buy qualified today.';
    else if (hm < 870) status = 'The board checks today\'s candles from 2:30 pm; phone alerts come from 3:08 pm with the stop and size. Buy only 3:15-3:25 pm, at the close.';
    else status = open.length ? `Checked ${b ? esc(b.at) + ' IST' : 'today'}; it re-checks every 5 minutes until 3:27. Buy only if the row is still here at 3:15-3:25 pm (limit order), then place the stop.` : `Nothing qualifies right now${b ? ` (checked ${b.checked} stocks at ${esc(b.at)} IST)` : ''}. It re-checks every 5 minutes until 3:27.`;
    const buySec = `<div class="bl-grp"><h4><span class="vpill v-buy">1</span> ${!tradingDay ? `Were buys at the ${esc(lastName)} close` : closed ? 'Was ready to buy today' : 'Ready to buy, 3:15-3:25 pm'} <span class="meta">${open.length || ''}</span></h4>
      ${bear && open.length ? '<p class="note warn-t">Bear market: these are shown for the record only. No new trades.</p>' : limitNote || slotNote}
      ${tradingDay && !closed && hm < 915 && open.length && !bear ? pauseNote('early') : ''}
      ${open.length ? `<div class="dv-list">${open.map(buyRow).join('')}</div>` : ''}
      <p class="meta">${status}</p>
      ${failed.length ? `<div class="bl-kind skip-h">Your rules skip these <span class="meta">${failed.length}</span></div><div class="dv-list fail-list">${failed.map(x => { const rk = x.price && x.stop && x.price > x.stop ? (x.price - x.stop) / x.price * 100 : null;
        return `<div class="dv-row held-row"><div class="dv-top"><b class="dv-name">${esc(x.sym)}</b><span class="tag bad">Not a buy: fails your rules</span><span class="tag">${esc(x.kind)}</span>${resBadge(x.sym)}</div>
        <div class="dv-line">Signal near <b class="n">${inr(x.price)}</b> · stop <b class="n">${inr(x.stop)}</b>${rk !== null ? ` · risk ${rk.toFixed(1)}%` : ''}</div>
        <div class="dv-sub skip-why">Skip: ${esc(blockers(x).map(plainWhy).join('; '))}.</div></div>`; }).join('')}</div>` : ''}
      ${heldRows(done)}</div>`;
    // 3 what could qualify next: the day-2 list, the Darvas zones, the 4% day watch list, PEAD waiting entries under the trigger
    const bb = d.buyBoard || null, dv = d.darvas || null, nextIsToday = !!bb && String(bb.asOf) < today && !closed;
    const when = nextIsToday ? 'today' : 'the next session';
    // 2.9.117: one row a stock; the levels on their own line (Zone / Dip / Stop), the state in grey after
    // 2.9.173: name, kind and only the chips that change the decision (results soon, RS); the levels; one line on what
    // to do; a rule that skips it in red; the rest behind More
    const wRow = (sym, kind, ...parts) => { const o = parts.length && typeof parts[parts.length - 1] === 'object' ? parts.pop() : { s: parts.length > 3 ? parts.pop() : '' }, sk = o.skip || [];
      return `<div class="wrow"${sk.length ? ' data-skip="1"' : ''}><div class="wtop"><b>${esc(sym)}</b>${/day 2/.test(kind) ? `<span class="tag">${kind}</span>` : ''}${rowBadges(sym)}${/^Darvas/.test(kind) ? rsBadge(sym, true) : ''}</div><div class="wlev">${parts.filter(Boolean).map(x => `<span>${x}</span>`).join('')}</div>${sk.length ? `<div class="skip-why">Skip: ${esc(sk.join('; '))}.</div>` : `${o.s ? `<div class="wnow">${o.s}</div>` : ''}${o.more ? `<details class="wmore"><summary>More</summary><div>${o.more}</div></details>` : ''}`}</div>`; };
    // 2.9.118 (owner, 8 Dec: "one section: ready for buying, near entry, watching"): every candidate from every setup,
    // sorted by how close it is. Near entry = the day-2 list, a Darvas zone the close is in or within 2% of, a PEAD
    // waiting entry within 3% under its trigger. Watching = the rest up to 8% away. Same data and levels as before.
    const nearL = [], watchL = [];
    for (const c of (bb && bb.d2) || []) if (!pos.some(p => p.symbol === c.symbol)) { const sk = skipOf(c.symbol); nearL.push({ k: 'PEAD', g: 0, skip: sk.length, h: wRow(c.symbol, 'PEAD day 2', `Buy at or above <b class="n">${inr(c.reactionClose)}</b>`, `Stop about <b class="n">${inr(c.stopAtClose)}</b>`, riskTxt(num(c.reactionClose) && num(c.stopAtClose) ? (num(c.reactionClose) - num(c.stopAtClose)) / num(c.reactionClose) * 100 : null, 10), { s: `A buy ${when} if it is at or above ${inr(c.reactionClose)} at 3:15-3:25 pm.`, skip: sk, more: moreTags(c.symbol) }) }); }
    const zones = ((dv && dv.rows) || []).filter(r => r.watch && !heldPos(r) && !(r.noEntry || []).length && r.next && r.next.ok).map(r => {
      const z = r.next, c = num(r.close), inside = c >= z.low && c <= z.high, gap = c > z.high ? (c / z.high - 1) * 100 : c < z.low ? (z.low / c - 1) * 100 : 0;
      return { r, z, inside, gap, txt: inside ? 'closed inside the zone' : c > z.high ? `needs a ${gap.toFixed(1)}% dip into the zone` : `${gap.toFixed(1)}% under the zone` };
    });
    const dvOff = dv && dv.market && dv.market.ok === false;
    zones.forEach(({ r, z }) => { const x = dvLive(r, dv); if (x.key === 'fail' || x.key === 'off') return;
      const inZ = x.key === 'zone' || (x.p >= z.low && x.p <= z.high);      // 2.9.182: inside by price (BOSCHLTD read "-0.6% under the zone")
      const gap = inZ ? 0 : x.p > z.high ? (x.p / z.high - 1) * 100 : (z.low / x.p - 1) * 100;
      const sk = skipOf(r.symbol, r.sector), where = inZ ? 'In the zone' : x.key === 'ext' ? `${gap.toFixed(1)}% above the zone` : `${gap.toFixed(1)}% under the zone`;
      const now = x.live ? `<b>${esc(x.label)}</b>. ${esc(x.text)}` : `<b>${where}.</b> A buy at 3:15-3:25 pm ${when} if the day's low reaches ${inr(z.touch)} and it closes in the zone, in the top half of the day's range.`;
      const more = `4% day ${x.hit ? dt(x.hit.date) : '—'}${x.ago !== null ? ` (${x.ago} session${x.ago === 1 ? '' : 's'} ago)` : ''}${x.dist !== null ? ` · ${Math.abs(x.dist).toFixed(1)}% ${x.dist >= 0 ? 'above' : 'below'} the 10 EMA (${esc(x.when)})` : ''}${x.fails.length ? `<br>The last close was not a buy: ${esc(x.fails.join('; '))}.` : ''}<br>${moreTags(r.symbol)}`;
      (gap <= 2 ? nearL : watchL).push({ k: 'Darvas', g: gap, rs: rsLevel(r.symbol), skip: sk.length, h: wRow(r.symbol, 'Darvas pullback', `Zone ${zoneTxt(z, true)}`, `Now <b class="n">${inr(x.p)}</b>`, `Stop <b class="n">${inr(z.stop)}</b>`, riskTxt(num(z.riskPct), 5), { s: now, skip: sk, more }) }); });
    radarAll().filter(it => !heldPos(it) && verdictPead(it)[2] === 'under').forEach(it => {
      const gap = (num(P(it).plan.entry) / scrLast(it) - 1) * 100;
      if (gap > 8) return;
      const pl0 = P(it).plan, e0 = num(pl0.entry), s0 = num(pl0.sl);
      const sk = skipOf(it.symbol), half = (num(pl0.regimeFactor) ?? 1) < 1;
      (gap <= 3 ? nearL : watchL).push({ k: 'PEAD', g: gap, skip: sk.length, h: wRow(it.symbol, 'PEAD waiting', `Buy above <b class="n">${inr(pl0.entry)}</b>`, `Now <b class="n">${inr(scrLast(it))}</b>`, `Stop <b class="n">${inr(pl0.sl)}</b>`, riskTxt(e0 && s0 !== null ? (e0 - s0) / e0 * 100 : null, 10),
        { s: `<b>${gap.toFixed(1)}% under the trigger.</b> A buy at 3:15-3:25 pm if it is between ${inr(e0)} and ${inr(e0 * 1.03)}${half ? ', at half size (mixed market)' : ''}.`, skip: sk, more: `Grade ${grade(it).tier}, evidence ${evNum(P(it).evidence ? P(it).evidence.score : 0)}<br>${moreTags(it.symbol)}` }) });
    });
    // 2.9.119 (owner, 8 Dec: "not just Darvas, PEAD too ... it's in a buy zone"): a PEAD setup that ran past its buy zone
    // (the trigger to +3%) becomes a buy again if it pulls back into it; within 3% of the zone = near, up to 8% = watching
    radarAll().filter(it => !heldPos(it) && verdictPead(it)[0] === 'Watch' && BUY_SIG.has(P(it).plan?.signal)).forEach(it => {
      const pl = P(it).plan, e = num(pl.entry), sl = num(pl.sl), l = scrLast(it);
      if (e === null || sl === null || !l || l <= e * 1.03) return;
      const gap = (l / (e * 1.03) - 1) * 100;
      if (gap > 8) return;
      const sk = skipOf(it.symbol), half = (num(pl.regimeFactor) ?? 1) < 1;
      (gap <= 3 ? nearL : watchL).push({ k: 'PEAD', g: gap, skip: sk.length, h: wRow(it.symbol, 'PEAD pullback', `Buy zone <b class="n">${inr(e)}–${inr(e * 1.03)}</b>`, `Now <b class="n">${inr(l)}</b>`, `Stop <b class="n">${inr(sl)}</b>`, riskTxt((e * 1.03 - sl) / (e * 1.03) * 100, 10),
        { s: `<b>${gap.toFixed(1)}% above the zone.</b> A buy only if it dips back into the zone by 3:15-3:25 pm${half ? ', at half size (mixed market)' : ''}.`, skip: sk, more: `Evidence ${evNum(P(it).evidence ? P(it).evidence.score : 0)} · risk is at the zone top; ${((l - sl) / l * 100).toFixed(1)}% at today's price<br>${moreTags(it.symbol)}` }) });
    });
    nearL.sort((x, y) => x.g - y.g); watchL.sort((x, y) => x.g - y.g);
    const CAP = 5, dv4 = (bb && bb.dv4) || [];
    const KN = { PEAD: ['PEAD', 'after results'], Darvas: ['Darvas pullback', 'after a 4% day'] };
    const grp = (n, cls, title, all, empty, fold) => { const list = all.filter(x => !x.skip), sk = all.filter(x => x.skip);
      return `<div class="bl-grp"><h4><span class="vpill ${cls}">${n}</span> ${title} <span class="meta">${list.length || ''}</span></h4>
      ${list.length ? ['PEAD', 'Darvas'].map(k => { const l = list.filter(x => x.k === k); if (k === 'Darvas') l.sort((a, b) => (b.rs || 0) - (a.rs || 0) || a.g - b.g); return `<div class="bl-kind">${KN[k][0]} <small>${KN[k][1]}</small> <span class="meta">${l.length || ''}</span></div>` + (l.length ? `<div class="dv-list wlist">${l.slice(0, CAP).map(x => x.h).join('')}</div>${l.length > CAP ? `<p class="meta">${l.length - CAP} more in ${k === 'PEAD' ? goLink('radar', 'Stocks → PEAD') : goLink('darvas', 'Stocks → Darvas')}.</p>` : ''}` : `<p class="meta">No ${KN[k][0]} stock here now.</p>`); }).join('') : `<p class="meta">${empty}</p>`}
      ${!sk.length ? '' : fold ? `<details class="skip-grp"><summary><b>Your rules skip ${sk.length}</b> <span class="meta">(sector already held or exchange block): tap for their levels</span></summary><div class="dv-list wlist">${sk.map(x => x.h).join('')}</div></details>`
        : `<div class="bl-kind skip-h">Your rules skip these <small>sector already held or exchange block</small> <span class="meta">${sk.length}</span></div><div class="dv-list wlist">${sk.map(x => x.h).join('')}</div>`}</div>`; };
    const nearSec = grp(2, 'v-watch', `Near entry, ${when}`, nearL, 'Nothing within 2-3% of a buy.');
    const watchSec2 = grp(3, 'v-held', 'Watching', watchL, 'Nothing else within 8%.', true) + hint(`${dv4.length ? `Plus ${dv4.length} Stage 2 stocks for the Darvas 4% day${dv4.some(x => rsLevel(x.symbol) === 2) ? ` (<b>${dv4.filter(x => rsLevel(x.symbol) === 2).length}</b> of them <span class="tag rs90">RS 90+</span>)` : ''}: any that closes 4%+ up on higher volume above its 20-day high becomes ready to buy${dvOff ? ' once NIFTY 500 is back above its 50 EMA' : ''}; the board checks from 2:30 pm. ` : ''}${!((bb && bb.d2) || []).length ? 'Day-2 and gap buys need fresh results; the next results season starts in mid-January.' : ''}`, 'Darvas 4% day watch and results season');
    const cats = reactingNews();
    const newsGrp = `<div class="bl-grp"><h4><span class="vpill v-held">N</span> News the market is acting on <span class="meta">${cats.length || ''}</span></h4>${cats.length ? `<div class="dv-list wlist">${cats.slice(0, 6).map(catRow).join('')}</div>` : `<p class="meta">No stock with fresh news is up ${REACT_PCT}%+ on ${REACT_VOL}x volume right now.</p>`}${hint(`Business news from the last two days where the stock is up ${REACT_PCT}%+ today on ${REACT_VOL}x+ its usual volume. Information, not a buy signal. ${goLink('news', 'All news')}.`)}</div>`;
    // 2.9.173: the other two kinds of trade, one line each, so every kind has its place on the buy list
    const nlB = NL(), nlN = nlReady(nlB).length, nlFs = nlB && nlB.rows ? nlB.rows.filter(nlFell).sort((x, y) => nlUnder(x) - nlUnder(y)) : [], s2B = S2(), s2N = s2B && s2B.rows ? s2Split(s2B.rows).fresh.length : 0;
    // 2.9.176: the watch group with its levels, and what the trades typed on New listings need
    const nlOwn = nlTrades().map(t => ({ t, z: nlDo(t) })), nlX = nlFs.filter(r => ['crossed', 'back'].includes(nlState(r).k)).length;
    const nlSecT = nlFs.length || nlOwn.length ? `<div class="bl-grp"><h4><span class="vpill v-watch">N</span> New listings to watch <span class="meta">${nlFs.length || ''}</span></h4>${nlOwn.length ? `<div class="dv-list wlist">${nlOwn.map(({ t, z }) => `<div class="wrow"><div class="wtop"><b>${esc(t.s)}</b><span class="tag ${z.a[1] === 'good' ? 'go' : z.a[1]}">${z.a[0]}</span><span class="meta">your trade on this phone</span></div><div class="wnow">${z.a[2]}</div></div>`).join('')}</div>` : ''}${nlFs.length ? `<p class="meta">Crossed the box on ${dt(nlB.asOf)}, closed back below. ${nlX ? `<b>${nlX} crossed today.</b> ` : ''}Not one of your buy rules.</p><div class="dv-list wlist">${nlFs.slice(0, 5).map(r => nlFellRow(r, dt(nlB.asOf), true)).join('')}</div>` : ''}<p class="meta">${goLink('newlist', nlFs.length > 5 ? `All ${nlFs.length}, how to order, and "I bought this"` : 'How to order, and "I bought this"')}</p></div>` : '';
    const otherK = nlB || s2B ? `<div class="bl-grp"><h4><span class="vpill v-held">4</span> Other kinds of trade</h4><p class="meta">${nlB ? `<b>${goLink('newlist', 'New listings')}</b>: ${nlN} buy-stop${nlN === 1 ? '' : 's'} for the next session (buy above the box high, before 9:15).` : ''}${nlB && s2B ? '<br>' : ''}${s2B ? `<b>${goLink('setup2', 'Setup 2')}</b>: ${s2N ? `${s2N} new` : 'nothing new'}. For information only, not one of your rules.` : ''}</p></div>` : '';
    const buyList = `<section class="td-sec buylist">${bear ? '<p class="note warn-t">Bear market: no new trades until the gauge turns. The list is for watching only.</p>' : ''}${buySec}${nearSec}${watchSec2}${nlSecT}${otherK}${nearL.concat(watchL).some(x => x.k === 'Darvas' && x.rs) ? hint(RS_NOTE, 'What RS 90+ / RS 85+ means') : ''}</section>`;
    // 2.9.139: Today in four sections; your trades sit beside them on a wide screen (on a phone: the glance tile)
    const more = `<p class="td-more">Details: ${goLink('record', 'Market gauge and the rules')} · ${goLink('record', 'The board\'s live record')} · ${goLink('radar', 'All PEAD setups')} · ${goLink('darvas', 'Darvas')}</p>`;
    // 2.9.116 (owner, 8 Dec): when the live prices are from, with a refresh button; amber when older than 6 minutes
    // in the 3:05-3:25 pm buy window (they come every 5 minutes, so 6 avoids a false alarm just before each one)
    const lat = (S.liveRaw || {}).generatedAt ? new Date(S.liveRaw.generatedAt) : null, ageM = lat ? (Date.now() - lat) / 60000 : null;
    const win = tradingDay && hm >= 905 && hm <= 925, stale = win && (ageM === null || ageM > 6);
    const pxbar = `<div class="pxbar${stale ? ' stale' : ''}"><span>${lat ? `Prices ${new Date(lat.getTime() + 330 * 60000).toISOString().slice(0, 10) !== today ? lat.toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'Asia/Kolkata' }) + ', ' : ''}${lat.toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata' })}${ageM >= 1 && ageM < 600 ? ` (${Math.round(ageM)} min ago)` : ''}` : 'No live prices yet'}${stale ? ': <b>old for the buy window, refresh</b>' : marketOpenIST() ? '; they update every 5 minutes' : ''}</span><button type="button" data-act="refresh-now">Refresh</button></div>`;
    // 2.9.138 (owner, 11 Dec): the day at a glance, one tile each: market, trades, buys, near entry, next event
    // 2.9.182: your own stocks' dates count too (INTEGRIS lock-in on 8 Jan came before the results season)
    const ownEv = pos.flatMap(p => { const r = ((NL() || {}).rows || []).find(x => x.symbol === p.symbol), k = r && r.lockin; return [...(k ? [[k.d30, '30-day'], [k.d90, '90-day']].map(([d_, n]) => ({ date: d_, label: `${p.symbol} ${n} lock-in ends, you hold it` })) : []), ...(p.nextResult && p.nextResult.date ? [{ date: p.nextResult.date, label: `${p.symbol} results, you hold it` }] : [])]; });
    const nextEv = [...((d.policy || {}).events || []), ...ownEv].filter(e => String(e.date) >= today).sort((a, b) => String(a.date).localeCompare(String(b.date)))[0];
    const tile = (lbl, val, sub, c, go) => `<div class="gl-t${c ? ' ' + c : ''}"${go ? ` role="button" tabindex="0" data-go="${go}"` : ''}><span class="gl-l">${lbl}</span><b class="gl-v">${val}</b><span class="gl-s">${sub}</span></div>`;
    const glance = `<div class="glance">`   // the market sits in the banner above
      + tile('Your trades', `${pos.length}<small>/${maxT}</small>`, pos.length ? (todo ? `${todo} need${todo === 1 ? 's' : ''} a look` : 'all on hold') : 'none open', todo ? 'warn' : '', 'trades')
      + tile(!tradingDay ? `Buys on ${esc(lastWd || 'last day')}` : closed ? 'Were buys today' : 'Ready to buy', String(open.length), closed ? `at the ${!tradingDay ? esc(dt(lastDay)) + ' ' : ''}close` : 'buy 3:15-3:25 pm', open.length ? 'go' : '')
      + tile('Near entry', String(nearL.filter(x => !x.skip).length), `${watchL.filter(x => !x.skip).length} more watching`, '')
      + (() => { const b = NL(); if (!b || !b.rows) return ''; const x = Object.values((nlLive() || {}).hits || {}).filter(h => !h.gap).length, n = nlReady(b).length; return (w => tile('New listings', x ? String(x) : String(n), x ? 'box high crossed today' : `buy-stops to set${w ? `, ${w} to watch` : ''}`, x ? 'go' : '', 'newlist'))(b.rows.filter(nlFell).length); })()   // 2.9.169
      + (nextEv ? tile('Next event', dt(nextEv.date), esc(nextEv.label), '') : '') + '</div>';
    const [seg, segBar] = segs('today', [['buy', 'Buy list', open.length + nearL.filter(x => !x.skip).length], ['heat', 'Hot industries'], ['news', 'News'], ['mine', 'Watchlist']], 'buy');
    const hot = heatCard(false);
    const body = seg === 'heat' ? `<section class="td-sec">${hot || '<p class="empty">No Darvas watch stock is in a heating industry right now. All industries: Records &gt; Sectors.</p>'}</section>`
      : seg === 'news' ? `<section class="td-sec">${policyCard(false)}${newsGrp}${driverGroup()}</section>`
      : seg === 'mine' ? `<section class="td-sec">${zoneGroup()}</section>` : buyList;
    return pxbar + glance + tipBox() + (todo ? trades : '') + `<div class="td-cols"><div class="td-main">${segBar}${body}</div><aside class="td-side">${todo ? '' : trades}</aside></div>` + more;   // a trade that needs action comes first
  }
  function viewIntraday() {
    const note = '<p class="paper-note"><b>Separate paper test, not your swing rules.</b> These are day trades tracked on paper (in at the 9:20 breakout, out by 3:15). They are not buys for your account under the 3:15-3:25 pm rules; the record below shows how the test is doing.</p>';   // 2.9.116
    return note + viewIntradayBody();
  }
  function viewIntradayBody() {
    const lv = S.liveRaw || {}, today = istDate(), t = lv.intraday || null, rec = lv.intradayRecord || null;
    const isToday = !!t && t.date === today, picks = (t && t.picks) || [], bt = Object.assign({}, ID_BT, (rec && rec.backtest) || {});
    let todayCard;
    if (picks.length) {
      const traded = picks.filter(p => ['OPEN', 'STOPPED', 'CLOSED'].includes((p.status || {}).state));
      const dayR = traded.reduce((a, p) => a + (num(p.status.r) || 0), 0);
      todayCard = `<section class="card dv-now"><h3>${isToday ? 'Today' : 'Last session, ' + dt(t.date)}: stocks in play</h3>
        <p class="meta">Picked at ${esc(t.pickedAt)} from ${esc(t.universe)} F&amp;O stocks${t.updatedAt ? ` · updated ${esc(t.updatedAt)}` : ''}${t.late ? ' · <span class="tag warn">picked late</span>' : ''}.
        ${traded.length ? `Result so far: <b class="${cls(dayR)}">${rTxt(dayR)}</b> on ${traded.length} trade${traded.length === 1 ? '' : 's'} (before costs).` : ''}</p>
        <div class="dv-list">${picks.map(p => { const st = (p.status || {}).state || 'WAITING', lab = ID_STATE[st] || ID_STATE.WAITING, f = p.first || [];
          return `<div class="dv-row${st === 'OPEN' ? ' dv-ok' : ''}">
          <div class="dv-top"><b class="dv-name">${esc(p.symbol)}</b><span class="tag ${lab[1]}">${lab[0]}</span></div>
          ${p.side ? `<div class="dv-line">${p.side === 'BUY' ? 'Buy above' : 'Sell (short) below'} <b class="n">${inr(p.level)}</b> · stop <b class="n">${inr(p.stop)}</b> <span class="meta">(risk ${num(p.riskPct) !== null ? num(p.riskPct).toFixed(1) + '%' : '—'})</span></div>` : ''}
          ${idSector(p)}
          <div class="dv-line">${idStatus(p)}</div>
          <div class="dv-sub">First 5 minutes: ${num(p.share) !== null ? (num(p.share) * 100).toFixed(0) + "% of a normal day's volume" : '—'} · ${f.length ? `open ${inr(f[0])}, high ${inr(f[1])}, low ${inr(f[2])}, close ${inr(f[3])}` : ''}</div></div>`; }).join('')}</div>
        <p class="meta">Paper only (no phone alert for now). Tracked from 5-minute candles with the backtest's rules; results are before costs (about 0.15% a round trip).</p></section>`;
    } else {
      todayCard = `<section class="card dv-now"><h3>Stocks in play</h3><p>${t && t.error && isToday ? esc(t.error) : "Today's 3 stocks appear here at 9:20 on trading days, with the buy-above / sell-below level and the stop. Paper only for now: no phone alert."}</p></section>`;
    }
    const how = `<section class="card"><h3>How to trade it</h3><ol class="steps">
      <li>At 9:20 take the 3 stocks above: F&amp;O stocks whose first 5-minute candle traded the biggest share of a normal day's volume.</li>
      <li>Green first candle: a buy stop-loss order just above its high. Red: a sell (short) stop-loss order just below its low. No colour: no trade.</li>
      <li>Stop-loss: the other end of the first candle. Do not tighten it; tight stops lost in the test.</li>
      <li>Quantity: the same rupee risk on every trade, divided by (entry - stop). A wide candle means fewer shares, not a skip.</li>
      <li>Half that quantity when the stock's sector is moving against the trade at 9:20 (shown on each stock). Same way or flat: full size. Ignore NIFTY's mood; it made no difference.</li>
      <li>Not filled by 10:15? Cancel it. One trade per stock a day; never chase.</li>
      <li>No target: exit yourself at 3:10-3:15 (before the broker's auto square-off and your 3:15 PEAD buys).</li>
      <li>Take every signal; do not pick by feel. About ${bt.redDaysPct}% of days are red and 6-8 red days in a row happen.</li></ol></section>`;
    const rows = rec && rec.rows ? rec.rows.slice().reverse() : [];
    const record = `<section class="card"><h3>Paper record</h3>${rec && rec.trades ? `<p>Since ${dt(rec.since)}: <b>${rec.trades}</b> trade${rec.trades === 1 ? '' : 's'} over ${rec.days} day${rec.days === 1 ? '' : 's'}, ${rec.wins} won (${(rec.wins / rec.trades * 100).toFixed(0)}%), total <b class="${cls(rec.totalR)}">${rTxt(rec.totalR)}</b> at the rule's size (half-size trades count half), ${rTxt(rec.avgR)} a trade, before costs.</p>` : '<p class="meta">Starts with the first day the live job closes (after 3:15).</p>'}
      ${rows.length ? `<div class="dv-list">${rows.map(r => `<div class="dv-row"><div class="dv-top"><b class="dv-name">${esc(r.symbol)}</b><span class="meta">${dt(r.date)}</span>
        <span class="dv-px n ${cls(r.r)}">${['STOPPED', 'CLOSED'].includes(r.state) ? `${rTxt(r.r)} <small>${pct(r.pnlPct, 2)}</small>` : esc((ID_STATE[r.state] || ['—'])[0])}</span></div>
        <div class="dv-sub">${r.side ? (r.side === 'BUY' ? 'Buy above ' : 'Short below ') + inr(r.level) + ' · stop ' + inr(r.stop) : 'No trade'}${r.state === 'STOPPED' ? ' · stopped' : r.state === 'CLOSED' ? ' · out at 3:15' : ''}${r.size === 'HALF' ? ' · half size (sector against)' : ''}</div></div>`).join('')}</div>` : ''}</section>`;
    const test = `<details class="td"><summary>The backtest behind it</summary><p class="note">${esc(bt.period)}, ${bt.stocks} F&amp;O stocks, 5-minute candles, these exact rules: ${bt.trades} trades, ${bt.winPct}% won, ${rTxt(bt.avgR)} a trade (${pct(bt.avgPct, 2)} of the position) after ${bt.costPct}% costs, profit factor ${bt.pf}, ${esc(bt.monthsUp)} months up, worst dip ${bt.maxDdR}R; the first and second halves of the year were the same. Shorts did better than buys, and it worked on result days and normal days. Risking ₹1,000 a trade, that year made about ₹97,000 with a worst dip of about ₹12,000 (one year of data; not a promise).</p>
      <p class="note">What lost money in the same test: EMA crossovers (9/21, 10/20, 20/50 on 5, 10 and 15-minute charts), VWAP pullbacks, the plain opening range breakout on all stocks, yesterday's high / low break, gap fades, "first 30 minutes predicts the last hour", and NIFTY / BANK NIFTY breakouts. Adding VWAP, EMA, NIFTY-direction or daily-trend filters did not help. NIFTY's mood at 9:20 (gap, first candle, direction, breadth, trend, BANK NIFTY) made no difference: its 9:20 direction matched the rest of its day on only 54% of days.</p>
      <p class="note">The sector did matter: with the stock's sector moving the same way at 9:20, ${bt.sectorSame ? bt.sectorSame.trades : 277} trades won ${bt.sectorSame ? bt.sectorSame.winPct : 58}% (${rTxt(bt.sectorSame ? bt.sectorSame.avgR : 0.24)} a trade); sector flat ${rTxt(bt.sectorFlat ? bt.sectorFlat.avgR : 0.26)}; sector against ${bt.sectorAgainst ? bt.sectorAgainst.trades : 161} trades won ${bt.sectorAgainst ? bt.sectorAgainst.winPct : 49}% (${rTxt(bt.sectorAgainst ? bt.sectorAgainst.avgR : 0.07)}). Shorts with the sector also down did best (${bt.shortsSectorDown ? bt.shortsSectorDown.winPct : 71}% won). Half size when the sector is against: ${rTxt(bt.halfAgainst ? bt.halfAgainst.totalR : 91.8)} for the year with a worst dip of ${bt.halfAgainst ? bt.halfAgainst.maxDdR : 10.1}R (full size always: ${rTxt(bt.fullSize ? bt.fullSize.totalR : 97.2)}, ${bt.fullSize ? bt.fullSize.maxDdR : 11.8}R). The sector evidence is weaker than the main rule's, so it only halves the size; it never skips a trade.</p>
      <p class="note">What a big mover looks like at 9:30 (heavy opening volume, a big gap, a volatile stock) tells you it will move, not which way: that is why the first candle's breakout decides the side.</p></details>`;
    return todayCard + how + record + test;
  }
  function viewTrades() {
    const list = S.data.positions || [];
    if (!list.length) return disciplineBlock() + skillBlock() + decisionJournal() + journalBlock() + closedBlock() + reviewBlock() + `<div class="empty">No open trades. Tell Claude when you buy, and the trade is tracked here against the screener's plan.</div>`;
    const [seg, segBar] = segs('trades', [['open', 'Open trades', list.length], ['risk', 'Risk'], ['journal', 'Journal'], ['review', 'Feb review']], 'open');
    if (seg === 'review') return segBar + reviewBlock();
    if (seg === 'risk') return segBar + riskLine(list) + tradesRisk(list) + heatBlock(list) + slipLine(list) + globalBlock();
    if (seg === 'journal') return segBar + disciplineBlock() + skillBlock() + decisionJournal() + journalBlock() + moneyBlock() + closedBlock();
    return segBar + hint(`Your open trades, checked every hour against the screener's plan: stop 1% under the result-day low until a close at +1R, then the stop moves to cost. After that, half is sold on a close below the 10 EMA and the rest on a close below the 20 EMA. From a close at +3R the trail widens: half below the 20 EMA, the rest below the 50 EMA (owner, 5 Dec: lets big winners run). Darvas trades: half at +2R, and the rest trails the 10 EMA once a close reaches +0.5R. Off-rule trades follow the exit you set when you bought. Everything is judged on daily closing prices. Quantity stays on this device only.`, 'How your exits work') + `
      ${blotter(list)}<div class="grid">${byUrgency(list).map(p => {
        const st = POS[p.status] || [p.status, ''];
        let qty = null; try { qty = num(localStorage.getItem('qty:' + p.symbol)); } catch (e) { /* storage blocked */ }
        const money = v => v === null ? '—' : `${v >= 0 ? '+' : '−'}₹${Math.abs(Math.round(v)).toLocaleString('en-IN')}`;
        const pnl = qty && num(p.last) !== null ? (p.last - costOf(p)) * qty : null;
        const atRisk = qty && num(p.swingStop) !== null ? (p.swingStop - costOf(p)) * qty : null;
        const lv = (l, v, k = '') => `<div class="lv ${k}"><span>${l}</span><b>${v}</b></div>`;
        // 2.9.157 (owner, 16 Dec: "Build all 7"): the card leads with what you act on (the rule now, stop, price, R);
        // chart, chips, RS history, range, levels, broker average and quantity sit behind "Details"
        const a = tradeAction(p), k = 'tcard:' + p.symbol, op = S.open.has(k), sn = stopNow(p);
        return `<article class="card tcard" id="t-${esc(p.symbol)}"><div class="head"><div><h2 class="sym">${esc(p.symbol)}${p.strategy === 'DARVAS' ? ' <span class="tag">Darvas</span>' : isOffRule(p) ? ' <span class="tag warn">Off-rule</span>' : p.entryKind === 'NEWLIST' ? ' <span class="tag">New listing</span>' : ''}</h2><div class="co">Bought ${dt(p.entryDate)} at ${inr(p.entryPrice)}${num(p.avgPrice) !== null && num(p.avgPrice) !== num(p.entryPrice) ? ` · your average ${inr(p.avgPrice)} (the % uses it; R uses the entry)` : ''}</div></div>
          <div class="score"><div class="v ${cls(p.pnlPct)}">${pct(p.pnlPct)}</div><div class="l">${num(p.rNow) !== null ? num(p.rNow).toFixed(2) + 'R' : ''}</div></div></div>
          <p class="t-act"><b class="act ${/^Hold/.test(a[0]) ? '' : a[1]}">${esc(a[0])}</b> <span class="meta">${a[2]}</span>${provTag(p, a)}</p>
          <div class="t-key">${lv('Stop now', inr(sn))}${lv(p.live ? 'Price (live)' : 'Price (close)', inr(p.last))}${lv('R now', num(p.rNow) !== null ? (num(p.rNow) >= 0 ? '+' : '') + num(p.rNow).toFixed(2) + 'R' : '—')}${num(p.last) !== null && sn !== null && num(p.last) > 0 ? lv('To stop', `${((num(p.last) - sn) / num(p.last) * 100).toFixed(1)}%`) : ''}</div>
          ${survLine(p.surveillance)}${nextResultLine(p.nextResult)}${freshNote(p.notes) ? noteBlock(p.notes) : ''}
          <button type="button" class="more-btn" data-act="tog" data-k="${esc(k)}" aria-expanded="${op}">${op ? '▾ Hide details' : '▸ Details: chart, levels, chips, quantity'}</button>
          ${op ? `<div class="t-more">
          <div class="tags"><span class="tag ${st[1]}">${esc(st[0])}</span>${p.timeStop ? `<span class="tag watch" title="Advisory: ${p.sessionsHeld} sessions without reaching +1R. Not a sell signal.">Time stop: ${p.sessionsHeld} sessions</span>` : (num(p.sessionsHeld) !== null ? `<span class="tag">${p.sessionsHeld} session${num(p.sessionsHeld) === 1 ? '' : 's'} held</span>` : '')}${num(p.avgPrice) !== null && num(p.avgPrice) !== num(p.entryPrice) ? `<span class="tag">Your broker average ${inr(p.avgPrice)}</span>` : ''}</div>
          <div class="meta">${priceState(!!p.live, p.at)} ${inr(p.last)}${p.live && num(p.lastClose) !== null ? ` · prev close ${inr(p.lastClose)} · <span class="${cls(dayPct(p.last, p.lastClose))}">day ${pct(dayPct(p.last, p.lastClose))}</span>` : ''}</div>
          <p class="plan-why">${esc(planNote(p))}</p>${(p.partialExits || []).map(x => `<p class="note"><b>Sold ${num(x.fraction) !== null ? Math.round(num(x.fraction) * 100) + '%' : 'part'}</b> on ${dt(x.date)} at ${inr(x.price)}.</p>`).join('')}
          ${rBar(p)}${tradeChart(p)}${(it => it ? trendBlock(it) : '')(chartItem(p.symbol))}<div class="levels">${tradeLevels(p, lv)}</div>

          <p class="qty">Risk at entry ${num(p.riskPct) !== null ? num(p.riskPct).toFixed(1) + '%' : '—'} (${inr(p.riskPerShare)} a share).${p.strategy !== 'DARVAS' && num(p.resultDayLow) !== null ? ` Result-day low ${inr(p.resultDayLow)}.` : ''} 10 EMA ${inr(p.ema10)}, 20 EMA ${inr(p.ema20)}${num(p.ema50) !== null ? `, 50 EMA ${inr(p.ema50)}` : ''}.</p>${stageLine(p.stage)}
          <div class="sizing"><label>Quantity <input type="number" min="0" step="1" inputmode="numeric" class="pos-qty" data-sym="${esc(p.symbol)}" value="${qty ?? ''}"></label>
            ${qty ? `<span class="meta">P&amp;L ${money(pnl)} · at the stop ${money(atRisk)}</span>` : '<span class="meta">enter quantity for rupee P&amp;L</span>'}</div>
          <details class="more"><summary>Setup, strength and filings</summary>${p.notes && !freshNote(p.notes) ? noteBlock(p.notes, 'Older news read') : ''}${p.setup ? `<p class="note">${esc(p.setup)}</p>` : ''}${p.rsSector ? rsLine(null, p.rsSector) : ''}${p.sectorFavour && p.sectorFavour.status !== 'NOT_ENOUGH' ? `<p class="meta"><b>Sector:</b> ${esc(p.sectorFavour.sector)} ${favTag(p.sectorFavour)} ${esc(p.sectorFavour.note)}</p>` : ''}${handsStrip(p.hands)}${rsiBlock(p.watch && p.watch.rsi)}${watchBlock(p.watch)}</details></div>` : ''}</article>`;
      }).join('')}</div>
      <details class="td qtx"><summary>Move quantities to another device</summary>
        <p class="meta">Quantities stay in this browser only (the repo is public). Copy them here and paste them on your other phone or laptop.</p>
        <button type="button" data-act="qty-copy">Copy my quantities</button>
        <p><input id="qty-in" class="n" placeholder="HCLTECH=114;GROWW=750" autocomplete="off"> <button type="button" data-act="qty-apply">Apply</button></p>
        <p class="meta" id="qty-msg"></p></details>`;
  }
  // 2.9.115 (owner, 7 Dec: "total risk on My trades"): what is lost if every stop hits, at a glance. The stop each trade
  // has now: Darvas = its trail (or stop); PEAD before +1R = the stop; after +1R = the last line (the rest: cost or the
  // 20 EMA). Rupees need the quantity saved on this device; the R total works without it.
  // 2.9.125 (owner, 9 Dec: "fill vs signal price ... so your slippage data is visible from day one"): the signal is the
  // price the rule saw (the Telegram tap's live price, the buy board's 3:15 price that day, or a PEAD trigger hit that
  // day); the fill is the recorded entry. Positive = paid more than the signal. Display only.
  function signalOf(p) {
    const s0 = num(p.signalPrice); if (s0) return [s0, 'signal'];
    const bl = (((S.data.boardLog || {}).rows) || []).find(r => r.symbol === p.symbol && r.date === p.entryDate);
    if (bl && num(bl.entry)) return [num(bl.entry), 'board ' + (bl.at || '')];
    const it = (S.data.items || []).find(x => x.symbol === p.symbol), pl = it && P(it).plan;
    if (pl && pl.triggeredOn === p.entryDate && num(pl.entry)) return [num(pl.entry), 'trigger'];
    return null;
  }
  const slip = p => { const s = signalOf(p), f = num(p.entryPrice); return s && f ? { pct: (f / s[0] - 1) * 100, sig: s[0], src: s[1] } : null; };
  function slipLine(list) {
    const xs = list.map(p => { const x = slip(p); return x && { ...x, sym: p.symbol, fill: num(p.entryPrice) }; }).filter(Boolean);
    if (!xs.length) return '<p class="meta">Fill vs signal: no trade has a signal price yet. Buys recorded with the Telegram "I bought" button (then /fill with your price) show it from now on.</p>';
    const avg = xs.reduce((a, x) => a + x.pct, 0) / xs.length;
    return `<p class="meta">Fill vs signal: <b class="${avg > 0.3 ? 'down' : ''}">${avg >= 0 ? '+' : ''}${avg.toFixed(2)}%</b> on average over ${xs.length} trade${xs.length === 1 ? '' : 's'} (positive = paid more than the signal). The backtest assumes about 0.3% a side.<br>${xs.map(x => `${esc(x.sym)} ${inr(x.fill)} vs ${inr(x.sig)} (${x.pct >= 0 ? '+' : ''}${x.pct.toFixed(2)}%, ${esc(x.src)})`).join(' · ')}</p>`;
  }
  const qtyOf = sym => { try { return num(localStorage.getItem('qty:' + sym)); } catch (e) { return null; } };
  const stopNow = p => p.strategy === 'DARVAS' ? (num(p.trailStop) ?? num(p.swingStop) ?? num(p.initialStop))
    : ownExit(p) ? num(p.initialStop) : p.oneRHit ? (num(p.restStop) ?? num(p.entryPrice)) : (num(p.swingStop) ?? num(p.initialStop));
  function isOffRule(p) { return p.strategy !== 'DARVAS' && (p.offRule === true || /\boff[- ]rule\b/i.test(String(p.setup || ''))); }   // 2.9.149: own exit plan, not the PEAD lines
  // 2.9.183: an off-rule buy recorded with the PEAD exit keeps the PEAD lines (INTEGRIS showed "half below the 10 EMA" with its stop at 555.56)
  function ownExit(p) { return isOffRule(p) && !/\bexit: PEAD exit\b/i.test(String(p.setup || '')); }
  const costOf = p => num(p.avgPrice) ?? num(p.entryPrice);   // 2.9.145 broker average after adds; R stays on entryPrice
  function riskNow(list) {
    const o = { lose: 0, end: 0, used: 0, n: 0, rAt: 0, rEnd: 0, rN: 0, missing: [] };
    for (const p of list) {
      const s = stopNow(p), l = num(p.last), e = num(p.entryPrice), s0 = num(p.initialStop), q = qtyOf(p.symbol), c = costOf(p);
      if (s !== null && l !== null && e !== null && s0 !== null && e > s0) { o.rAt += Math.max(0, l - s) / (e - s0) * leftFrac(p); o.rEnd += (s - e) / (e - s0) * leftFrac(p); o.rN += 1; }   // 2.9.157: only the part still held; 2.9.163: and where that leaves you vs the buy prices
      if (!q) { o.missing.push(p.symbol); continue; }
      if (s === null || l === null || e === null) continue;
      o.n += 1; o.used += q * l; o.lose += Math.max(0, l - s) * q; o.end += (s - c) * q;
    }
    return o;
  }
  // 2.9.157: share of the position still held after part sells (partialExits fractions; 1 when none)
  const leftFrac = p => Math.max(0, 1 - (p.partialExits || []).reduce((a, x) => a + (num(x.fraction) ?? 0), 0));
  const rupee = v => `${v < 0 ? '−' : ''}₹${Math.abs(Math.round(v)).toLocaleString('en-IN')}`;
  // 2.9.157 (owner, 16 Dec: "Build all 7"): one open-risk number at the top of every tab: what you would give back from
  // the latest prices if every trade's stop now were hit. R = each trade's own buy risk (entry to first stop), counting
  // only the part still held; rupees and % of capital only when every trade has a quantity typed on this device.
  function openRiskPill() {
    const pos = (S.data || {}).positions || [];
    if (!pos.length) return '';
    const o = riskNow(pos), cap = num(store.get('cap', 1000000)), all = !o.missing.length && o.n === pos.length;
    if (!o.rN) return '';
    const at = pos.some(p => p.live) && S.data.liveAt ? `live prices ${new Date(S.data.liveAt).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata' })}` : 'the last close';
    // 2.9.163 (owner, 19 Dec review): "Open risk 3.5R" read as a 3.5R loss; it is what the stops give back from the last
    // price. A trade whose stop is above its entry still ends in profit, so the net against the buy prices is shown too.
    const net = o.rEnd;
    // 2.9.173 (owner, 26 Dec: "make things very much to the point"): one figure first, the result against the buy
    // prices; what the stops give back from the last price is the small print
    return `<span class="or-l">If every stop hits:</span> <b class="n ${net >= 0 ? 'up' : 'down'}">${net >= 0 ? '+' : '−'}${Math.abs(net).toFixed(1)}R</b> <span class="or-l">on your buys</span>${all ? ` · <b class="n down">${rupee(-o.lose)}</b>${cap ? ` (${(o.lose / cap * 100).toFixed(1)}% of capital)` : ''}` : ''} <small class="or-s" title="${o.rN} trade${o.rN === 1 ? '' : 's'}${all ? '' : '; add quantities on My trades for rupees'}">(gives back ${o.rAt.toFixed(1)}R from ${at})</small>${(w => w.lim !== null && w.pct !== null ? ` · <span class="tag ${w.pct > w.lim ? 'bad' : 'good'}">${w.exact ? '' : '≈'}${w.pct.toFixed(1)}% vs your ${w.lim}% limit</span>` : '')(worstCase(o))}`;
  }
  function riskLine(list, short) {
    if (!list.length) return '';
    const o = riskNow(list), cap = num(store.get('cap', 1000000)), of = v => cap ? ` (${(v / cap * 100).toFixed(1)}% of capital)` : '';
    if (short) return o.n ? `<p class="meta risk-now">If every stop hits: <b class="down">−${rupee(o.lose).replace('−', '')}</b> from today's prices${of(o.lose)}${o.missing.length ? `; ${o.missing.length} without a quantity` : ''}.</p>`
      : o.rN ? `<p class="meta risk-now">If every stop hits: gives back <b>${o.rAt.toFixed(1)}R</b> from the latest prices, which leaves you <b class="${o.rEnd >= 0 ? 'up' : 'down'}">${o.rEnd >= 0 ? '+' : '−'}${Math.abs(o.rEnd).toFixed(1)}R</b> against your buy prices. Add quantities in My trades for rupees.</p>` : '';
    return `<section class="card risk-card"><h3>If every stop hits</h3>${enoughBlock(o)}
      ${o.n ? `<div class="risk-big"><div><span>You lose from today's prices</span><b class="down n">${o.lose ? '−' + rupee(o.lose).replace('−', '') : '₹0'}</b><span class="meta">${cap ? (o.lose / cap * 100).toFixed(1) + '% of capital' : ''}</span></div>
        <div><span>Against your buy prices that ends at</span><b class="n ${o.end >= 0 ? 'up' : 'down'}">${o.end >= 0 ? '+' : ''}${rupee(o.end)}</b><span class="meta">${o.end >= 0 ? 'profit locked by the stops' : 'loss'}</span></div></div>` : ''}
      <p class="meta">${o.rN ? `In R: gives back ${o.rAt.toFixed(1)}R from the latest prices over ${o.rN} trade${o.rN === 1 ? '' : 's'}, ending at ${o.rEnd >= 0 ? '+' : '−'}${Math.abs(o.rEnd).toFixed(1)}R against your buy prices (1R = the risk each trade was bought with). ` : ''}Each trade's stop now: Darvas = its trail; PEAD = the stop, or after +1R the last line (cost or the 20 EMA).${o.missing.length ? ` No quantity yet for ${esc(o.missing.join(', '))}: type it in the trade's card below (kept on this device only).` : ''}${o.n ? ` Money in the trades: ${rupee(o.used)}${of(o.used)}.` : ''}</p></section>`;
  }
  // 2.9.19: total rupee risk to the current stops over the trades with a quantity entered.
  // 2.9.115: the cap is per trade (sizing holds each buy to pcap % of capital, the 8-year one-account test 18%); the old
  // bar compared ALL trades with one trade's cap and said "no new PEAD trades" at 2-3 normal trades. Now it names a
  // trade that has grown above the cap.
  function tradesRisk(list) {
    const cap = num(store.get('cap', 1000000)), capPct = num(store.get('pcap', 15)) ?? 15;
    if (!cap) return '';
    const big = list.map(p => ({ p, q: qtyOf(p.symbol) })).filter(x => x.q && num(x.p.last) !== null && x.q * num(x.p.last) > cap * capPct / 100)
      .map(x => `${esc(x.p.symbol)} ${(x.q * num(x.p.last) / cap * 100).toFixed(0)}%`);
    return big.length ? `<p class="note warn-t">Above ${capPct}% of capital in one trade: ${big.join(', ')}. Sizing holds a new buy to ${capPct}% (set with the ⚙ button); a trade can grow past it as the price rises.</p>` : '';
  }
  // 2.9.15: filings, deals, selling pressure, global peers and headlines for
  // open trades. Display only; the exit rules above do not read any of it.
  const href = u => /^https?:\/\//i.test(String(u || '')) ? esc(u) : null;
  const ext = (u, label) => href(u) ? `<a href="${href(u)}" target="_blank" rel="noopener">${label}</a>` : label;
  const KIND = { ORDER: 'Order', DEAL: 'Deal', INSIDER: 'Insider / SAST', PLEDGE: 'Pledge', RATING: 'Rating', LEGAL: 'Legal / tax',
    MGMT: 'Management', CORP: 'Corporate', RESULT: 'Results / call', OTHER: 'Filing',
    CORRECTION: 'Correction', QUERY: 'Exchange query' };   // 2.9.19
  const PRESS = { HEAVY_SELLING: ['Heavy selling', 'bad'], SELLING: ['Selling pressure', 'watch'], NEUTRAL: ['No unusual pressure', ''],
    ACCUMULATION: ['Accumulation', 'go'] };
  const when = v => { const d = new Date(v); return Number.isNaN(+d) ? '' : d.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }); };
  const moveCell = r => `<span class="${cls(r.chg1dPct)}">${pct(r.chg1dPct)}</span> <span class="meta">5D ${pct(r.chg5dPct)}</span>`;
  const headlines = (list, empty) => list && list.length ? `<ul class="wl">${list.map(n => `<li>${ext(n.url, esc(n.title))} <span class="meta">${esc(n.publisher || '')}${n.at ? ' · ' + when(n.at) : ''}</span></li>`).join('')}</ul>` : `<p class="meta">${empty}</p>`;
  function watchBlock(w) {
    if (!w) return '';
    const pr = w.pressure, pl = pr ? (PRESS[pr.label] || [pr.label, '']) : null;
    const fl = (w.flags || []).length;
    const filings = (w.filings || []).length ? `<ul class="wl">${w.filings.map(f => `<li><span class="tag ${f.tone === 'neg' ? 'bad' : f.tone === 'pos' ? 'go' : f.tone === 'warn' ? 'warn' : ''}">${esc(KIND[f.kind] || f.kind)}</span> ${ext(f.url, esc(f.text))} <span class="meta">${when(f.at)}</span></li>`).join('')}</ul>`
      : `<p class="meta">${w.filingsAt ? 'No filings in the last 30 days besides routine ones.' : 'Not checked yet.'}</p>`;
    const deals = (w.deals || []).length ? `<ul class="wl">${w.deals.map(d => `<li><span class="tag ${d.side === 'SELL' || d.kind === 'SHORT' ? 'bad' : 'go'}">${d.kind === 'SHORT' ? 'Short sale' : esc(d.kind.charAt(0) + d.kind.slice(1).toLowerCase()) + ' ' + esc((d.side || '').toLowerCase())}</span> ${dt(d.date)} · ${num(d.qty) !== null ? num(d.qty).toLocaleString('en-IN') + ' shares' : ''}${num(d.price) !== null ? ' @ ' + inr(d.price) : ''}${d.client ? ' · ' + esc(d.client) : ''}</li>`).join('')}</ul>`
      : '<p class="meta">No bulk, block or short-selling reports in the last 10 days.</p>';
    const peers = (w.peers || []).length ? `<div class="wpeers">${w.peers.map(r => `<div><span>${esc(r.name)}</span><b>${moveCell(r)}</b></div>`).join('')}</div>` : `<p class="meta">${w.peerGroup ? 'Peer prices load with the next global-markets refresh (about every 2 hours).' : 'No global peer list for this sector.'}</p>`;
    return `<details class="tvd watch"${fl ? ' open' : ''}><summary>News &amp; pressure${fl ? ` <span class="tag watch">${fl} to note</span>` : ''}</summary>
      ${fl ? `<p class="wflags">${w.flags.map(esc).join(' · ')}</p>` : ''}
      <h4>Selling pressure</h4>${pr ? `<p><span class="tag ${pl[1]}">${esc(pl[0])}</span> <span class="meta">${pr.distributionDays} distribution / ${pr.accumulationDays} accumulation days in ${pr.sessions} sessions · up/down volume ${num(pr.upDownVolume) !== null ? num(pr.upDownVolume).toFixed(2) : '—'}${num(pr.lastCloseInRangePct) !== null ? ` · last close at ${Math.round(pr.lastCloseInRangePct)}% of the day's range` : ''}${num(w.deliveryPct) !== null ? ` · delivery ${num(w.deliveryPct).toFixed(1)}%` : ''}</span></p>` : '<p class="meta">—</p>'}
      ${deals}
      <h4>Exchange filings</h4>${filings}
      <h4>Global peers (last session)${w.peerGroup ? ` <span class="meta">${esc(w.peerGroup)}</span>` : ''}</h4>${peers}
      <h4>Headlines</h4>${headlines(w.news, w.newsAt ? 'No recent headlines found.' : 'Not checked yet.')}
      ${(w.sectorNews || []).length ? `<h4>Sector &amp; policy</h4>${headlines(w.sectorNews, '')}` : ''}
      <p class="meta">Filings and deals: NSE/BSE. Prices and headlines: Yahoo Finance (headlines are unverified; open the source). Filing labels are keyword-based. Not used by the entry or exit rules.</p></details>`;
  }
  // 2.9.18: Claude's evening read: what the news says and what it means for the stock.
  const IMPACT = { POSITIVE: ['Positive for the stock', 'go'], NEGATIVE: ['Negative for the stock', 'bad'],
    MIXED: ['Mixed', 'watch'], NEUTRAL: ['No real impact', ''] };
  // 2.9.154 (owner, 15 Dec: "Build both"): on My trades a news read older than the last trading session folds into the
  // card's details ("Older news read"), so a stale "next event" is not read as today's news.
  function freshNote(n) {
    if (!n || !n.date) return !!n;
    const d = new Date(Date.now() + 330 * 60000); d.setUTCHours(0, 0, 0, 0);
    do { d.setUTCDate(d.getUTCDate() - 1); } while (!sessionDay(d.toISOString().slice(0, 10)));
    return String(n.date).slice(0, 10) >= d.toISOString().slice(0, 10);
  }
  function noteBlock(n, title = "News read") {
    if (!n) return '';
    let im = IMPACT[n.impact] || IMPACT.NEUTRAL;
    if (title === 'Market read' && (n.impact === 'POSITIVE' || n.impact === 'NEGATIVE')) im = [n.impact === 'POSITIVE' ? 'Positive for the market' : 'Negative for the market', im[1]];   // 2.9.94
    const stale = n.date && !freshNote(n);   // 2.9.163: Friday's read is current on a weekend (it said "from an earlier day")
    return `<div class="tnote"><div class="tnote-h"><b>${esc(title)}</b> <span class="tag ${im[1]}">${esc(im[0])}</span> <span class="meta">${dt(n.date)}${stale ? ' · from an earlier day; refreshed each trading morning and evening' : ''}</span></div>
      <p>${esc(n.summary)}</p>
      ${(n.points || []).length ? `<ul class="wl">${n.points.map(x => `<li>${esc(x.text)}${x.source || x.url ? ` <span class="meta">${ext(x.url, esc(x.source || 'source'))}</span>` : ''}</li>`).join('')}</ul>` : ''}
      ${n.watch ? `<p class="meta"><b>Watch:</b> ${esc(n.watch)}</p>` : ''}
      ${title === 'Market read' ? `<p class="meta">Prices in this read are as reported during the ${dt(n.date)} session; the strip at the top shows each market's latest close, so oil or US numbers can differ.</p>` : ''}
      <p class="meta">Written by Claude from exchange filings and news; check the sources before acting.</p></div>`;
  }
  // 2.9.28: RSI(14) on the weekly and monthly charts; bearish divergence = price
  // higher high with RSI lower high (momentum fading).
  function rsiBlock(r) {
    if (!r || (!r.weekly && !r.monthly)) return '';
    const DIV = { BEARISH: ['Bearish divergence', 'bad'], BULLISH: ['Bullish divergence', 'go'] };
    const one = (label, x) => {
      if (!x) return `<li><b>${label}:</b> <span class="meta">not available</span></li>`;
      if (x.rsi === null || x.rsi === undefined) return `<li><b>${label}:</b> <span class="meta">${esc(x.note || 'not enough history')}</span></li>`;
      const d = DIV[x.divergence];
      return `<li><b>${label} RSI ${num(x.rsi).toFixed(0)}</b> ${d ? `<span class="tag ${d[1]}">${d[0]}</span> ` : ''}<span class="meta">${esc(x.note || '')}</span></li>`;
    };
    const warn = [r.weekly, r.monthly].some(x => x && x.divergence === 'BEARISH');
    return `<div class="td rsib"><div class="td-h"><b>Momentum check</b> <span class="meta">RSI 14${r.source ? ' · ' + esc(r.source) : ''}</span></div>
      <ul class="wl">${one('Weekly', r.weekly)}${one('Monthly', r.monthly)}</ul>
      ${warn ? '<p class="meta"><b>What it means:</b> the trend is still up but each push is weaker. It is a warning, not an exit signal: keep the stop, do not add, and take it seriously if the price also loses the 20 EMA.</p>' : ''}</div>`;
  }
  // 2.9.28: closed trades (R and % from positions.json; rupees only from quantities on this device).
  // 2.9.61: trade journal (stats and the habits that cost money) and portfolio heat.
  function journalBlock() {
    const J = S.data.journal; if (!J || !J.stats) return '';
    const s = J.stats, r = v => num(v) === null ? '—' : `${num(v) > 0 ? '+' : ''}${num(v).toFixed(2)}R`;
    const qty = sym => { try { return num(localStorage.getItem('qty:' + sym)); } catch (e) { return null; } };
    const tiles = [['Trades closed', s.trades], ['Win rate', num(s.winRate) !== null ? Math.round(s.winRate) + '%' : '—'], ['Avg win', r(s.avgWinR)],
      ['Avg loss', r(s.avgLossR)], ['Per trade (expectancy)', r(s.expectancyR)], ['Profit factor', num(s.profitFactor) !== null ? num(s.profitFactor).toFixed(2) : '—']];
    const bySt = J.byStrategy || {};
    const stratTable = Object.keys(bySt).length > 1 || Object.keys(bySt).some(k => k !== 'PEAD') ? `<h4>By strategy</h4><div class="tscroll"><table class="sectbl"><thead><tr><th>Strategy</th><th class="r">Trades</th><th class="r">Win rate</th><th class="r">Per trade</th><th class="r">Total</th><th class="r">Days held</th></tr></thead><tbody>
      ${Object.entries(bySt).map(([k, v]) => `<tr><td>${k === 'DARVAS' ? 'Darvas (10 EMA)' : 'PEAD exit (results, new listings, off-rule)'}</td><td class="r n">${v.trades}</td><td class="r n">${num(v.winRate) !== null ? Math.round(v.winRate) + '%' : '—'}</td><td class="r n ${cls(v.expectancyR)}">${r(v.expectancyR)}</td><td class="r n ${cls(v.totalR)}">${r(v.totalR)}</td><td class="r n">${num(v.avgDays) ?? '—'}</td></tr>`).join('')}
      </tbody></table></div>` : '';
    const rows = (J.mistakes || []).map(m => {
      const q = qty(m.symbol), rs = num(m.riskPerShare), rupees = q && rs && num(m.costR) !== null ? num(m.costR) * rs * q : null;
      const cost = num(m.costR) === null ? '<span class="meta">not measurable</span>'
        : `<b class="${num(m.costR) > 0 ? 'down' : 'up'}">${num(m.costR) > 0 ? 'cost ' : 'saved '}${Math.abs(num(m.costR)).toFixed(2)}R</b>${rupees !== null ? ` <span class="meta">≈ ₹${Math.abs(Math.round(rupees)).toLocaleString('en-IN')}</span>` : ''}`;
      const extra = m.code === 'SOLD_EARLY' && num(m.since) !== null ? ` · ${pct(m.since)} since you sold` : m.code === 'HELD_AFTER_SIGNAL' && m.since ? ` · signal ${dt(m.since)}${m.open ? ', still held' : ''}` : '';
      return `<tr><td><b>${esc(m.symbol)}</b>${m.open ? ' <span class="tag">open</span>' : ''}</td><td>${esc(m.label)}<div class="meta">${extra.replace(/^ · /, '')}</div></td><td class="r">${cost}</td></tr>`;
    }).join('');
    const costR = (J.mistakes || []).reduce((a, m) => a + (num(m.costR) > 0 ? num(m.costR) : 0), 0);
    return `<section class="card gm journal"><h3>Your trading journal</h3>
      <div class="jtiles">${tiles.map(([l, v]) => `<div><span>${l}</span><b class="n">${v}</b></div>`).join('')}</div>
      ${stratTable}
      ${rows ? `<h4>Habits that changed the result <span class="meta">${costR > 0 ? `${costR.toFixed(2)}R cost so far` : ''}</span></h4>
      <div class="tscroll"><table class="sectbl"><thead><tr><th>Trade</th><th>What happened</th><th class="r">Effect</th></tr></thead><tbody>${rows}</tbody></table></div>
      <p class="meta">R = one planned risk (entry minus stop). "Cost" compares with what the rule would have done: an early sale with today's price, an exit below the stop with the stop, a late exit with the close that gave the signal. Rupees use the quantity saved on this device.</p>` : '<p class="meta">No rule breaks recorded. Keep it that way.</p>'}
    </section>`;
  }
  // 2.9.166 (owner, 22 Dec 2026: "All five", from a reading list: Psychology of Money, Thinking Fast and Slow, Thinking
  // in Bets, Market Wizards). Display only: no buy, exit or size rule reads any of this.
  // Decision journal: each closed trade's decision grade (from the record: setup on your rules, bought at 3:15-3:25 pm,
  // exit by the rule; your own grade replaces it) kept apart from its result. Discipline: R split rule vs off-rule and
  // bought before 3:15 vs the rest. Skill or luck: the average R with a 90% range, and plainly when trades are too few.
  const TIMING_TXT = { EARLY: 'Before 3:15', ON_TIME: '3:15-3:25 pm', LATE: 'Next session', UNKNOWN: 'Not recorded' };
  const grp = g => g && g.n ? `<td class="r n">${g.n}</td><td class="r n ${cls(g.avgR)}">${Rv(g.avgR)}</td><td class="r n ${cls(g.totalR)}">${Rv(g.totalR)}</td><td class="r n">${num(g.winRate) !== null ? Math.round(g.winRate) + '%' : '—'}</td>`
    : '<td class="r n">0</td><td class="r n">—</td><td class="r n">—</td><td class="r n">—</td>';
  function disciplineBlock() {
    const D = S.data.discipline; if (!D || !D.split) return '';
    const s = D.split, m = D.matrix || {};
    const restSub = [s.onTime.n ? `${s.onTime.n} at 3:15-3:25` : '', s.late.n ? `${s.late.n} next session` : '', s.unknown.n ? `${s.unknown.n} not recorded` : ''].filter(Boolean).join(', ');
    const gap = (a, b) => a && b && a.n && b.n && num(a.avgR) !== null && num(b.avgR) !== null ? num(b.avgR) - num(a.avgR) : null;
    const eg = gap(s.early, s.notEarly), og = gap(s.offRule, s.rule);
    const lines = [];
    if (eg !== null) lines.push(`Buys before 3:15 average <b class="${cls(s.early.avgR)}">${Rv(s.early.avgR)}</b> against <b class="${cls(s.notEarly.avgR)}">${Rv(s.notEarly.avgR)}</b> for the rest (${eg >= 0 ? `${eg.toFixed(2)}R a trade better to wait` : `${Math.abs(eg).toFixed(2)}R a trade better early, so far`}).`);
    if (og !== null) lines.push(`Off-rule trades average <b class="${cls(s.offRule.avgR)}">${Rv(s.offRule.avgR)}</b> against <b class="${cls(s.rule.avgR)}">${Rv(s.rule.avgR)}</b> for rule trades.`);
    const cell = (n, t, sub, k) => `<div class="dm ${k}"><b class="n">${n || 0}</b><span>${t}</span><small>${sub}</small></div>`;
    return `<section class="card gm disc"><h3>Discipline score <span class="meta">${D.trades} closed trade${D.trades === 1 ? '' : 's'} · updates after each one</span></h3>
      ${lines.length ? `<p class="note">${lines.join(' ')}</p>` : ''}
      <div class="tscroll"><table class="sectbl"><thead><tr><th>Group</th><th class="r">Trades</th><th class="r">Per trade</th><th class="r">Total</th><th class="r">Won</th></tr></thead><tbody>
        <tr><td>Rule setups</td>${grp(s.rule)}</tr><tr><td>Off-rule</td>${grp(s.offRule)}</tr>
        <tr class="sep"><td>Bought before 3:15</td>${grp(s.early)}</tr><tr><td>The rest<div class="meta">${esc(restSub)}</div></td>${grp(s.notEarly)}</tr>
        <tr class="sep"><td>Decision grade A-B</td>${grp(s.gradeAB)}</tr><tr><td>Decision grade C-D</td>${grp(s.gradeCD)}</tr>
      </tbody></table></div>
      <h4>Decision vs result <span class="meta">grade A-B = a good decision</span></h4>
      <div class="dmx">${cell(m.goodWin, 'Good decision, won', 'deserved', 'up')}${cell(m.goodLoss, 'Good decision, lost', 'bad luck, not a mistake', '')}${cell(m.poorWin, 'Slip, still won', 'lucky: don\'t repeat it', 'warn-t')}${cell(m.poorLoss, 'Slip, lost', 'the costly kind', 'down')}</div>
      <p class="meta">${D.timingUnknown ? `When you bought is not recorded for ${D.timingUnknown} trade${D.timingUnknown === 1 ? '' : 's'}, so they sit in "the rest". ` : ''}Few trades: one big winner or loser can swing any group.</p></section>`;
  }
  function skillBlock() {
    const L = ((S.data.discipline || {}).luck) || null; if (!L || !L.all || !L.all.n) return '';
    const a = L.all, ru = L.rule, k = Math.min(100, Math.round(a.n / (a.minTrades || 20) * 100));
    const rng = x => num(x.low) !== null ? `${Rv(x.low)} to ${Rv(x.high)}` : '—';
    const lean = !a.enough || a.verdict === 'UNCLEAR' ? 'warn-t' : a.verdict === 'SKILL' ? 'up' : 'down';
    return `<section class="card gm skill"><h3>Skill or luck?</h3>
      <div class="jtiles"><div><span>Average a trade</span><b class="n ${cls(a.avgR)}">${Rv(a.avgR)}</b></div><div><span>Likely range (90%)</span><b class="n">${rng(a)}</b></div><div><span>Closed trades</span><b class="n">${a.n} of ${a.minTrades}</b></div></div>
      <div class="ebar"><i style="width:${k}%"></i></div>
      <p class="note ${lean}"><b>${esc(a.text)}</b></p>
      ${ru && ru.n && ru.n !== a.n ? `<p class="meta">Rule trades only: ${Rv(ru.avgR)} a trade over ${ru.n}, range ${rng(ru)}.</p>` : ''}
      <p class="meta">The range is where the true average probably lies, given how much your trades vary (spread ${num(a.sd) !== null ? num(a.sd).toFixed(2) + 'R' : '—'}). While it includes zero, a good or bad run can be luck.${num(a.tradesNeeded) ? ` At this spread, about ${a.tradesNeeded} trades would show whether ${Rv(a.avgR)} a trade is real.` : ''}</p></section>`;
  }
  function decisionJournal() {
    const D = S.data.discipline; if (!D || !(D.rows || []).length) return '';
    const tip = r => (r.checks || []).map(c => `${c.ok === null ? '?' : c.ok ? '✓' : '✗'} ${c.check}${c.note ? ': ' + c.note : ''}`).join('\n');
    const gcls = g => g === 'A' ? 'good' : g === 'B' ? '' : g === 'C' ? 'warn' : 'bad';
    const body = D.rows.map(r => `<tr><td><b>${esc(r.symbol)}</b><div class="meta">${dt(r.entryDate)} → ${dt(r.exitDate)}</div></td>
      <td>${r.rule ? 'Rule' : '<span class="tag warn">Off-rule</span>'}<div class="meta">${esc(TIMING_TXT[r.timing] || r.timing)}</div></td>
      <td title="${esc(tip(r))}"><span class="tag ${gcls(r.grade)}">${esc(r.grade)}${r.gradeBy !== 'owner' && !r.timingKnown && r.grade === r.autoGrade ? '?' : ''}</span><div class="meta">${r.gradeBy === 'owner' ? 'your grade' : (r.checks || []).filter(c => c.ok === false).map(c => c.check === 'Exit by the rule' ? (c.note || 'exit') : c.check === 'Setup on your rules' ? 'off-rule' : r.timing === 'LATE' ? 'bought next session' : 'bought early').map(esc).join('; ') || 'no slip found'}</div>${r.gradeNote ? `<div class="meta">${esc(r.gradeNote)}</div>` : ''}</td>
      <td class="r n ${cls(r.r)}">${Rv(r.r)}</td></tr>`).join('');
    return `<section class="card gm"><h3>Decision journal <span class="meta">grade kept apart from the result</span></h3>
      <div class="tscroll"><table class="sectbl"><thead><tr><th>Trade</th><th>Setup · bought</th><th>Decision</th><th class="r">Result</th></tr></thead><tbody>${body}</tbody></table></div>
      <p class="meta">Grade A = no slip found in the record; each slip (off-rule setup, bought outside 3:15-3:25 pm, exit not by the rule) takes it down a step. "?" = the buy time is not recorded. ${D.ownerGraded ? `${D.ownerGraded} graded by you. ` : ''}To grade a trade yourself, tell Claude, for example "grade SEJALLTD B: chased the starter".</p></section>`;
  }
  // 2.9.166 pause check: a short "Is this FOMO?" line before 3:15 pm and when a stock is above its buy zone, with your
  // own record. Display only; the buy rules and alerts are unchanged.
  function pauseNote(why) {
    const s = ((S.data.discipline || {}).split) || {}, e = s.early, r = s.notEarly, o = s.offRule, ru = s.rule;
    const rec = why === 'early' && e && e.n && r && r.n ? ` Your ${e.n} buys before 3:15 averaged <b class="${cls(e.avgR)}">${Rv(e.avgR)}</b>; the rest <b class="${cls(r.avgR)}">${Rv(r.avgR)}</b>.`
      : why === 'above' && o && o.n && ru && ru.n ? ` Your ${o.n} off-rule buys averaged <b class="${cls(o.avgR)}">${Rv(o.avgR)}</b>; rule buys <b class="${cls(ru.avgR)}">${Rv(ru.avgR)}</b>.` : '';
    const what = why === 'early' ? 'It is before 3:15 pm: the close has not confirmed anything yet.' : 'The price is above the buy zone: buying here is chasing.';
    return `<p class="note pause">⏸ <b>Is this FOMO?</b> ${what}${rec} Missing a trade costs nothing; the next setup comes.</p>`;
  }
  // 2.9.166 "enough" limit (Psychology of Money): the most you are willing to lose if every open stop hits, as % of
  // capital. Kept on this device; ENOUGH_DEFAULT is the owner's answer once given (null = not set).
  const ENOUGH_DEFAULT = null;
  const enoughPct = () => { const v = num(store.get('enough', ENOUGH_DEFAULT)); return v && v > 0 ? v : null; };
  function worstCase(o) {
    const cap = num(store.get('cap', 1000000)), rk = num(store.get('risk', 1)) ?? 1, pos = (S.data || {}).positions || [];
    const all = !o.missing.length && o.n === pos.length && o.n > 0;
    const exact = all && cap ? o.lose / cap * 100 : null, est = !all && o.rN ? o.rAt * rk : null;
    return { pct: exact ?? est, exact: exact !== null, lim: enoughPct(), rk };
  }
  function enoughBlock(o) {
    if (!o.rN) return '';
    const w = worstCase(o), lim = w.lim, v = w.pct;
    const head = v === null ? '—' : `${w.exact ? '' : 'about '}−${v.toFixed(1)}%`;
    const state = lim === null ? '<span class="tag">Enough limit not set</span>' : v === null ? '' : v > lim ? `<span class="tag bad">Over your limit of ${lim}%</span>` : `<span class="tag good">Within your limit of ${lim}%</span>`;
    return `<div class="enough"><div class="risk-big"><div><span>Worst case if every stop hits</span><b class="n down">${head}</b><span class="meta">of capital, from the latest prices</span></div>
        <div><span>Your "enough" limit</span><b class="n">${lim === null ? 'Not set' : lim + '%'}</b><span class="meta">the most you accept losing at once</span></div></div>
      <p>${state} ${lim !== null && v !== null && v > lim ? 'The worst case is above the limit you set. It comes down as stops move up or trades close.' : ''}</p>
      <p class="meta">${w.exact ? 'Exact: every open trade has a quantity on this device.' : `Estimate: ${o.rAt.toFixed(1)}R × ${w.rk}% (the risk-per-trade setting); trades sized smaller lose less. Type quantities on the trade cards for the exact figure.`} <label>Enough limit <input type="number" class="n sm enough-in" min="0.1" max="50" step="0.1" value="${lim ?? ''}" placeholder="not set">% of capital</label></p></div>`;
  }
  // 2.9.143 (owner, 13 Dec: "Do all four"): the February review. Display only: nothing here changes a rule, a signal or a size.
  function reviewBlock() {
    const V = S.data.review;
    if (!V) return `<section class="card gm"><h3>February review</h3><p class="meta">The review data appears after the next engine run.</p></section>`;
    const R = Rv, sc = V.scorecard, sl = V.slippage, nm = V.nearMiss, fu = V.followup;
    const setup = { PEAD: 'PEAD waiting entry', PEAD_D2: 'PEAD day 2', PEG: 'Power earnings gap', DARVAS_PB: 'Darvas pullback', DARVAS_4: 'Darvas 4% day', NEWLIST: 'New listing', OFF_RULE: 'Off-rule' };
    let h = '';
    if (sc && (sc.rows || []).length) {
      h += `<section class="card gm"><h3>Live vs backtest <span class="meta">${sc.closed} closed trade${sc.closed === 1 ? '' : 's'}${num(sc.avgR) !== null ? ` · ${R(sc.avgR)} a trade` : ''}</span></h3>
        <div class="tscroll"><table class="sectbl rvtbl"><thead><tr><th>Setup</th><th class="r">Closed</th><th class="r">Live / trade</th><th class="r">Backtest</th></tr></thead><tbody>
        ${sc.rows.map(r => `<tr><td>${esc(r.label)}${r.open ? `<div class="meta">${r.open} open${num(r.openR) !== null ? ` · <span class="${cls(r.openR)}">${R(r.openR)}</span>` : ''}${num(r.openBookedR) !== null ? ` · <span class="${cls(r.openBookedR)}">${R(r.openBookedR)} banked</span>` : ''}</div>` : ''}${r.closed && !r.enough ? '<div class="meta">too few to judge</div>' : ''}</td>
          <td class="r n">${r.closed}${num(r.winRate) !== null ? `<div class="meta">${Math.round(r.winRate)}% won</div>` : ''}</td>
          <td class="r n ${cls(r.avgR)}">${R(r.avgR)}${num(r.vsBacktestR) !== null ? `<div class="meta ${cls(r.vsBacktestR)}">${R(r.vsBacktestR)} vs test</div>` : ''}</td>
          <td class="r n">${r.backtest ? R(r.backtest.r2426) + `<div class="meta">2024-26 · 2019-23 ${R(r.backtest.r1923)}</div>` : '<span class="meta">none</span>'}</td></tr>`).join('')}
        </tbody></table></div><p class="meta">${esc(sc.note)} Under ${sc.minTrades} closed trades a setup's average says little.</p></section>`;
    }
    if (sl) {
      const rows = (sl.rows || []).map(r => `<tr><td><b>${esc(r.symbol)}</b><div class="meta">${dt(r.entryDate)} · ${esc(setup[r.kind] || r.kind)}${r.status === 'CLOSED' ? ' · closed' : ''}</div></td>
        <td class="r n">${inr(r.signal)}<div class="meta">${esc(r.source || '')}</div></td><td class="r n">${inr(r.fill)}</td>
        <td class="r n ${num(r.pct) > 0 ? 'down' : 'up'}">${pct(r.pct, 2)}${num(r.r) !== null ? `<div class="meta">${num(r.r).toFixed(2)}R of the risk</div>` : ''}</td></tr>`).join('');
      const miss = (sl.missing || []).map(m => m.symbol);
      h += `<section class="card gm"><h3>Slippage: your fill vs the signal <span class="meta">${sl.trades} trade${sl.trades === 1 ? '' : 's'}${num(sl.avgPct) !== null ? ` · avg ${pct(sl.avgPct, 2)}` : ''}${num(sl.avgR) !== null ? ` · ${num(sl.avgR).toFixed(2)}R` : ''}</span></h3>
        ${rows ? `<div class="tscroll"><table class="sectbl rvtbl"><thead><tr><th>Trade</th><th class="r">Signal</th><th class="r">Fill</th><th class="r">Paid more</th></tr></thead><tbody>${rows}</tbody></table></div>` : ''}
        <p class="meta">Positive = you paid more than the price the rule saw. ${esc(sl.note)}${miss.length ? ` No signal price for ${miss.length} trade${miss.length === 1 ? '' : 's'} (${esc(miss.join(', '))}): tell Claude the price the alert or the board showed and it goes in.` : ''}</p></section>`;
    }
    if (nm) {
      const by = Object.entries(nm.bySetup || {}).map(([k, v]) => `<span class="tag">${esc(setup[k] || k)} · ${v}</span>`).join('');
      const aft = (a, n) => a && a[n] ? `<span class="${cls(a[n].ret)}">${pct(a[n].ret)}</span>${a[n].stopHit ? ' <span class="meta">stop hit</span>' : ''}` : '<span class="meta">—</span>';
      const rows = (nm.recent || []).slice(0, 25).map(r => `<tr><td><b>${esc(r.symbol)}</b><div class="meta">${dt(r.date)} · ${esc(r.label)}</div></td><td>${esc(r.missed)}${r.marketOk === false ? '<div class="meta">market filter was off too</div>' : ''}</td>
        <td class="r n">${aft(r.after, '5')}</td><td class="r n">${aft(r.after, '10')}</td><td class="r n">${aft(r.after, '20')}</td></tr>`).join('');
      h += `<section class="card gm"><h3>Near misses <span class="meta">${nm.logged} logged${nm.since ? ` since ${dt(nm.since)}` : ''}</span></h3>
        ${by ? `<div class="heat-sec">${by}</div>` : ''}
        ${rows ? `<div class="tscroll"><table class="sectbl rvtbl"><thead><tr><th>Stock</th><th>Missed by</th><th class="r">5 days</th><th class="r">10 days</th><th class="r">20 days</th></tr></thead><tbody>${rows}</tbody></table></div>`
          : '<p class="meta">Nothing logged yet. Each close, a stock that passed every buy rule of a setup but one, and missed that one by a little, is logged here.</p>'}
        <p class="meta">Logged at the official close, never bought or alerted. In February this shows whether a loosened rule would have helped or hurt.</p></section>`;
    }
    if (fu && (fu.groups || []).length) {
      const cell = d => !d || !d.n ? '<span class="meta">—</span>' : `<span class="${cls(d.vsMarketPct)}">${pct(d.vsMarketPct)}</span><div class="meta">${pct(d.avgPct)} · ${d.n} name${d.n === 1 ? '' : 's'}${num(d.beatPct) !== null ? ` · ${Math.round(d.beatPct)}% beat` : ''}</div>`;
      h += `<section class="card gm"><h3>Did the logged names beat the market? <span class="meta">vs NIFTY 500</span></h3>
        <div class="tscroll"><table class="sectbl rvtbl"><thead><tr><th>Logged as</th><th class="r">After 5</th><th class="r">After 10</th><th class="r">After 20 sessions</th></tr></thead><tbody>
        ${fu.groups.map(g => `<tr><td>${esc(g.label)}<div class="meta">${g.logged} logged${g.since ? ` since ${dt(g.since)}` : ''}</div></td><td class="r n">${cell(g.d5)}</td><td class="r n">${cell(g.d10)}</td><td class="r n">${cell(g.d20)}</td></tr>`).join('')}
        </tbody></table></div><p class="meta">Big figure: average return minus NIFTY 500's over the same sessions. ${esc(fu.note)}</p></section>`;
    }
    return h;
  }
  function heatBlock(list) {
    if (!list.length) return '';
    const sec = {}; let n = 0;
    for (const p of list) { const k = p.sector || 'Unknown'; (sec[k] = sec[k] || []).push(p.symbol); n += 1; }
    const doubles = Object.entries(sec).filter(([k, v]) => v.length > 1 && k !== 'Unknown');
    const warn = [], g = S.data.market || {}, lim = num(g.maxTrades) ?? 5;      // 2.9.111: the gauge's limit (8 bull, 5 else)
    const why = g.label ? ` (${String(g.label).toLowerCase()} market)` : '';
    if (g.regime === 'BEAR') warn.push(`Bear market: no new trades; manage the ${n} open with their stops.`);
    else if (n > lim) warn.push(`${n} open trades: above the limit of ${lim}${why}. Take no new trade until one closes.`);
    else if (n === lim) warn.push(`${n} open trades: at the limit of ${lim}${why}. A new trade means closing one first.`);
    for (const [k, v] of doubles) warn.push(`${v.length} trades in ${k} (${v.join(', ')}): one bad sector day hits them together.`);
    return `<section class="card heat"><h3>Portfolio heat <span class="meta">${n} open · ${Object.keys(sec).length} sectors</span></h3>
      <div class="heat-sec">${Object.entries(sec).sort((a, b) => b[1].length - a[1].length).map(([k, v]) => `<span class="tag ${v.length > 1 ? 'warn' : ''}">${esc(k)} · ${v.length}</span>`).join('')}</div>
      ${warn.length ? warn.map(w => `<p class="note warn-t">⚠ ${esc(w)}</p>`).join('') : `<p class="note">Within limits: at most one trade per sector, under ${lim} open${why}.</p>`}</section>`;
  }
  function closedBlock() {
    const rows = S.data.closedPositions || [], sm = S.data.closedSummary, R = Rv, vr = S.data.exitsVsRule, np = S.data.closedNoPrice || [];
    if (!rows.length) return '';
    let rupees = 0, haveQ = false;
    const body = rows.map(c => {
      let q = null; try { q = num(localStorage.getItem('qty:' + c.symbol)); } catch (e) { /* blocked */ }
      const rs = q ? (num(c.exitPrice) - num(c.entryPrice)) * q : null;
      if (rs !== null) { rupees += rs; haveQ = true; }
      return `<tr><td><b>${esc(c.symbol)}</b><div class="meta">${dt(c.entryDate)} → ${dt(c.exitDate)}${c.days !== null ? ` · ${c.days}d` : ''}</div></td>
        <td class="r n">${inr(c.entryPrice)}<div class="meta">${inr(c.exitPrice)}</div></td>
        <td class="r n ${cls(c.r)}">${num(c.r) !== null ? (num(c.r) > 0 ? '+' : '') + num(c.r).toFixed(2) + 'R' : '—'}<div class="meta ${cls(c.pnlPct)}">${pct(c.pnlPct)}</div>${c.rule ? `<div class="meta" title="What the exit rule would have done from the same entry and stop${c.rule.open ? ' (still open by the rule: marked at the last close)' : ''}">rule <span class="${cls(c.rule.r)}">${R(c.rule.r)}</span>${c.rule.open ? ' open' : ''}</div>` : ''}</td>
        <td class="r n ${cls(rs)}">${rs !== null ? `${rs >= 0 ? '+' : '−'}₹${Math.abs(Math.round(rs)).toLocaleString('en-IN')}` : '—'}</td></tr>`;
    }).join('');
    return `<section class="card gm"><h3>Closed trades ${sm ? `<span class="meta">${sm.trades} trade${sm.trades > 1 ? 's' : ''} · ${sm.wins} win${sm.wins === 1 ? '' : 's'}${sm.flat ? ` · ${sm.flat} flat` : ''} · total ${num(sm.totalR) !== null ? (num(sm.totalR) > 0 ? '+' : '') + num(sm.totalR).toFixed(2) + 'R' : '—'}</span>` : ''}</h3>
      ${np.length ? `<p class="note warn-t"><b>${np.length} more closed trade${np.length === 1 ? ' is' : 's are'} not counted:</b> ${np.map(esc).join(', ')}. The sale price is missing. Tell Claude the date and price and every figure here updates.</p>` : ''}
      ${vr ? `<p class="note">Your exits made <b class="${cls(vr.youR)}">${R(vr.youR)}</b> on ${vr.trades} trades; the exit rule from the same entries and stops <b class="${cls(vr.ruleR)}">${R(vr.ruleR)}</b> (open ones by the rule marked at the last close). ${num(vr.youR) > num(vr.ruleR) ? 'Your judgement is ahead so far.' : 'The rule is ahead so far.'} Too few trades to settle it: in 8 years the best tenth of trades made more than all the profit, so the cost of an early exit shows only on the big winners.</p>` : ''}
      <div class="tscroll"><table class="sectbl"><thead><tr><th>Trade</th><th class="r">Entry / exit</th><th class="r">Result</th><th class="r">₹ (this device)</th></tr></thead><tbody>${body}</tbody></table></div>
      ${haveQ ? `<p class="meta">Rupee total on this device: <b class="${cls(rupees)}">${rupees >= 0 ? '+' : '−'}₹${Math.abs(Math.round(rupees)).toLocaleString('en-IN')}</b>. R = result divided by the planned risk (entry to stop).</p>` : '<p class="meta">R = result divided by the planned risk (entry to stop). Rupees appear when the quantity is entered on this device.</p>'}</section>`;
  }
  function globalBlock() {
    const g = S.data.globalMarkets;
    if (!g || !(g.markets || []).length) return '';
    return `<section class="card gm"><h3>Global markets <span class="meta">last session · updated ${when(g.at)}</span></h3>
      <div class="wpeers">${g.markets.map(r => `<div><span>${esc(r.name)}</span><b>${r.group === 'rates' || r.group === 'risk' ? `${num(r.last).toFixed(2)} ` : ''}${moveCell(r)}</b></div>`).join('')}</div>
      ${noteBlock(S.data.marketNote, 'Market read')}<h4>Market &amp; policy headlines</h4>${headlines(g.news, 'No headlines found.')}</section>`;
  }
  document.addEventListener('change', e => {
    const ss = e.target.closest?.('.scr-sel');
    if (ss) {                                                       // 2.9.85 Screener sector / industry
      const st = scrState(), y = window.scrollY;
      if (ss.dataset.scrsel === 'sec') { st.sec = ss.value; st.ind = ''; } else st.ind = ss.value;
      st.shown = 60; store.set('scrSec', st.sec); store.set('scrInd', st.ind);
      render(); window.scrollTo(0, y); return;
    }
    const en = e.target.closest?.('.enough-in');                     // 2.9.166 "enough" limit
    if (en) { store.set('enough', num(en.value)); render(); return; }
    const q = e.target.closest?.('.pos-qty');
    if (!q) return;
    try { localStorage.setItem('qty:' + q.dataset.sym, q.value || ''); } catch (err) { /* storage blocked */ }
    render();
  });
  // 2.9.23: copy the visible list to TradingView (watchlist import) or as a CSV of levels.
  const tvSym = it => { const m = String(P(it).links?.tradingview || '').match(/symbol=([A-Z]+)%3A([^&]+)/); return m ? `${m[1]}:${decodeURIComponent(m[2])}` : `NSE:${String(it.symbol || '').toUpperCase()}`; };
  const S_COPY = {};
  function copyBar(list, key) {
    S_COPY[key] = list;
    return list.length ? `<div class="copybar"><button type="button" data-copy="tv" data-key="${key}">Copy TradingView watchlist (${list.length})</button><button type="button" data-copy="csv" data-key="${key}">Copy levels (CSV)</button><span class="meta" data-copy-msg="${key}"></span></div>` : '';
  }
  function copyText(kind, list) {
    if (kind === 'tv') return list.map(tvSym).join(',');
    const head = 'symbol,signal,last,entry,stop,risk_pct,stage,result_day_low';
    return [head].concat(list.map(it => { const pl = P(it).plan || {}, pc = it.priceContext || {};
      return [it.symbol, pl.signal || '', pc.lastClose ?? '', pl.entry ?? '', pl.sl ?? '', pl.riskPct ?? '', pl.stage || '', it.resultDayLow ?? ''].join(','); })).join('\n');
  }
  function viewSetups() {
    let list = declared().filter(matches);
    if (S.bucket !== 'ALL') list = list.filter(it => (P(it).bucket?.code || 'NONE') === S.bucket);
    const all = list.length;
    if (S.liquid) list = list.filter(liquidOk);
    if (!list.length) return emptyHidden(all, 0, 'declared results');
    // 2.9.94: 1,589 full cards at once made the tab ~3.7 million pixels tall and slow on a phone; draw them in pages
    const sl = sorted(list), shown = sl.slice(0, S.setupsShown || 15), left = sl.length - shown.length;
    return copyBar(sl, 'setups') + `<div class="grid">${shown.map(card).join('')}</div>${left > 0 ? `<p class="foot"><button type="button" class="more-btn" data-act="more-setups">Show ${Math.min(15, left)} more (${left} left)</button></p>` : ''}${all > list.length ? `<p class="foot">${all - list.length} illiquid results hidden.</p>` : ''}`;
  }

  function ledgerRow(it) {
    const x1 = px(it), b = P(it).bucket, open = S.open.has(it.eventId), d = daysTo(it.resultDate);
    const row = `<div class="row" role="button" tabindex="0" aria-expanded="${open}" data-id="${esc(it.eventId)}">
      <div><div class="s">${esc(it.symbol)}</div><div class="nm">${esc(P(it).sectorKey || it.name)}</div></div>
      <div class="opt">${b ? `<span class="tag ${BUCKET_TONE[b.code] || ''}" title="${esc(b.why)}">${esc(b.label)}</span>` : '<span class="nm">No Q1 data</span>'}</div>
      <div><div class="k">20-day run-up</div><div class="v ${cls(it.priceContext?.pre20dPct)}">${pct(it.priceContext?.pre20dPct)}</div></div>
      <div class="opt"><div class="k">Q1 reaction</div><div class="v ${cls(x1.q1_reaction_return_pct)}">${pct(x1.q1_reaction_return_pct)}</div></div>
      <div><div class="k">${d !== null && d >= 0 ? 'Result' : '52W high'}</div><div class="v">${d === 0 ? 'Today' : d !== null && d > 0 ? `in ${d}d` : pct(it.priceContext?.distanceFrom52wHighPct)}</div></div>
      <div class="chev" aria-hidden="true">›</div></div>`;
    if (!open) return row;
    const v = P(it).valuation || {}, liq = P(it).liquidity || {};
    return row + `<div class="row-detail">${chart(it, 100)}${tvChart(it)}${topDownStrip(it)}${handsStrip(P(it).hands)}${peersLine(it)}
      <p class="note">${b ? esc(b.why) + ' ' : ''}${num(x1.q1_reaction_return_pct) !== null ? `Q1 result day ${pct(x1.q1_reaction_return_pct)}${num(x1.q1_reaction_rvol) !== null ? ` on ${x(x1.q1_reaction_rvol)} usual volume` : ''}; ${pct(x1.q1_return_to_q2_pct)} from before the Q1 result to now. ` : 'Q1 result date not found yet. '}${num(v.pe) !== null ? `P/E ${num(v.pe).toFixed(1)}x${num(v.sectorPe) !== null ? ` against sector ${num(v.sectorPe).toFixed(1)}x` : ''}. ` : ''}Liquidity ${esc(liq.label || '—')}${num(it.marketCapCr) !== null ? `, market cap ${cr(it.marketCapCr)}` : ''}.</p>
      <div class="links">${[['screener', 'Screener'], ['tradingview', 'TradingView'], ['nse', 'NSE'], ['bse', 'BSE']].filter(([k]) => P(it).links?.[k]).map(([k, l]) => `<a href="${esc(P(it).links[k])}" target="_blank" rel="noopener">${l}</a>`).join('')}</div></div>`;
  }

  // 2.9.65: strong stocks reporting within 7 days (pre-results watchlist). Display only.
  function preResults() {
    const list = upcoming().filter(it => { const n = daysTo(it.resultDate), rs = num(P(it).rsRating), hi = num(it.priceContext?.distanceFrom52wHighPct);
      return n !== null && n >= 0 && n <= 7 && liquidOk(it) && rs !== null && rs >= 80 && hi !== null && hi >= -10 && px(it).stage?.stage !== 4; })
      .sort((a, b) => P(b).rsRating - P(a).rsRating || String(a.resultDate).localeCompare(String(b.resultDate)));
    if (!list.length) return '';
    return `<section class="card gm prewatch"><h3>Strong stocks reporting this week <span class="meta">${list.length}</span></h3>
      <p class="meta">Reports within 7 days, liquid, RS 80+, within 10% of the 52-week high, not in Stage 4. The setup comes after the result: watch the reaction, do not buy before it.</p>
      <div class="tscroll"><table class="sectbl"><thead><tr><th>Stock</th><th class="r">Reports</th><th class="r">RS</th><th class="r">vs 52w high</th><th class="r">1 month</th><th>Peers</th></tr></thead><tbody>
      ${list.map(it => { const n = daysTo(it.resultDate), r21 = num(px(it).ret_21d_pct);
        return `<tr><td><b>${esc(it.symbol)}</b>${heldPos(it) ? ' <span class="tag go">held</span>' : ''}<div class="meta">${esc(P(it).sectorKey || it.sector || '')}${px(it).stage?.stage === 2 ? ' · Stage 2' : ''}</div></td>
        <td class="r n">${n === 0 ? 'today' : n === 1 ? 'tomorrow' : dt(it.resultDate)}</td><td class="r n"><b class="up">${P(it).rsRating}</b></td>
        <td class="r n">${pct(it.priceContext?.distanceFrom52wHighPct)}</td><td class="r n ${cls(r21)}">${pct(r21)}${r21 !== null && r21 > 20 ? '<div class="meta warn-t">run-up over 20%: drift has been weaker</div>' : ''}</td><td>${P(it).readThrough ? `<span class="tag ${{ STRONG: 'good', WEAK: 'bad', MIXED: 'warn' }[P(it).readThrough.label]}">${P(it).readThrough.strong}/${P(it).readThrough.reported} strong</span>` : '—'}</td></tr>`; }).join('')}
      </tbody></table></div></section>`;
  }
  function viewWatch() {
    let list = upcoming().filter(matches);
    if (S.bucket !== 'ALL') list = list.filter(it => (P(it).bucket?.code || 'NONE') === S.bucket);
    const all = list.length;
    if (S.liquid) list = list.filter(liquidOk);
    if (!list.length) return emptyHidden(all, 0, 'upcoming results');
    const groups = new Map();
    list.sort((a, b) => String(a.resultDate || '9').localeCompare(String(b.resultDate || '9')) || (num(b.convictionScore) ?? 0) - (num(a.convictionScore) ?? 0));
    for (const it of list) { const k = it.resultDate || 'Date not announced'; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(it); }
    const hdr = '<div class="hdr" aria-hidden="true"><span>Company</span><span class="opt">Q1 → Q2 bucket</span><span>Run-up</span><span class="opt">Q1 move</span><span>When</span><span></span></div>';
    let html = '', past = [];
    for (const [k, rows] of groups) {
      const d = daysTo(k);
      // 2.9.94: a date that has passed without a filing read is not "upcoming" (InvITs / REITs and postponed meetings)
      if (d !== null && d < 0) { past.push(...rows); continue; }
      html += `<h2 class="day">${k === 'Date not announced' ? k : new Date(k + 'T00:00:00').toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' })}<small>${rows.length} ${rows.length === 1 ? 'company' : 'companies'}${d === 0 ? ', today' : d === 1 ? ', tomorrow' : d !== null && d > 1 ? `, in ${d} days` : ''}</small></h2>${hdr}<div class="ledger">${rows.map(ledgerRow).join('')}</div>`;
    }
    if (past.length) html += `<details class="more"><summary>Date passed, result not read yet (${past.length})</summary><p class="meta">The meeting date has gone by but no result filing has been found: postponed meetings, and trusts (InvIT / REIT) that file in another format. They move to Results as soon as a filing is read.</p>${hdr}<div class="ledger">${past.map(ledgerRow).join('')}</div></details>`;
    return preResults() + html + (all > list.length ? `<p class="foot">${all - list.length} illiquid companies hidden.</p>` : '');
  }

  // 2.9.126 (owner, 9 Dec: "sectors, I can't go through stocks, kindly add them"): each sector opens to its stocks,
  // strongest first (RS rating), with the verdict, stage and moves; tap a stock to open it in the Screener.
  // what the system is doing with the stock now (the PEAD verdict alone said "Avoid" for strong stocks with no result setup)
  function setupStatus(it) {
    if (heldPos(it)) return ['Held', 'v-held'];
    const v = verdictPead(it)[0], dr = ((S.data.darvas || {}).rows || []).find(r => r.symbol === it.symbol);
    if (v === 'Buy' || (dr && dr.entry !== null && dr.entry !== undefined)) return ['Buy setup', 'v-buy'];
    if (dr && dr.watch) return ['Darvas watch', 'v-watch'];
    if (v === 'Watch') return ['PEAD watch', 'v-watch'];
    return ['No setup now', 'v-avoid'];
  }
  // 2.9.127 (owner, 9 Dec): which pattern each stock is in now. PEAD and the two Darvas setups are your system;
  // Humble / Ziddi (Sumit Gupta's swing setups, as you described them) are shown for reference only: tested 2019-26 they
  // lost money in 2024-26, so they never reach the Buy list or alerts.
  // 2.9.128 (owner, 9 Dec: "mention RS 90 vibrant so my eyes focus on those"): Darvas signals in stocks with RS 90+
  // made +0.32R a trade in 2024-26 against +0.04R for the rest (8-year account test: 30.7% vs 28.1% a year; RS 85+ about
  // the same, 30.5%). Display only: nothing is dropped and no rule changed.
  let RSMAP = null, RSMAP_OF = null, RSMAP_N = -1;
  function rsOf(sym) {
    const nIt = (S.data.items || []).length;   // 2.9.139: rebuilt when page-more's items arrive too
    if (RSMAP_OF !== S.data || RSMAP_N !== nIt) { RSMAP = {}; (S.data.items || []).forEach(it => { if (!(it.symbol in RSMAP)) RSMAP[it.symbol] = num(P(it).rsRating); }); RSMAP_OF = S.data; RSMAP_N = nIt; }
    return RSMAP[sym] ?? null;
  }
  const rsLevel = sym => { const v = rsOf(sym); return v === null ? 0 : v >= 90 ? 2 : v >= 85 ? 1 : 0; };
  // 2.9.153 (owner, 14 Dec: "Add the display"): average daily range (ADR, mean of high / low - 1 over 20 sessions).
  // 14 Dec fast-move backtest (live setups, 0.6% cost, 2019-23 / 2024-26): ADR 4%+ +0.87R / +0.38R a trade, 3-4%
  // +0.62R / -0.04R, under 3% +0.51R / +0.19R; account taking ADR 4%+, then 3-4%, then the rest (RS inside each) 30.8%
  // a year vs 28.2% now, same worst fall. Display only: which buy to take stays a February review question.
  let ADRMAP = null, ADRMAP_OF = null, ADRMAP_N = -1;
  function adrOf(sym) {
    const nIt = (S.data.items || []).length;
    if (ADRMAP_OF !== S.data || ADRMAP_N !== nIt) { ADRMAP = {}; (S.data.items || []).forEach(it => { if (!(it.symbol in ADRMAP)) ADRMAP[it.symbol] = num(px(it).adr20); }); ADRMAP_OF = S.data; ADRMAP_N = nIt; }
    return ADRMAP[sym] ?? null;
  }
  const adrBand = sym => { const v = adrOf(sym); return v === null ? -1 : v >= 4 ? 2 : v >= 3 ? 1 : 0; };
  // 2.9.154 (owner, 15 Dec: "Build both"): each stock's industry rank on Today rows, Darvas cards and the Industries
  // table. The measure is the 8-year test's industry RS (engine pead_plus.industry_ranks): the median of 2 x 3-month +
  // 6-month return of an industry's liquid stocks, among industries with 3+ of them. Until the engine publishes the
  // 6-month return (next run after 2.9.154), the median RS rating stands in. Display only: in the 15 Dec account test
  // (2019-26, 0.6% cost) buying only in the top 40% of industries did better but rested on a few 2024-26 winners, so a
  // filter waits for the February review; the tag turns green in the top 40%.
  let INDR = null, INDR_OF = null;
  function indRank(sym) {
    if (INDR_OF !== S.data) {
      const g = {}, bySym = {}, items = S.data.items || [];
      const liq = items.filter(it => it.industry && liquidOk(it));
      const full = liq.filter(it => num(px(it).ret_63d_pct) !== null && num(px(it).ret_126d_pct) !== null).length >= 0.8 * Math.max(1, liq.length);
      items.forEach(it => { if (it.industry && !(it.symbol in bySym)) bySym[it.symbol] = it.industry; });
      liq.forEach(it => { const v = full ? (num(px(it).ret_63d_pct) !== null && num(px(it).ret_126d_pct) !== null ? 2 * num(px(it).ret_63d_pct) + num(px(it).ret_126d_pct) : null) : num(P(it).rsRating);
        if (v !== null) (g[it.industry] = g[it.industry] || []).push(v); });
      const med = v => { const a = v.slice().sort((x, y) => x - y); return a[Math.floor(a.length / 2)]; };
      const ranked = Object.entries(g).filter(([, v]) => v.length >= (full ? 3 : 4)).map(([k, v]) => [k, med(v)]).sort((x, y) => y[1] - x[1]);
      const at = {}; ranked.forEach(([k], i) => { at[k] = i + 1; });
      INDR = { at, n: ranked.length, bySym, full }; INDR_OF = S.data;
    }
    const ind = INDR.bySym[sym], tr = ind ? trailOf(ind) : null;
    if (tr && tr.now !== null) return { ind, rank: tr.now, n: tr.nNow, full: true, trail: tr };   // 2.9.165: the engine's rank
    return ind && INDR.at[ind] ? { ind, rank: INDR.at[ind], n: INDR.n, full: INDR.full, trail: tr } : null;
  }
  // 2.9.165 (owner, 21 Dec: "All four", ScreeningMantis ideas): rank trail and trend age, from the engine's Darvas scan.
  // Trail = the industry's rank 30, 15 and 5 sessions ago and today (1 = strongest), same measure as the rank (median
  // of 2 x 3-month + 6-month return of its liquid stocks). Trend age = sessions since the 10 EMA of an equal-weight
  // index of its liquid Rs 1,000 Cr+ stocks crossed its 20 EMA. Display only: no buy, exit or size rule reads either.
  function trailOf(ind) {
    const t = (S.data.darvas || {}).industryTrail, r = t && t.ranks ? t.ranks[ind] : null;
    if (!r || !r.length) return null;
    const n = t.n || [], last = r.length - 1;
    return { r, n, off: t.offsets || [30, 15, 5, 0], now: num(r[last]), nNow: num(n[last]) };
  }
  const indTrailN = () => { const t = (S.data.darvas || {}).industryTrail; const n = t && t.n ? num(t.n[t.n.length - 1]) : null; return n || (INDR && INDR.n) || null; };
  const trendOf = (name, sector) => { const m = (S.data.darvas || {})[sector ? 'sectorTrend' : 'industryTrend']; return (m && m[name]) || null; };
  function trailTxt(tr) {
    if (!tr || tr.r.filter(x => num(x) !== null).length < 2) return '';
    const first = tr.r.find(x => num(x) !== null), d = num(first) - num(tr.r[tr.r.length - 1]);
    const arrow = d >= 10 ? ' <b class="up">▲</b>' : d <= -10 ? ' <b class="down">▼</b>' : '';
    return `${tr.r.map(x => num(x) === null ? '—' : x).join('→')}${arrow}`;
  }
  const trailTitle = tr => tr ? `Rank ${tr.off.map((o, i) => `${o ? o + ' sessions ago' : 'today'} ${num(tr.r[i]) === null ? '—' : tr.r[i]}${num(tr.n[i]) ? ' of ' + tr.n[i] : ''}`).join(', ')} (1 = strongest). ▲ / ▼ = up or down 10+ places since the first point.` : '';
  function trendTxt(t) {
    if (!t) return null;
    const a = `${t.age}${t.atLeast ? '+' : ''} session${t.age === 1 && !t.atLeast ? '' : 's'}`;
    if (!t.up) return { txt: `Trend down ${a}`, cls: '', word: 'down' };
    const fresh = !t.atLeast && t.age <= 10, late = t.atLeast || t.age > 30;
    return { txt: `Trend ${a}${fresh ? ' · fresh' : late ? ' · late' : ''}`, cls: fresh ? 'good' : late ? 'warn' : '', word: fresh ? 'fresh' : late ? 'late' : 'under way' };
  }
  const trendTitle = (name, t) => t ? `${name}: ${t.up ? 'the 10 EMA is above the 20 EMA' : 'the 10 EMA is under the 20 EMA'} of an equal-weight index of its ${t.n} liquid Rs 1,000 Cr+ stocks, ${t.atLeast ? `for all ${t.age} sessions checked` : `since ${dt(t.since)} (${t.age} session${t.age === 1 ? '' : 's'}${t.age === 0 ? ': crossed at the last close' : ''})`}. Fresh = 10 sessions or fewer, late = more than 30. Display only.` : '';
  const indTag = sym => { const r = indRank(sym); if (!r) return '';
    const how = r.full ? 'by the median of 2 x 3-month + 6-month return of its liquid stocks (the tested industry RS)' : 'by the median RS rating of its liquid stocks';
    // 2.9.173 (owner, 26 Dec: "confusing words"): the card shows the rank and an arrow; the four-point trail is in the
    // tap-and-hold title and the Industries table. "Trend 34 sessions · late" reads "Industry rising 34 sessions (late)".
    const tt = trailTxt(r.trail), tg = trendTxt(trendOf(r.ind)), t0 = trendOf(r.ind), arrow = (tt.match(/<b class="(up|down)">[▲▼]<\/b>/) || [''])[0];
    const tw = tg && t0 ? (t0.age === 0 && !t0.atLeast ? `Industry just turned ${t0.up ? 'up' : 'down'}` : `Industry ${t0.up ? 'rising' : 'falling'} ${t0.age}${t0.atLeast ? '+' : ''} session${t0.age === 1 && !t0.atLeast ? '' : 's'}${tg.word === 'fresh' ? ' (fresh)' : tg.word === 'late' ? ' (late)' : ''}`) : '';
    return ` <span class="tag ${r.rank <= Math.ceil(r.n * 0.4) ? 'good' : ''}" title="${esc(r.ind)}: industry ${r.rank} of ${r.n} ${how}; green = top 40%. ${esc(trailTitle(r.trail))}">Industry ${r.rank} of ${r.n}${arrow ? ` ${arrow}` : ''}</span>${tw ? ` <span class="tag ${tg.cls}" title="${esc(trendTitle(r.ind, t0))}">${tw}</span>` : ''}`; };
  // 2.9.154: a buy zone squeezed to one price by the 5% risk cap reads "only at X", not "X – X"
  const zoneTxt = (z, b) => { const w = v => b ? `<b class="n">${inr(v)}</b>` : inr(v);
    return num(z.low) !== null && num(z.low) === num(z.high) ? `only at ${w(z.low)}` : `${w(z.low)}–${w(z.high)}`; };
  const adrTag = sym => { const v = adrOf(sym); return v === null ? '' : ` <span class="tag ${v >= 4 ? 'good' : ''}" title="Average daily range over 20 sessions (high / low). Wider-range buys made more a trade in the 2019-26 backtest">Range ${v.toFixed(1)}%/day</span>`; };
  // 2.9.157 (owner, 16 Dec: "Build all 7"): how much trades each day, the daily price band (circuit limit) and the
  // next announced result date, on Today's rows. Shown only where the data has it; nothing is guessed.
  let INFO = null, INFO_OF = null;
  function infoMaps() {
    if (INFO_OF !== S.data) { const si = S.data.stockInfo || {}, b = {};
      for (const [k, l] of Object.entries(si.bands || {})) for (const sym of l || []) b[sym] = Number(k);
      INFO = { bands: b, next: si.nextResults || {} }; INFO_OF = S.data; }
    return INFO;
  }
  const turnoverOf = sym => { const it = (S.data.items || []).find(x => x.symbol === sym); return it ? num(it.avgTurnover20dCr) : null; };
  const bandOf = sym => { const v = infoMaps().bands[sym]; return v === undefined ? null : v; };
  const nextResOf = sym => { const r = ((S.data.darvas || {}).rows || []).find(x => x.symbol === sym), p = (S.data.positions || []).find(x => x.symbol === sym);
    return infoMaps().next[sym] || (r && r.nextResult) || (p && p.nextResult) || null; };
  // 2.9.165 (owner, 21 Dec: "All four"): results warning on buy cards: amber when the next announced result is within
  // 7 days, red when it is today or tomorrow. Days are counted on this device from the date, so an older scan never
  // shows a stale count. Only stocks with an announced date get one (dates are filed a week or two ahead). Display only.
  const resDays = nr => { if (!nr || !nr.date) return null; const d = Math.round((Date.parse(String(nr.date).slice(0, 10)) - Date.parse(istDate())) / 864e5); return Number.isFinite(d) && d >= 0 ? d : null; };
  const resBadge = sym => { const nr = nextResOf(sym), d = resDays(nr); if (d === null || d > 7) return '';
    return ` <span class="tag ${d <= 1 ? 'bad' : 'warn'} resb" title="Next announced result date: ${dt(nr.date)}. A result can move the price a lot either way. Display only: your buy and exit rules are unchanged.">Results ${d === 0 ? 'today' : d === 1 ? 'tomorrow' : `in ${d} days`} · ${dt(nr.date)}</span>`; };
  // 2.9.182 (22 Dec list of four, owner 2 Jan 2027: "clear out any pending work"): two small tags on the rows, display only.
  // Jumped = a close 10%+ above the one before in the last 3 sessions (22 Dec test: buying after one averaged -3% in 20 days).
  const JUMP = { pct: 10, n: 3 };
  const itemOf = sym => chartItem(sym) || (S.data.items || []).find(x => x.symbol === sym) || null;
  function jumpOf(it) {
    const c = it ? (P(it).chart || {}).close || [] : []; let best = null;
    for (let i = Math.max(1, c.length - JUMP.n); i < c.length; i++) { const m = num(c[i - 1]) ? (num(c[i]) / num(c[i - 1]) - 1) * 100 : null; if (m !== null && m >= JUMP.pct && (!best || m > best.pct)) best = { pct: m, ago: c.length - 1 - i }; }
    return best;
  }
  const jumpTag = sym => { const j = jumpOf(itemOf(sym)); return j ? ` <span class="tag warn" title="Up ${j.pct.toFixed(1)}% in one day within the last ${JUMP.n} sessions. In the 22 Dec test, buying after such a jump lost 3% on average in 20 days.">Jumped ${j.pct.toFixed(0)}%</span>` : ''; };
  const rslTag = sym => { const it = itemOf(sym), r = it ? px(it).rsl : null; return r && r.high === true && num(r.win) >= 200 ? ` <span class="tag good" title="Price divided by NIFTY 500 is at its highest of the last ${r.win} sessions (about ${Math.round(num(r.win) / 21)} months)">RS line high</span>` : ''; };
  const rowBadges = sym => resBadge(sym) + jumpTag(sym) + rslTag(sym);
  // Check a tip: a symbol a friend sent, answered only from the data on this page and your own rules.
  function tipAnswer(q0) {
    const q = String(q0 || '').trim().toUpperCase().replace(/\s+/g, ' '); if (!q) return '';
    const items = S.data.items || [], rows = (NL() || {}).rows || [], n = q.replace(/[^A-Z0-9&-]/g, '');
    let sym = [...items, ...rows].some(x => x.symbol === n) ? n : null;
    if (!sym) {
      const l = [...new Map([...items, ...rows].filter(x => String(x.symbol).startsWith(n) || String(x.name || '').toUpperCase().includes(q)).map(x => [x.symbol, x])).values()].slice(0, 6);
      if (l.length === 1) sym = l[0].symbol;
      else return l.length ? `<p class="meta">Which one? ${l.map(x => `<button type="button" class="linkbtn" data-act="tip" data-sym="${esc(x.symbol)}">${esc(x.symbol)}</button>`).join(' ')}</p>` : `<p><b>${esc(q)}</b> is not in the scanner: no results or price data here, so your rules cannot call it a buy. Check the spelling of the NSE symbol.</p>`;
    }
    const it = itemOf(sym), nr = rows.find(r => r.symbol === sym) || null, hp = heldPos({ symbol: sym }), D = S.data.darvas || {}, dr = (D.rows || []).find(r => r.symbol === sym);
    const g = S.data.market || {}, mx = num(g.maxTrades), openN = (S.data.positions || []).length, sec = it ? (secOf(it) === 'Other' ? null : secOf(it)) : nr ? nlSec(nr) : null;
    const same = sec ? (S.data.positions || []).filter(x => x.sector === sec && x.symbol !== sym).map(x => x.symbol) : [], sv = (dr && dr.surveillance) || (it && P(it).surveillance) || (nr && nr.surveillance) || null;
    const nlW = nr && nr.status === 'waiting' && nr.liquid, v = it ? verdictPead(it) : null, dz = dr && dr.watch && dr.next && dr.next.ok && !(dr.noEntry || []).length ? dvLive(dr, D) : null, dvW = dz && dz.key !== 'fail' && dz.key !== 'off', lv = it ? rowLevels0(it) : null, j = jumpOf(it), rd = resDays(nextResOf(sym)), to = turnoverOf(sym) ?? (nr ? num(nr.to20) : null);
    const stops = hp ? [] : [same.length ? `you already hold ${same.join(', ')} in ${sec} (one trade per sector)` : '', num(g.riskFactor) === 0 ? 'no new buys in a bear market' : '', sv && sv.level === 'BLOCK' ? `the exchange blocks new buys (${(sv.tags || []).join(', ') || 'surveillance'})` : '',
      mx !== null && openN >= mx ? `all ${mx} trade places are used` : '', to !== null && to < 5 ? `it trades only ₹${to.toFixed(1)} Cr a day (needs 5)` : ''].filter(Boolean);
    const buy = v && v[0] === 'Buy', watch = (v && v[0] === 'Watch') || nlW || dvW;
    const head = hp ? ['Held', 'v-held', `You hold it. ${tradeAction(hp)[0]}.`] : stops.length ? ['Skip', 'v-avoid', `${stops[0].charAt(0).toUpperCase()}${stops[0].slice(1)}.`]
      : buy ? ['Buy zone', 'v-buy', 'It passes your rules at this price. Buy only at 3:15 to 3:25 pm, if it still does.'] : watch ? ['Not yet', 'v-watch', 'It can become a buy, but it is not one now.'] : ['Not a buy', 'v-avoid', 'None of your setups has a buy here.'];
    const ln = [...stops.slice(1).map(x => `Also: ${x}.`), v && !hp ? `<b>Results setup:</b> ${esc(vTxt(v[1]))}.` : '', dvW && !hp ? `<b>Darvas pullback:</b> zone ${zoneTxt(dr.next)}, stop ${inr(dr.next.stop)}. Buy only inside it at 3:15 to 3:25 pm.` : '', lv && !lv.dv && !lv.none && !hp ? `<b>Levels:</b> ${esc(lv.txt)}.` : '',
      nlW && !hp ? `<b>New listing:</b> buy-stop above ${inr(nr.buy)}, stop ${inr(nr.stop)}.` : nr && !hp && !it ? '<b>New listing:</b> no buy order on it now.' : '',
      j ? `<b>Already jumped ${j.pct.toFixed(0)}%</b> in one day, ${j.ago === 0 ? 'on the last close' : `${j.ago} session${j.ago === 1 ? '' : 's'} ago`}. In the December test, buying after a jump lost 3% on average in 20 days.` : '',
      rd !== null && rd <= 10 ? `<b>Results ${rd === 0 ? 'today' : rd === 1 ? 'tomorrow' : `in ${rd} days`}.</b> The price can move a lot either way.` : '', sv && sv.level !== 'BLOCK' ? `<b>Exchange caution:</b> ${esc((sv.tags || []).join(', '))}.` : '',
      !sec && !hp ? 'Its sector is not in the data: check that you hold nothing similar.' : ''].filter(Boolean);
    const p = it ? scrLast(it) : nr ? num(nr.close) : null;
    return `<div class="wrow"><div class="wtop"><b>${esc(sym)}</b><span class="vpill ${head[1]}">${head[0]}</span>${it ? rsBadge(sym, true) : ''}${p ? `<span class="n" style="margin-left:auto">${inr(p)}</span>` : ''}</div><div class="wnow"><b>${esc(head[2])}</b></div>${ln.map(x => `<div class="wnow">${x}</div>`).join('')}${it ? `<button type="button" class="linkbtn" data-act="open-stock" data-sym="${esc(sym)}">Open its full card</button>` : ''}</div>`;
  }
  const tipBox = () => `<form class="tip" id="tipf"><input type="search" id="tipq" value="${esc(S.tip || '')}" placeholder="Got a tip? Type the stock" aria-label="Check a tip" autocomplete="off" autocapitalize="characters"><button type="submit">Check</button></form>${S.tip ? `<div class="dv-list wlist tip-a">${tipAnswer(S.tip)}</div>` : ''}`;
  // 2.9.165: breakout age, sessions since the stock's 4% day; T = the latest session with a price (today in market hours, otherwise the last close)
  const dvRowOf = sym => ((S.data.darvas || {}).rows || []).find(x => x.symbol === sym) || null;
  const dvAge = r => r ? dvLive(r, S.data.darvas || {}).ago : null;
  const ageLbl = a => a === 0 ? 'T' : 'T-' + a;
  const ageTag = r => { const a = dvAge(r); if (a === null) return '';
    return ` <span class="tag ${a <= 1 ? 'go' : ''}" title="4% day ${dt(((r.hitDays || []).slice(-1)[0] || {}).date)}, ${a === 0 ? 'on the latest session' : `${a} session${a === 1 ? '' : 's'} before the latest session`} (T = today in market hours, otherwise the last close)">4% day ${ageLbl(a)}</span>`; };
  function factTags(sym) {
    const t = [], to = turnoverOf(sym), b = bandOf(sym), nr = nextResOf(sym), rd = resDays(nr);
    if (to !== null) t.push(`<span class="tag ${to < 5 ? 'warn' : ''}" title="Average traded value a day over 20 sessions">₹${to >= 100 ? Math.round(to).toLocaleString('en-IN') : to.toFixed(1)} Cr/day</span>`);
    if (b !== null) t.push(`<span class="tag ${b && b <= 5 ? 'warn' : ''}" title="Daily price band (circuit limit) from NSE's security list">${b ? `Circuit ${b}%` : 'No circuit band'}</span>`);
    if (nr && rd !== null && rd > 7) t.push(`<span class="tag" title="Next announced result date">Results ${dt(nr.date)} (${rd} days)</span>`);   // 2.9.165: within 7 days the card's top shows the warning badge
    return t.join(' ');
  }
  // 2.9.133 (owner, 9 Dec: "when the sector leader is locked in UC the others get attention; make something like that"):
  // industries with a spark (a stock up 10%+ on 3x volume, or locked in its upper circuit on 3x volume) in the last 10
  // sessions. A where-to-look flag: the buy stays a peer's Darvas pullback (10 EMA reversal), best with RS 90+.
  const HEAT_NOTE = 'Watch, not a buy. Only peers with a Darvas 4% day are listed. Buy only a peer\'s 10 EMA reversal (Darvas pullback) at 3:15-3:25 pm, best with RS 90+. Tested 2024-26: buying the spark stock next morning lost money (-0.07R a trade) and buying peers on the spark day was about break-even; a peer\'s Darvas pullback within 10 sessions with RS 90+ made +0.85R a trade, but on only 19 trades, so it is being tracked.';
  const heatList = () => (S.data.darvas || {}).industryHeat || [];
  let HEATIND = null, HEATIND_OF = null;
  function heatOf(sym) {          // the heating industry of a stock, or null
    if (HEATIND_OF !== S.data) {
      const hot = new Set(heatList().map(h => h.industry)); HEATIND = {};
      (S.data.items || []).forEach(it => { if (it.industry && hot.has(it.industry)) HEATIND[it.symbol] = it.industry; });
      HEATIND_OF = S.data;
    }
    return HEATIND[sym] || null;
  }
  const heatTag = sym => heatOf(sym) ? ` <span class="tag heat" title="${esc(heatOf(sym))}: a stock in this industry jumped 10%+ or hit its upper circuit in the last 10 sessions">Heating</span>` : '';
  // 2.9.136 (owner, 10 Dec: "he goes through the news and knows which sector is next"): policy headlines matched to
  // themes and their industries' RS 90+ stocks, plus known market events. Where to look, not a buy signal.
  function policyCard(full) {
    const P_ = S.data.policy || {}, TH = {}; (P_.themes || []).forEach(t => { TH[t.key] = t; });
    const today = new Date(Date.now() + 330 * 60000).toISOString().slice(0, 10);
    const ago = d => Math.round((Date.parse(today) - Date.parse(d)) / 864e5);
    const ev = (P_.events || []).filter(e => full || ago(e.date) >= -14);
    const rows = (P_.rows || []).filter(r => full ? ago(r.date) <= 21 : ago(r.date) <= 3);
    const G = [];          // one card per theme (a big story repeats in dozens of headlines), newest theme first
    rows.forEach(r => { const k = (r.themes || [])[0]; if (!k) return; let g = G.find(x => x.k === k);
      if (!g) { g = { k, rows: [] }; G.push(g); } g.rows.push(r); });
    const groups = G.slice(0, full ? 12 : 3);
    if (!ev.length && !groups.length) return '';
    const IT = {}; (S.data.items || []).forEach(it => { if (!(it.symbol in IT)) IT[it.symbol] = it; });
    const watch = keys => { const seen = new Set(), l = [];
      keys.forEach(k => ((P_.stocks || {})[k] || []).forEach(sym => { if (!seen.has(sym) && IT[sym]) { seen.add(sym); l.push(sym); } }));
      l.sort((a, b) => (patternTags(IT[b]).length ? 1 : 0) - (patternTags(IT[a]).length ? 1 : 0) || (rsOf(b) ?? 0) - (rsOf(a) ?? 0));
      return l.slice(0, full ? 6 : 4).map(sym => { const t = patternTags(IT[sym]);
        return `<span class="pol-stk" role="button" tabindex="0" data-act="open-stock" data-sym="${esc(sym)}"><b>${esc(sym)}</b>${rsBadge(sym, true)}${t.length ? ` <span class="tag ${t[0].c}">${esc(t[0].short)}</span>` : ''}</span>`; }).join(''); };
    const head = r => `<div class="pol-h">${r.link ? `<a href="${esc(r.link)}" target="_blank" rel="noopener">${esc(r.title)}</a>` : esc(r.title)}</div>
        <div class="meta">${esc(r.source || '')} · ${dt(r.date)}</div>`;
    return `<h${full ? 2 : 3} class="${full ? 'day' : ''}">Policy news &amp; events</h${full ? 2 : 3}>
      ${hint('Where to look, not a buy: a headline points at industries; buy only when one of their stocks gives your normal setup (Darvas pullback or PEAD). Every headline is logged to check in February whether this helps.')}
      ${ev.length ? `<div class="heat-card"><div class="heat-h"><b>Coming up</b></div>${ev.map(e => `<div class="pol-ev"><b class="n">${dt(e.date)}</b> ${esc(e.label)}${e.confirmed ? '' : ' <span class="tag">expected</span>'}${(e.themes || []).length ? ` <span class="meta">· ${e.themes.map(k => esc((TH[k] || {}).label || k)).join(', ')}</span>` : ''}</div>`).join('')}</div>` : ''}
      ${groups.map(g => { const T = TH[g.k] || {}, n = g.rows.length, show = g.rows.slice(0, full ? 3 : 1);
        // 2.9.182: the count and the oldest date the scan really holds (one busy theme had filled the list: "59 in 21 days" was 2 days)
        const ct = (P_.counts || {})[g.k], from = ct ? ct.from : g.rows[g.rows.length - 1].date, tot = full && ct ? ct.n : n;
        return `<div class="heat-card"><div class="heat-h"><b>${esc(T.label || g.k)}</b> <span class="meta">· ${full ? `${tot}${ct && ct.capped ? '+' : ''} headline${tot > 1 ? 's' : ''} since ${dt(from)}` : 'last 3 days'}</span></div>
        ${T.note && full ? `<div class="meta">${esc(T.note)}</div>` : ''}
        ${show.map(head).join('')}${full && tot > show.length ? `<div class="meta">+${tot - show.length} more on the same theme</div>` : ''}
        <div class="pol-stks"><span class="meta">RS 90+ to watch:</span> ${watch([g.k]) || '<span class="meta">none liquid now</span>'}</div></div>`; }).join('')}
      ${!groups.length ? `<p class="meta">No policy headline matched a theme ${full ? 'in the last 21 days' : 'in the last 3 days'}${P_.feeds ? '' : ' (the news scan starts with the next data run)'}.</p>` : ''}`;
  }
  function heatCard(full) {
    const H = heatList(), sess = (S.data.darvas || {}).sessions || [], recent = sess.slice(-2);
    const DR = {}; ((S.data.darvas || {}).rows || []).forEach(r => { DR[r.symbol] = r; });
    const dvScore = h => Math.max(0, ...h.peers.filter(p => !p.spark && DR[p.symbol] && DR[p.symbol].signal !== 'FAILED')
      .map(p => DR[p.symbol].watch ? (rsLevel(p.symbol) === 2 ? 3 : 2) : 1));        // a watch-list peer with RS 90+ first
    if (!full) {   // Today: one line per Darvas-watch peer in a heating industry, strongest RS first
      const L = [];
      H.forEach(h => h.peers.forEach(p => { const r = DR[p.symbol];
        if (!p.spark && r && r.watch && !L.some(x => x.p.symbol === p.symbol)) L.push({ p, h, r }); }));
      L.sort((a, b) => rsLevel(b.p.symbol) - rsLevel(a.p.symbol) || (rsOf(b.p.symbol) ?? 0) - (rsOf(a.p.symbol) ?? 0));
      if (!L.length) return '';
      return `<h3>Heating industries: Darvas stocks to watch <span class="meta">${L.length}</span></h3>
        ${hint('On your Darvas watch list and in an industry where a stock jumped 10%+ or hit its upper circuit in the last 10 sessions. Buy only the 10 EMA reversal at 3:15-3:25 pm, best with RS 90+. All industries: Records &gt; Sectors.')}
        <div class="heat-card">${L.slice(0, 8).map(({ p, h, r }) => { const x = dvLive(r, S.data.darvas || {}), sp = h.sparks[0];
          return `<div class="heat-peer" role="button" tabindex="0" data-act="open-stock" data-sym="${esc(p.symbol)}"><b>${esc(p.symbol)}</b>${rsBadge(p.symbol, true)} <span class="tag ${x.cls}">${esc(x.label)}</span>
            <div class="meta">${esc(h.industry)}: ${esc(sp.symbol)} ${pct(sp.chgPct)}${sp.circuit ? ' circuit' : ''} on ${dt(sp.date)} · ${x.dist !== null ? `${Math.abs(x.dist).toFixed(1)}% ${x.dist >= 0 ? 'above' : 'below'} the 10 EMA` : ''}${x.z && x.z.ok ? ` · zone ${zoneTxt(x.z)}, stop ${inr(x.z.stop)}` : ''}</div></div>`; }).join('')}</div>`;
    }
    const list = H;
    if (!list.length) return '';
    const IT = {}; (S.data.items || []).forEach(it => { if (!(it.symbol in IT)) IT[it.symbol] = it; });
    const tagsOf = sym => IT[sym] ? patternTags(IT[sym]) : [];
    const peerRank = p => { const t = tagsOf(p.symbol);
      const dp = t.some(x => x.kind === 'Darvas pullback'); return (dp && rsLevel(p.symbol) === 2 ? 4 : 0) + (t.length ? 2 : 0) + rsLevel(p.symbol); };
    const open = S.open.has('heatall'), shown = full && !open ? list.slice(0, 6) : list;
    const card = h => {
      // 2.9.134 (owner, 10 Dec: "consider the Darvas 4% rule only"): only peers in the Darvas system (on the pullback
      // watch list, or a live 4% day); peers without one tested negative in 2024-26 (-0.10R at RS 90+), so they are counted, not listed
      const dvOk = p => tagsOf(p.symbol).some(x => x.kind === 'Darvas pullback' || (x.kind === 'Darvas breakout' && x.c !== 'bad'));
      const all_ = h.peers.filter(p => !p.spark), dv = all_.filter(dvOk), rest = all_.length - dv.length;
      const peers = dv.map(p => ({ p, k: peerRank(p) })).sort((a, b) => b.k - a.k || (rsOf(b.p.symbol) ?? 0) - (rsOf(a.p.symbol) ?? 0)).slice(0, full ? 8 : 5);
      return `<div class="heat-card"><div class="heat-h"><b>${esc(h.industry)}</b> <span class="meta">heating since ${dt(h.sparks[h.sparks.length - 1].date)}</span></div>
        <div class="heat-sp">${h.sparks.map(x => `<span><b>${esc(x.symbol)}</b>${rsBadge(x.symbol)} ${pct(x.chgPct)}${x.circuit ? ' <span class="tag bad">circuit</span>' : ''} <span class="meta">${num(x.volX) ? num(x.volX).toFixed(1) + 'x vol · ' : ''}${dt(x.date)}</span></span>`).join('')}</div>
        ${peers.length ? `<div class="heat-peers">${peers.map(({ p }) => { const t = tagsOf(p.symbol);
          return `<div class="heat-peer" role="button" tabindex="0" data-act="open-stock" data-sym="${esc(p.symbol)}"><b>${esc(p.symbol)}</b>${rsBadge(p.symbol, true)} <span class="n ${cls(p.chgPct)}">${pct(p.chgPct)}</span> <span class="meta">${num(p.dist10) !== null ? `${Math.abs(num(p.dist10)).toFixed(1)}% ${num(p.dist10) >= 0 ? 'above' : 'below'} the 10 EMA` : ''}</span> ${t.length ? t.map(x => `<span class="tag ${x.c}">${esc(x.short)}</span>`).join(' ') : '<span class="meta">no setup</span>'}</div>`; }).join('')}</div>` : '<p class="meta">No peer has a Darvas 4% day yet: nothing to buy here. A peer shows up as soon as it makes one.</p>'}${rest ? `<p class="meta">${rest} other peer${rest === 1 ? '' : 's'} without a Darvas 4% day: not listed (a plain 10 EMA bounce without one lost money in 2024-26).</p>` : ''}</div>`;
    };
    return `<h${full ? 2 : 3} class="${full ? 'day' : ''}">Industries heating up <span class="meta">${list.length}</span></h${full ? 2 : 3}>
      ${hint(HEAT_NOTE)}${shown.map(card).join('')}
      ${full && list.length > shown.length ? `<p class="meta"><button type="button" data-act="heat-all">Show all ${list.length}</button></p>` : ''}`;
  }
  function rsBadge(sym, always) {
    const v = rsOf(sym), l = rsLevel(sym);
    return l === 2 ? ` <span class="tag rs90" title="RS ${Math.round(v)}: Darvas signals at RS 90+ made the most in the 8-year test">RS ${Math.round(v)}</span>`
      : l === 1 ? ` <span class="tag rs85" title="RS ${Math.round(v)}">RS ${Math.round(v)}</span>`
      : v === null ? (always ? ' <span class="tag" title="RS needs 6 months of prices">RS — new listing</span>' : ' <span class="tag" title="No RS rating yet (new listing)">RS —</span>') : ` <span class="tag" title="RS ${Math.round(v)}">RS ${Math.round(v)}</span>`;   // 2.9.139: RS on every stock
  }
  // 2.9.129 (owner, 9 Dec: "clumsy ... I don't know when the breakout happened ... make it like a 10 EMA reversal"):
  // one Darvas pullback stock as a story: the 4% breakout, where the price is now against the 10 EMA (the live price
  // during market hours), and one status. The zone is the rule's own buy zone for the session (r.next).
  function dvLive(r, dv) {
    const lv = S.liveRaw || {}, q = (lv.prices || {})[r.symbol], today = istDate();
    const genDay = lv.generatedAt ? new Date(new Date(lv.generatedAt).getTime() + 330 * 60000).toISOString().slice(0, 10) : null;
    const close = num(r.close), live = q && num(q[0]) !== null && genDay === today && String(r.asOf) < today && (!num(q[1]) || Math.abs(num(q[1]) / close - 1) < 0.02);
    const p = live ? num(q[0]) : close, k10 = 2 / 11, k20 = 2 / 21;
    const e10 = live ? num(r.ema10) + k10 * (p - num(r.ema10)) : num(r.ema10), e20 = live ? num(r.ema20) + k20 * (p - num(r.ema20)) : num(r.ema20);
    const z = r.next || null, hit = (r.hitDays || []).slice(-1)[0] || null, sess = dv.sessions || [];
    const ago = hit && sess.includes(hit.date) ? sess.length - 1 - sess.indexOf(hit.date) + (live ? 1 : 0) : null;
    const when = live ? `live ${new Date(new Date(lv.generatedAt).getTime() + 330 * 60000).toISOString().slice(11, 16)}` : `${dt(r.asOf)} close`;
    // 2.9.149: on a weekend the next buy is the next session, not "today"
    const tday = sessionDay();
    const dist = p && e10 ? (p / e10 - 1) * 100 : null, sw = String(r.asOf) >= today || !tday ? 'next session' : 'today';
    const fails = (r.v2 && !r.v2.ok && (r.v2.why || []).length) ? r.v2.why : [];
    const failTxt = !live && fails.length ? `Not a buy at the ${dt(r.asOf)} close: ${fails.join('; ')}. ` : '';
    let st;
    if (r.formedToday && !live) st = { o: 0, key: 'formed', label: '10 EMA reversal formed', cls: 'good', step: 3, text: `It reversed at the 10 EMA at the ${dt(r.asOf)} close; that close was the buy.` };
    else if (!z || !z.ok) st = { o: 5, key: 'off', label: `Not possible ${sw}`, cls: '', step: 2, text: z && z.why ? z.why.join('; ') : 'buy zone not worked out yet' };
    else if (e20 && p < e20) st = { o: 4, key: 'fail', label: 'Below the 20 EMA', cls: 'bad', step: 2, text: `The pullback went too deep: no buy unless it gets back above ${inr(e20)}.` };
    else if (p >= z.low && p <= z.high) st = live
      ? { o: 1, key: 'zone', label: 'In the buy zone: reversal possible', cls: 'good', step: 3, text: `Buy at 3:15-3:25 pm ${sw} if it is still ${num(z.low) === num(z.high) ? `at ${inr(z.low)}` : `between ${inr(z.low)} and ${inr(z.high)}`}, today's low has come down to ${inr(z.touch)} or lower (the dip reached the 10 EMA zone) and the price is in the upper half of today's range.` }
      : { o: 1, key: 'zone', label: 'In the zone', cls: fails.length ? 'warn' : 'good', step: 2, text: `${failTxt}Buy at 3:15-3:25 pm ${sw} only if it is ${num(z.low) === num(z.high) ? `at ${inr(z.low)}` : `between ${inr(z.low)} and ${inr(z.high)}`} then, today's low has come down to ${inr(z.touch)} or lower (the dip reached the 10 EMA zone) and the price is in the upper half of today's range.` };
    else if (p > z.high) { const g = (p / z.high - 1) * 100; st = { o: g <= 2 ? 2 : 3, key: 'ext', label: g <= 2 ? 'Just above the zone' : 'Too high: wait for a dip', cls: g <= 2 ? 'warn' : '', step: 2, text: `${failTxt}${g.toFixed(1)}% above the buy zone. Wait for a dip toward the 10 EMA (${inr(e10)}); no buy up here.` }; }
    else { const g = (z.low / p - 1) * 100; st = { o: 3, key: 'under', label: 'Under the zone', cls: 'warn', step: 2, text: `${failTxt}${g.toFixed(1)}% under the buy zone: it needs to bounce back to ${inr(z.low)} by 3:15 pm ${sw}.` }; }
    // 2.9.158 (owner, 16 Dec 3:16 pm: "buy zone 734-743 but low must touch 752?"; cards still said "reversal possible"
    // for BANCOINDIA / HIKAL after the 3 pm check had ruled them out): once today's live check exists, it decides.
    // darvasList = stocks that can still make the reversal at today's close, with today's zone; darvasSetups = confirmed at 3:15.
    let zl = null;
    const dl = (lv.darvasList || {}).date === today ? (lv.darvasList.rows || []) : null;
    const ds = (lv.darvasSetups || {}).date === today ? (lv.darvasSetups.setups || {}) : {};
    if (dl && live && sw === 'today' && st.key !== 'fail') {
      const row = dl.find(x => x.symbol === r.symbol), cf = ds[r.symbol];
      if (row) zl = { low: num(row.low), high: num(row.high), stop: num(cf ? cf.stop : row.stop), riskPct: num(row.riskPct) };
      if (cf && (!zl || p <= zl.high)) { const ist = new Date(Date.now() + 330 * 60000), shut = ist.getUTCHours() * 60 + ist.getUTCMinutes() > 930;
        st = { o: 0, key: 'zone', label: shut ? 'Was a buy at 3:15 today' : 'Confirmed at 3:15: buy', cls: 'good', step: 3, text: `The 3:15 check passed. ${shut ? 'The buy was' : 'Buy'} 3:15-3:25 pm${zl ? ` between ${inr(zl.low)} and ${inr(zl.high)}` : ''}; stop ${inr(cf.stop)}, sell half at ${inr(cf.halfTarget)}.` }; }
      else if (zl && p >= zl.low && p <= zl.high) st = { o: 1, key: 'zone', label: "In today's buy zone", cls: 'good', step: 3, text: `Buy 3:15-3:25 pm if it is still between ${inr(zl.low)} and ${inr(zl.high)}; stop ${inr(zl.stop)}.` };
      else if (zl && p > zl.high) st = { o: 2, key: 'ext', label: "Above today's zone", cls: 'warn', step: 2, text: `${((p / zl.high - 1) * 100).toFixed(1)}% above today's zone: no buy unless it comes back to ${inr(zl.high)} or lower by 3:25 pm.` };
      else if (zl) st = { o: 3, key: 'under', label: "Under today's zone", cls: 'warn', step: 2, text: `${((zl.low / p - 1) * 100).toFixed(1)}% under today's zone: no buy unless it gets back to ${inr(zl.low)} by 3:25 pm.` };
      else st = { o: 5, key: 'off', label: 'No buy today', cls: '', step: 2, text: "Ruled out at the 3 pm check: today's candle can't make the 10 EMA reversal (it is near the day's low, didn't dip to the 10 EMA zone, or the stop would be more than 5% away)." };
    }
    return { p, live, when, e10, e20, dist, z, zl, hit, ago, fails: live ? [] : fails, ...st };
  }
  function dvCard(r, dv) {
    const x = dvLive(r, dv), z = x.z, chg = x.live ? (x.p / num(r.close) - 1) * 100 : null;
    const steps = [['Breakout', x.hit ? dt(x.hit.date) : ''], ['Pullback to the 10 EMA', ''], ['10 EMA reversal', '3:15 pm']]
      .map(([t, sub], i) => `<span class="st ${i + 1 < x.step ? 'done' : i + 1 === x.step ? 'cur' : ''}">${i + 1 < x.step ? '✓ ' : ''}${t}${sub ? ` <small>${esc(sub)}</small>` : ''}</span>`).join('<span class="arr">›</span>');
    return `<div class="dv-row dvx dvx-${x.key}">
      <div class="dv-top"><b class="dv-name">${esc(r.symbol)}</b>${rsBadge(r.symbol, true)}${ageTag(r)}${rowBadges(r.symbol)}${indTag(r.symbol)}<span class="meta">${esc(r.sector || '')}</span></div>
      <div class="dvx-steps">${steps}</div>
      <div class="dvx-st"><span class="tag ${x.cls}">${esc(x.label)}</span> ${esc(!x.live && x.key === 'zone' && z && z.ok ? (x.fails.length ? `The last close was not a buy: ${x.fails.join('; ')}.` : '') : x.text)}</div>${x.key === 'ext' && x.live && istHM() < 930 ? pauseNote('above') : ''}
      <div class="dvx-grid">
        <span>Breakout</span><span>${x.hit ? `${dt(x.hit.date)}: up ${num(x.hit.changePct).toFixed(1)}%${num(x.hit.volX) ? ` on ${num(x.hit.volX).toFixed(1)}x volume` : ''}${x.ago !== null ? ` · ${x.ago} session${x.ago === 1 ? '' : 's'} ago` : ''}` : '—'}</span>
        <span>Now</span><span><b class="n">${inr(x.p)}</b> <span class="meta">(${esc(x.when)}${chg !== null ? `, ${chg >= 0 ? '+' : ''}${chg.toFixed(1)}% today` : ''})</span> · ${x.dist !== null ? `${Math.abs(x.dist).toFixed(1)}% ${x.dist >= 0 ? 'above' : 'below'} the 10 EMA ${inr(x.e10)}` : ''}</span>
        ${x.zl ? `<span>Today's zone</span><span><b class="n">${inr(x.zl.low)} – ${inr(x.zl.high)}</b> at 3:15-3:25 pm <span class="meta">(from the 3 pm check)</span></span>
        <span>Stop</span><span><b class="n">${inr(x.zl.stop)}</b>${num(x.zl.riskPct) !== null ? ` <span class="meta">(risk up to ${num(x.zl.riskPct).toFixed(1)}%)</span>` : ''}</span>`
        : z && z.ok && x.key !== 'off' ? `<span>Buy zone</span><span>${zoneTxt(z, true)} at 3:15-3:25 pm</span>
        <span>Needs</span><span>today's low at or below <b class="n">${inr(z.touch)}</b> (a dip into the 10 EMA zone) and the price in the upper half of today's range</span>
        <span>Stop</span><span><b class="n">${inr(z.stop)}</b> <span class="meta">(risk up to ${num(z.riskPct).toFixed(1)}% if bought in this zone)</span></span>` : ''}
      </div>${dvChart(r, z)}${dvFlags(r)}</div>`;
  }
  // 2.9.146: price chart on each Darvas watch card, with the buy zone top and the stop. Opens on tap.
  function dvChart(r, z) {
    const it = chartItem(r.symbol);
    if (!it) return '';
    const ok = z && z.ok;
    return `<details class="dvc"><summary>Chart</summary>${chart(it, 100, { entry: ok ? num(z.high) : null, sl: ok ? num(z.stop) : null, mark: null, entryLabel: 'Buy zone top' })}</details>`;
  }
  // ---------- 2.9.168 Setup 2 (owner, 25 Dec: "can't we add things what we need in our webpage?") ----------
  // The trend leaders list from the 25 Dec backtest, for information only: no other tab, buy list, count or alert reads it.
  // Trades typed here stay in this browser ('pead.s2t'); capital and share counts never leave it.
  const S2 = () => (S.data || {}).setup2 || null;
  const s2Rules = () => (S2() || {}).rules || {};
  const s2Trades = () => { const v = store.get('s2t', []); return Array.isArray(v) ? v.filter(t => t && t.s && t.d && num(t.p) && num(t.st) && num(t.st) < num(t.p)) : []; };
  const s2Hm = t => { const [h, m] = String(t || '').split(':').map(Number); return Number.isFinite(h) && Number.isFinite(m) ? `${h % 12 || 12}:${String(m).padStart(2, '0')} ${h < 12 ? 'am' : 'pm'}` : ''; };   // IST clock
  const s2Quote = sym => { const lv = S.liveRaw || {}, q = (lv.prices || {})[sym];
    if (!q || !num(q[0]) || !lv.generatedAt || new Date(Date.parse(lv.generatedAt) + 330 * 60000).toISOString().slice(0, 10) !== istDate()) return null;
    return { p: num(q[0]), prev: num(q[1]), at: s2Hm(new Date(Date.parse(lv.generatedAt) + 330 * 60000).toISOString().slice(11, 16)) }; };
  const s2Today = () => { const x = (S.liveRaw || {}).setup2, b = S2(); return x && x.date === istDate() && b && String(b.asOf) < x.date ? x : null; };   // the live job's list on today's prices
  // price, stop, R, +1R and shares for a buy now. Lows = the last 4 sessions plus today's, once there is a price from a later session.
  function s2Levels(r, now) {
    const b = S2(), ru = s2Rules(), q = !now && b && String(b.asOf) < istDate() ? s2Quote(r.symbol) : null;
    const t = q ? ((s2Today() || {}).rows || []).find(x => x.symbol === r.symbol) : null;
    const p = q ? q.p : num(r.close), all = (r.lows || []).map(num).filter(v => v), low4 = all.slice(1);
    const tl = t && t.lows ? num(t.lows[t.lows.length - 1]) : null, lows = q ? [...low4, tl === null ? p : Math.min(tl, p)] : all;
    if (!p || !lows.length) return null;
    const lo = Math.min(...lows), st = Math.min(lo, p * (1 - (num(ru.minRisk) ?? 3) / 100)), R = p - st, g = (S.data || {}).market || {};
    const { cap, rk } = riskSet(), f = num(g.riskFactor) ?? 0, own = num(store.get('pcap', null)), top = own === null ? num(ru.capPct) ?? 18 : Math.min(own, num(ru.capPct) ?? 18);
    const byR = cap && rk && f ? Math.floor(cap * rk * f / 100 / R) : 0, byC = cap ? Math.floor(cap * top / 100 / p) : 0, qty = Math.min(byR, byC);
    return { p, st, R, lo, three: st < lo, risk: R / p * 100, one: p + R, qty, top, capped: byC < byR, live: !!q, at: q ? q.at : null, lowKnown: !q || tl !== null, chg: q && q.prev ? (p / q.prev - 1) * 100 : null };
  }
  const s2Held = sec => { const own = (S.data.positions || []).filter(p => p.sector === sec).map(p => p.symbol); return [...new Set([...own, ...s2Trades().filter(t => t.sec === sec).map(t => t.s)])]; };
  // each check: [ok, name, value]; the page judges what changes on the device (sector held, price now)
  function s2Checks(r, L) {
    const b = S2(), ru = s2Rules(), out = [], sv = r.surveillance, nr = r.nextResult, days = resDays(nr);
    out.push([!!r.indOk, 'Industry', num(r.indRank) === null ? `${r.industry || 'Industry'} has no rank (under 3 liquid stocks)` : `${r.industry}, rank ${r.indRank} of ${b.nInd} (needs 1 to ${b.indMax})`]);
    out.push([num(r.to20) !== null && num(r.to20) >= ru.liqCr && num(r.prevClose) >= ru.minPrice, 'Turnover', `₹${num(r.to20) === null ? '—' : num(r.to20) >= 100 ? Math.round(num(r.to20)).toLocaleString('en-IN') : num(r.to20).toFixed(1)} Cr a day (needs ${ru.liqCr})${num(r.prevClose) < ru.minPrice ? `, price under ₹${ru.minPrice}` : ''}`]);
    out.push([!!L && L.risk <= ru.maxRisk, 'Stop distance', L ? `${L.risk.toFixed(L.risk > ru.maxRisk && L.risk < ru.maxRisk + 0.1 ? 2 : 1)}% (limit ${ru.maxRisk}%)` : 'no price']);
    const bd = num(r.band), lock = L && L.live ? L.chg !== null && bd && L.chg >= bd - 0.15 : !!r.circuit;
    out.push([!lock, 'Upper circuit', lock ? 'locked, you may not get shares' : `not locked${bd ? ` (limit ${bd}% a day)` : ''}`]);
    const lb = num(r.lastBuy);
    out.push([lb === null || lb >= ru.gap, 'First signal', lb === null || lb >= ru.gap ? `none in the ${ru.gap} sessions before` : `it gave one ${lb} session${lb === 1 ? '' : 's'} earlier`]);
    out.push([!sv, 'Exchange caution', sv ? sv.tags.join(', ') : 'none']);
    const soon = nr && days !== null && (num(nr.sessions) !== null ? num(nr.sessions) <= ru.resultDays : days <= 7);
    out.push([!soon, 'Results', nr && days !== null ? `${dt(nr.date)}, in ${days} day${days === 1 ? '' : 's'}` : 'no date announced yet']);
    const h = s2Held(r.sector).filter(s => s !== r.symbol), own = (S.data.positions || []).some(p => p.symbol === r.symbol) || s2Trades().some(t => t.s === r.symbol);
    out.push([!h.length && !own, 'Your sectors', own ? 'you already hold this stock' : h.length ? `you hold ${h.join(', ')} in ${r.sector}` : `no open trade in ${r.sector || 'this sector'}`]);
    return out;
  }
  const s2Joined = r => `${r.atLeast ? 'On the list since before' : 'Joined'} ${dt(r.joined)}`;
  function s2Card(r, now) {
    const L = s2Levels(r, now), ck = s2Checks(r, L), k = 's2b:' + r.symbol, op = S.open.has(k), g = (S.data || {}).market || {}, bear = !(num(g.riskFactor) > 0);
    const tk = 's2m:' + r.symbol + ':' + r.joined, seen = !!store.get(tk, false), lv = (l, v, c = '') => `<div class="lv ${c}"><span>${l}</span><b>${v}</b></div>`;
    return `<article class="card s-go s2c"><div class="head"><div><h2 class="sym">${esc(r.symbol)}</h2><div class="co">${esc(r.name || '')}</div></div><span class="tag go">${now ? 'New today' : `New on ${dt(r.joined)}`}</span></div>
      ${L ? `<div class="t-key">${lv(now ? 'Price now' : L.live ? 'Price (live)' : 'Close', inr(L.p))}${lv('Stop', inr(L.st), 's')}${lv('Risk a share', inr(L.R))}${lv('+1R', inr(L.one))}</div>
      <p class="s2-q">${bear ? '<b>No buying in a bear market.</b>' : L.qty >= 1 ? `<b>${L.qty.toLocaleString('en-IN')} shares</b>, about ${inr(L.qty * L.p, 0)}. You lose ${inr(L.qty * L.R, 0)} plus costs at the stop${L.capped ? `. Held to ${L.top}% of your capital` : ''}.` : 'Your capital setting is too small for one share.'}</p>
      <p class="meta">${L.three ? `The 5-day low ${inr(L.lo)} is closer than 3%, so the stop is 3% below the price.` : `The stop is the 5-day low.`}${!L.lowKnown ? ` If today's low is under ${inr(L.lo)}, use today's low.` : ''}${L.live ? ` Live price at ${esc(L.at)}.` : now ? '' : ' Work it out again from the price when you buy.'}</p>` : ''}
      <ul class="s2-ck">${ck.map(c => `<li class="${c[0] ? 'ok' : 'no'}"><i aria-hidden="true">${c[0] ? '✓' : '✗'}</i><span><b>${esc(c[1])}:</b> ${esc(c[2])}</span></li>`).join('')}</ul>
      <button type="button" class="s2-m${seen ? ' on' : ''}" data-act="s2-seen" data-k="${esc(tk)}" aria-pressed="${seen}"><i aria-hidden="true">${seen ? '✓' : ''}</i><span>${seen ? 'You checked its sector on ScreeningMantis' : 'By hand: is its sector in the first 22 on ScreeningMantis? Tap once checked'}</span></button>
      <button type="button" class="more-btn" data-act="tog" data-k="${esc(k)}" aria-expanded="${op}">${op ? 'Cancel' : 'I bought this'}</button>${op ? s2Form(r, L) : ''}</article>`;
  }
  function s2Form(r, L) {
    return `<div class="s2-f"><label>Price paid <input class="n" type="number" step="0.05" min="0" inputmode="decimal" data-f="p" value="${L ? L.p.toFixed(2) : ''}"></label><label>Stop <input class="n" type="number" step="0.05" min="0" inputmode="decimal" data-f="st" value="${L ? L.st.toFixed(2) : ''}"></label><label>Bought on <input class="n" type="date" max="${istDate()}" data-f="d" value="${istDate()}"></label>
      <button type="button" data-act="s2-save" data-sym="${esc(r.symbol)}" data-sec="${esc(r.sector || '')}">Save on this phone</button><p class="meta warn-t" data-f="msg"></p></div>`;
  }
  // The exit line as tested: the stop until a close at +1R; from then the higher of cost and (highest close since the buy - 3 x ATR 14)
  function s2Exit(t) {
    const b = S2(), x = ((b || {}).exit || {})[t.s], e = num(t.p), st = num(t.st), R = e - st;
    if (!x || !b) return { none: true, e, st, R };
    const q = String(b.asOf) < istDate() ? s2Quote(t.s) : null, last = x.hi[x.hi.length - 1] || [], p = q ? q.p : num(last[1]), after = (a, d) => (a || []).find(z => z[0] > d) || null;
    const hi = after(x.hi, t.d), lo = after(x.lo, t.d), best = Math.max(e, hi ? num(hi[1]) : e, q ? p : e), armed = best >= e + R - 1e-9;
    const trail = best - (num(s2Rules().atrX) || 3) * num(x.a), line = armed ? Math.max(e, trail) : st;
    const o = { e, st, R, p, live: !!q, at: q ? q.at : null, asOf: b.asOf, atr: num(x.a), best, bestAt: hi && num(hi[1]) === best ? hi[0] : null, armed, line, one: e + R, r: (p - e) / R, how: !armed ? 'stop' : trail > e ? 'trail' : 'cost' };
    const dip = armed && hi ? after(x.lo, hi[0]) : null;
    o.fresh = t.d >= (q ? istDate() : b.asOf);                                   // no close since the buy yet
    if (!o.fresh && lo && num(lo[1]) < st) o.broke = [lo[0], 'your stop'];
    else if (dip && num(dip[1]) < e && num(hi[1]) >= e + R) o.broke = [dip[0], 'your buying price after +1R'];
    o.sell = !o.fresh && (!!o.broke || p < line);
    return o;
  }
  function s2Trade(t, rec) {
    const o = s2Exit(t), k = 's2x:' + (t.id || t.s), ask = S.open.has(k), lv = (l, v, c = '') => `<div class="lv ${c}"><span>${l}</span><b>${v}</b></div>`;
    const head = o.none ? ['No price', 'warn', 'This stock is not in the last scan, so its line cannot be worked out.']
      : o.broke ? ['Sell', 'bad', `It closed below ${o.broke[1]} on ${dt(o.broke[0])}. Sell all of it at 3:15 to 3:25 pm.`]
      : o.sell && o.live ? ['Sell at 3:15', 'bad', `The price is below the line. If it still is at 3:15 pm, sell all of it by 3:25.`]
      : o.sell ? ['Sell', 'bad', `It closed below the line on ${dt(o.asOf)}. Sell all of it at the next session.`]
      : o.fresh ? ['Hold', 'good', 'The first check is at 3:15 pm on the next trading day.'] : ['Hold', 'good', `It is ${((o.p - o.line) / o.p * 100).toFixed(1)}% above the line.`];
    const how = o.none ? '' : o.how === 'stop' ? `The line is your stop. It moves up to ${inr(o.e)} after a close at ${inr(o.one)} or higher.` : o.how === 'cost' ? `It has closed at +1R, so the line is the price you paid.` : `The line is the highest close since you bought, ${inr(o.best)}, minus 3 × ATR.`;
    return `<article class="card s2c ${head[1] === 'bad' ? 's-no' : 's-go'}"><div class="head"><div><h2 class="sym">${esc(t.s)}</h2><div class="co">Bought ${dt(t.d)} at ${inr(t.p)}</div></div>${o.none ? '' : `<div class="score"><div class="v ${cls(o.r)}">${o.r >= 0 ? '+' : '−'}${Math.abs(o.r).toFixed(1)}R</div></div>`}</div>
      <p class="t-act"><b class="act ${head[1]}">${head[0]}</b> <span class="meta">${head[2]}</span></p>
      ${o.none ? '' : `<div class="t-key">${lv("Today's line", inr(o.line), 's')}${lv(o.live ? 'Price (live)' : 'Close', inr(o.p))}${lv('+1R', inr(o.one))}${lv('ATR 14', inr(o.atr))}</div><p class="meta">${how}${o.how === 'stop' ? '' : ` Your first stop was ${inr(o.st)}.`}${o.live ? ` Live price at ${esc(o.at)}.` : ''}</p>`}
      ${rec ? '' : `<button type="button" class="linkbtn s2-rm" data-act="s2-del" data-id="${esc(t.id)}">${ask ? 'Tap again to remove it from this phone' : 'Sold it, or typed it wrong? Remove'}</button>`}</article>`;
  }
  const s2Rec = () => (S.data.positions || []).filter(p => /\bsetup ?2\b/i.test(String(p.setup || '')) || p.strategy === 'SETUP2').map(p => ({ s: p.symbol, d: p.entryDate, p: costOf(p), st: num(p.initialStop) }));
  function s2Split(rows, now) {
    const out = { fresh: [], old: [], fail: [] };
    rows.forEach(r => { const L = s2Levels(r, now), bad = s2Checks(r, L).filter(c => !c[0]); (bad.length ? out.fail : r.days === 1 ? out.fresh : out.old).push(bad.length ? { r, bad } : r); });
    return out;
  }
  const s2Day = d => { const x = new Date(String(d) + 'T00:00:00'); return Number.isNaN(+x) ? '' : `${x.toLocaleDateString('en-IN', { weekday: 'short' })} ${dt(d)}`; };
  const s2When = b => { const t = istDate(), d = b.buyOn;
    return !d ? 'Buy window: the next trading day, 3:15 to 3:25 pm.' : d > t ? `Buy window: ${s2Day(d)}, 3:15 to 3:25 pm.` : d < t || istHM() >= 930 ? `The buy window for these names was ${d === t ? 'today' : s2Day(d)}, 3:15 to 3:25 pm.` : 'Buy window: today, 3:15 to 3:25 pm.'; };
  function viewSetup2() {
    const b = S2(), g = (S.data || {}).market || {}, gz = GZ[g.regime], { cap, rk } = riskSet(), f = num(g.riskFactor) ?? 0, own = s2Trades(), rec = s2Rec();
    if (!b || !b.rows) return '<div class="empty">The Setup 2 list appears after the next data run.</div>';
    const used = new Set([...(S.data.positions || []).map(p => p.symbol), ...own.map(t => t.s)]).size, full = num(g.maxTrades) !== null && used >= g.maxTrades;
    const head = `<section class="card s2-top"><h3>Setup 2: trend leaders</h3><p>${gz ? `<span class="dot ${gz[1]}"></span><b>${gz[0]} market:</b> ${f > 0 ? `risk ${(rk * f).toFixed(2).replace(/\.?0+$/, '')}% a trade${cap ? ` (${inr(cap * rk * f / 100, 0)})` : ''}, ${used} of ${g.maxTrades} places used.${full ? ' <b>No free place.</b>' : ''}` : '<b>buy nothing.</b>'}` : 'The market gauge appears after the next data run.'}</p>
      <p class="meta">For information only. Your PEAD and Darvas rules, buy list and alerts don't use this list. In the 2019 to 2026 test it made 24.2% a year against 28.3% for your current system, and 14.7% against 27.4% since 2024. About 6 in 10 of its trades lost.</p></section>`;
    const trades = own.length || rec.length ? `<h3 class="s2-h">Your Setup 2 trades</h3><div class="grid">${rec.map(t => s2Trade(t, true)).join('')}${own.map(t => s2Trade(t)).join('')}</div>${own.length ? '<p class="meta">These trades are saved on this phone only, and no phone alert covers them. Look here at 3:15 pm each trading day.</p>' : ''}` : '';
    // 2.9.173 (owner, 26 Dec: "same sector but not showing price and buying range"): a name your checks skip keeps its price and stop
    const failRow = ({ r, bad }, now) => { const L = s2Levels(r, now);
      return `<div class="dv-row held-row"><div class="dv-top"><b class="dv-name">${esc(r.symbol)}</b><span class="tag bad">Skip</span><span class="meta">${r.days === 1 ? 'new' : s2Joined(r).toLowerCase()}</span></div>${L ? `<div class="dv-line">${now ? 'Price now' : L.live ? 'Price (live)' : 'Close'} <b class="n">${inr(L.p)}</b> · stop <b class="n">${inr(L.st)}</b> <span class="meta">(${L.risk.toFixed(1)}% away)</span></div>` : ''}<ul class="s2-ck">${bad.map(c => `<li class="no"><i aria-hidden="true">✗</i><span><b>${esc(c[1])}:</b> ${esc(c[2])}</span></li>`).join('')}</ul></div>`; };
    const fold = (list, title, now) => list.length ? `<details class="dv-day s2-fold"><summary><b>${title}</b></summary><div class="dv-list fail-list">${list.map(z => failRow(z, now)).join('')}</div></details>` : '';
    const t = s2Today(); let nowHtml = '';
    if (t) {
      const y = s2Split((t.rows || []).filter(r => r.days === 1), true);
      nowHtml = `<h3 class="s2-h">Joining today <span class="tag warn">Provisional, ${esc(s2Hm(t.at))} prices</span></h3><p class="meta">The list if the market closed at these prices. On 8 past days, 50 of the 53 names shown at about 3:13 pm were still right at the close, and it missed 8 of 58.</p>${y.fresh.length ? `<div class="grid">${y.fresh.map(r => s2Card(r, true)).join('')}</div>` : '<div class="empty">No new name passes every check at these prices.</div>'}${fold(y.fail, `${y.fail.length} joining, but your checks skip them`, true)}`;
    }
    const x = s2Split(b.rows), day = dt(b.asOf);
    const list = `<h3 class="s2-h">New at the ${day} close${b.provisional ? ' <span class="tag warn">Early close</span>' : ''}</h3>${x.fresh.length ? `<p class="meta">${s2When(b)} ${x.fresh.length > 1 ? 'The smallest stop distance is first.' : ''}</p><div class="grid">${x.fresh.map(r => s2Card(r)).join('')}</div>` : '<div class="empty">No new name passes every check. That is a normal evening, and there is nothing to buy.</div>'}`;
    const old = x.old.length ? `<h3 class="s2-h">Joined earlier</h3><p class="meta">These pass too, but the test bought only on a stock's first day, so they are not new buys.</p><div class="dv-list">${x.old.map(r => `<div class="dv-row"><div class="dv-top"><b class="dv-name">${esc(r.symbol)}</b><span class="meta">${esc(r.industry || '')}</span><span class="dv-px n">${inr(r.close)}</span></div><div class="dv-sub">${s2Joined(r)}, ${r.days} sessions on the list. Stop distance ${num(r.riskPct) === null ? '—' : num(r.riskPct).toFixed(1) + '%'}.</div></div>`).join('')}</div>` : '';
    const about = hint(`<p><b>On the list:</b> the price is above its 10, 20, 50 and 200 EMA in that order, its short-term strength against the NIFTY 500 beat 80 of 100 stocks today and 5 sessions ago, and all 7 Stage 2 signs hold.</p><p><b>Tested checks:</b> industry in the top 40%, ₹5 crore a day, stop within 10%, no upper circuit, no signal in the 10 sessions before. <b>Added for safety, not tested:</b> exchange caution, results within 5 sessions, one trade a sector.</p><p><b>Different from ScreeningMantis:</b> its formulas are not published, so its list is longer and the names differ. The industry rank here is your scanner's. Its own sector ranking has to be checked by hand.</p><p><b>Buying a day later</b> made 22.2% a year in the test, against 24.2% for the same day's close.</p>`, 'How the list is made');
    return head + trades + nowHtml + list + fold(x.fail.filter(z => z.r.days === 1), `${x.fail.filter(z => z.r.days === 1).length} new, but your checks skip them`) + old + fold(x.fail.filter(z => z.r.days > 1), `${x.fail.filter(z => z.r.days > 1).length} joined earlier, your checks skip them`) + about;
  }

  // ---------- 2.9.169 New-listing box breakouts (owner-approved 25 Dec 2026: "Go for it") ----------
  // Engine: pead_plus.NEWLIST / newlist_row, page block newListings (built on the last close); live job: live.json
  // newListings.hits (box highs crossed today). A trade bought here follows the PEAD exit once it is in My trades.
  const NL = () => (S.data || {}).newListings || null;
  const nlLive = () => { const x = (S.liveRaw || {}).newListings, b = NL(); return x && x.date === istDate() && b && x.asOf === b.asOf ? x : null; };
  function nlSize(p, st) {
    const g = (S.data || {}).market || {}, { cap, rk } = riskSet(), f = num(g.riskFactor) ?? 0, own = num(store.get('pcap', null)), top = own === null ? 18 : Math.min(own, 18), R = p - st;
    if (!(R > 0)) return null;
    const byR = cap && rk && f ? Math.floor(cap * rk * f / 100 / R) : 0, byC = cap ? Math.floor(cap * top / 100 / p) : 0;
    return { qty: Math.min(byR, byC), R, capped: byC < byR, top, bear: !(f > 0) };
  }
  const nlTag = r => r.kind === 'listing-high' ? '<span class="tag go">Listing-day high</span>' : '<span class="tag">Box</span>';
  // 2.9.182: what skips this one stock (held already, its sector held, exchange block); the market and the places count for all
  const nlSkip = r => { const l = nlLimits(r); return l.held ? ['you already hold it'] : l.stops.filter(t => /^(you already hold|the exchange blocks)/.test(t)); };
  const nlReady = (b = NL()) => b && b.rows ? b.rows.filter(r => r.status === 'waiting' && r.liquid && !nlSkip(r).length) : [];
  const nlWarn = r => [r.marketOk === false ? 'market filter off' : '', ...nlSkip(r), r.surveillance && r.surveillance.level !== 'BLOCK' ? 'exchange caution' : '', !r.liquid ? `₹${num(r.to20).toFixed(1)} Cr a day (needs ${(NL().rules || {}).liqCr || 5})` : ''].filter(Boolean);
  // 2.9.170: one simple table (owner, 25 Dec: "very messy"). Tap a row for the box and the dates.
  const nlP = v => num(v) >= 1000 ? inr(v, 0) : inr(v);
  const nlQ = sym => s2Quote(sym);                                   // 2.9.173 live price (today's live.json), else null
  const nlAway = r => { const q = nlQ(r.symbol), p = q ? q.p : num(r.close); if (!(p > 0) || !(num(r.buy) > 0)) return '—'; if (q && p >= num(r.buy)) return '<b class="up">Crossed</b>'; const a = (num(r.buy) / p - 1) * 100; return `${a >= 0 ? '+' : ''}${a.toFixed(1)}%`; };
  const nlRow = (cells, det, cls = '') => `<details class="nl-r ${cls}"><summary>${cells.map((c, i) => `<span class="${i ? 'n' : 'nl-s'}">${c}</span>`).join('')}</summary><div class="nl-d">${det}</div></details>`;
  const nlHead = cols => `<div class="nl-h">${cols.map((c, i) => `<span class="${i ? 'n' : ''}">${c}</span>`).join('')}</div>`;
  const nlQty = (p, st) => { const z = nlSize(num(p), num(st)); return !z || z.bear ? '—' : z.qty >= 1 ? z.qty.toLocaleString('en-IN') : '—'; };
  // 2.9.172: candles since listing (last 60 sessions) with the buy line (box high), the stop and the box shaded.
  function nlChart(r, box, buy, stop) {
    const ch = r.chart; if (!ch || !ch.c || ch.c.length < 2) return '';
    const n = ch.c.length, W = 320, H = 150, P = 4, lv = [buy, stop, r.listHigh].map(num).filter(x => x > 0);
    const hi = Math.max(...ch.h, ...lv), lo = Math.min(...ch.l, ...lv), sp = (hi - lo) || 1, y = v => P + (hi - v) / sp * (H - 2 * P), step = (W - 50) / n, bw = Math.max(1.5, step * 0.6);
    let g = '';
    if (box && box.days) { const x0 = (n - box.days) * step; g += `<rect x="${x0.toFixed(1)}" y="${y(box.high).toFixed(1)}" width="${(box.days * step).toFixed(1)}" height="${Math.max(1, y(box.low) - y(box.high)).toFixed(1)}" fill="var(--act-bg)" opacity=".8"/>`; }
    for (let i = 0; i < n; i++) {
      const o = ch.o[i], c = ch.c[i], x = i * step + step / 2, col = c >= o ? 'var(--gain)' : 'var(--loss)';
      g += `<line x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${y(ch.h[i]).toFixed(1)}" y2="${y(ch.l[i]).toFixed(1)}" stroke="${col}" stroke-width="1"/><rect x="${(x - bw / 2).toFixed(1)}" y="${y(Math.max(o, c)).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, Math.abs(y(o) - y(c))).toFixed(1)}" fill="${col}"/>`;
    }
    const line = (v, col, lab, dash) => num(v) > 0 ? `<line x1="0" x2="${W - 50}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}" stroke="${col}" stroke-width="1.2" stroke-dasharray="${dash}"/><text x="${W - 47}" y="${(y(v) + 4).toFixed(1)}" font-size="10" fill="${col}">${lab}</text>` : '';
    g += line(r.listHigh, 'var(--ink-3)', 'Day 1 high', '2 3') + line(stop, 'var(--loss)', 'Stop', '4 3') + line(buy, 'var(--act)', 'Buy', '5 3');
    const tv = `https://in.tradingview.com/chart/?symbol=NSE%3A${encodeURIComponent(r.symbol)}`;
    return `<svg class="nl-ch" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(r.symbol)} daily chart">${g}</svg><div class="nl-chl">${ch.start ? `Last ${n} sessions` : 'Since listing'} · <a href="${tv}" target="_blank" rel="noopener">Open in TradingView</a></div>`;
  }
  // 2.9.180 (owner, 30 Dec 2026: "Yes"): when anchor investors may sell. row.lockin = {allot, d30, d90} from the engine (allotment
  // date read from the company's notice on NSE, the two dates counted from it). Display only: no rule, rank, alert or size reads it.
  const NL_LOCK = { n30: 479, dn30: 63, d30: 0.7, n90: 266, dn90: 71, d90: 1.3, d90w: 2.0 };
  const nlLockTxt = r => { const k = r.lockin, t = istDate(); if (r.noAnchor) return 'No anchor shares found in its allotment notice, so no 30 or 90-day date.'; if (!k) return ''; const w = d => (d < t ? 'since' : 'from');
    return `<b>Lock-in:</b> half the anchor shares can be sold ${w(k.d30)} ${dt(k.d30)} (30 days), the rest ${w(k.d90)} ${dt(k.d90)} (90 days). Counted from the ${dt(k.allot)} allotment.`; };
  // the expiries from 7 days back to 21 days ahead, soonest first
  const nlLockSoon = (rows, today, held = new Set()) => rows.flatMap(r => !r.lockin || !(r.liquid || held.has(r.symbol)) ? [] : [['30 days', r.lockin.d30], ['90 days', r.lockin.d90]].map(([k, d]) => ({ r, k, d, n: Math.round((Date.parse(d) - Date.parse(today)) / 864e5) })))
    .filter(x => x.n >= -7 && x.n <= 21).sort((a, b) => (a.n < 0) - (b.n < 0) || (a.n < 0 ? b.n - a.n : a.n - b.n) || (a.r.symbol < b.r.symbol ? -1 : 1));
  function nlLockHtml(rows) {
    const all = rows.filter(r => r.lockin); if (!all.length) return '';
    const held = new Set(nlOpen().keys()), soon = nlLockSoon(rows, istDate(), held), L = NL_LOCK, none = rows.filter(r => !r.lockin && !r.noAnchor && r.status !== 'old').map(r => r.symbol).sort();
    const ago = n => n === 0 ? 'today' : n > 0 ? `${n} day${n === 1 ? '' : 's'}` : `${-n} ago`;
    return `<h3 class="s2-h" id="nl-lock">Lock-in dates coming up <span class="tag">${soon.length}</span></h3><p class="meta">From these dates anchor investors can sell. A warning to look at, not a buy or sell rule.</p>`
      + (soon.length ? `<div class="nl-t nl-lk">${nlHead(['Stock', 'Can sell from', 'Lock-in', 'In'])}${soon.map(x => nlRow([`${esc(x.r.symbol)}${held.has(x.r.symbol) ? ' <span class="tag go">Held</span>' : ''}`, dt(x.d), x.k, ago(x.n)], `${x.r.name ? `<b>${esc(x.r.name)}</b> ` : ''}${nlLockTxt(x.r)}`)).join('')}</div>` : '<div class="empty">None in the next 3 weeks.</div>')
      + `<details class="dv-day s2-fold"><summary><b>All lock-in dates (${all.length})</b></summary><div class="nl-t nl-lk">${nlHead(['Stock', 'Allotted', '30 days', '90 days'])}${[...all].sort((a, b) => (a.lockin.d90 < b.lockin.d90 ? 1 : -1)).map(r => nlRow([esc(r.symbol), dt(r.lockin.allot), dt(r.lockin.d30), dt(r.lockin.d90)], `${r.name ? `<b>${esc(r.name)}</b> ` : ''}${nlLockTxt(r)}`)).join('')}</div>${none.length ? `<p class="meta">No date yet, its allotment notice was not found or not clear: ${none.map(esc).join(', ')}.</p>` : ''}</details>`
      + hint(`<p>The allotment date is read from each company's own notice on NSE. The 30 and 90-day dates are <b>counted</b> from it, so treat them as estimates: the notice does not print them. A holiday moves the date to the next trading day.</p><p><b>Past new listings</b> (2018 to 2 Dec 2026, against NIFTY 500): on the 90-day date ${L.dn90} in 100 fell, by ${L.d90.toFixed(1)}% on average and ${L.d90w.toFixed(1)}% four sessions later (${L.n90} cases). On the 30-day date ${L.dn30} in 100 fell, by ${L.d30.toFixed(1)}% on average (${L.n30} cases), and most of it came back in two weeks.</p><p>Skipping buys just before these dates did not improve the results, so no rule uses them.</p>`, 'What the dates mean');
  }
  const nlInfo = (r, box) => [r.name ? `<b>${esc(r.name)}</b>` : '', r.listed ? `Listed ${dt(r.listed)} (${r.age} sessions ago).` : '',
    nlSec(r) ? `Sector: ${esc(nlSec(r))}.` : 'Sector not in the data: check that you hold nothing similar.',
    box ? `Box ${inr(box.low)} to ${inr(box.high)}, ${box.days} days.` : '', r.kind === 'listing-high' ? 'Box high = listing-day high, after quiet days.' : '',
    nlLockTxt(r), nlWarn(r).length ? `<span class="warn-t">Check: ${esc(nlWarn(r).join('; '))}.</span>` : ''].filter(Boolean).join(' ');
  // 2.9.175 (owner, 26 Dec): listings that went above their box, or the previous day's high, and closed back below it.
  // A watch list from the bars the page already has: no signal, alert, count or size reads it. NL_FAIL = the study of
  // research/lab/newlist_failed/ (NSE mainboard listings Mar 2018 - 2 Dec 2026, 0.6% cost, 5% stop, PEAD exit).
  const NL_FAIL = { n: 690, again: 34, closeOver: 18, trades: 233, r: 0.59, recN: 144, rec: 0.33, boxR: 0.45, boxRec: 0.11, near: 2, pdN: 6119, pd: 0.05, all: 0.13 };
  const nlBar = r => { const c = r.chart, n = c && c.c ? c.c.length : 0; return n > 1 ? { h: num(c.h[n - 1]), c: num(c.c[n - 1]), ph: num(c.h[n - 2]) } : null; };
  // closed at or under the box high it crossed; a 3%+ gap open that already has its next buy order stays in that table
  const nlFell = r => !!(r.liquid && r.today && r.today.box && nlBar(r) && num(r.close) <= num(r.today.box.high) && (r.status === 'today' || r.status === 'nobox'));
  const nlUnder = r => (1 - num(r.close) / num(r.today.box.high)) * 100;
  const nlMissHigh = r => { const b = nlBar(r); return !!(r.liquid && b && r.status !== 'old' && !(r.today && r.today.box) && b.h > b.ph && b.c <= b.ph); };
  // 2.9.176 (owner, 26 Dec: "make it properly in my web page so that I can add those whenever it crosses next time"):
  // the level, stop and shares to order, whether it crossed today (live.json newListings.watch, about every 5 minutes),
  // which of your limits skip it, and "I bought this". Bought ones stay in this browser ('pead.nlt') with the PEAD exit
  // line. Not a buy rule: no engine signal, alert, official count or live record reads any of it.
  const nlTrades = () => { const v = store.get('nlt', []); return Array.isArray(v) ? v.filter(t => t && t.s && t.d && num(t.p) && num(t.st) && num(t.st) < num(t.p)) : []; };
  const nlSec = r => { const ok = v => v && !/^[-—]$/.test(String(v).trim()) ? v : null; if (ok(r.sector)) return r.sector; const it = (S.data.items || []).find(x => x.symbol === r.symbol); return it ? ok(P(it).sectorKey) || ok(it.sector) : null; };
  const nlOpen = () => { const m = new Map(); (S.data.positions || []).forEach(p => m.set(p.symbol, p.sector)); [...s2Trades(), ...nlTrades()].forEach(t => { if (!m.has(t.s)) m.set(t.s, t.sec || null); }); return m; };
  // your own limits on this stock: stops = the rule says skip, notes = look first
  function nlLimits(r) {
    const b = NL() || {}, g = (S.data || {}).market || {}, open = nlOpen(), sec = nlSec(r), sv = r.surveillance, mx = num(g.maxTrades), out = { stops: [], notes: [], held: open.has(r.symbol) };
    if (b.market && b.market.ok === false) out.stops.push('the market filter is off');
    if (num(g.riskFactor) === 0) out.stops.push('no buying in a bear market');
    if (sv && sv.level === 'BLOCK') out.stops.push(`the exchange blocks new buys (${(sv.tags || []).join(', ') || 'surveillance'})`);
    const same = sec ? [...open].filter(([s, x]) => x === sec && s !== r.symbol).map(([s]) => s) : [];
    if (same.length) out.stops.push(`you already hold ${same.join(', ')} in ${sec} (one trade per sector)`);
    if (!out.held && mx !== null && open.size >= mx) out.stops.push(`all ${mx} trade places are used`);
    if (sv && sv.level !== 'BLOCK') out.notes.push(`Exchange caution: ${(sv.tags || []).join(', ')}.`);
    if (!sec) out.notes.push('Its sector is not in the data: check that you hold nothing similar.');
    return out;
  }
  const nlNext = () => { const b = NL() || {}, s = S2(), d = s && s.asOf === b.asOf && s.buyOn ? s.buyOn : null; return d && d > String(b.asOf) ? d : null; };
  // where a watched stock is now: wait | crossed | back (crossed, now under the level) | gap | no (session over, no cross)
  function nlState(r) {
    const lv = nlLive(), x = lv && lv.watch ? lv.watch[r.symbol] : null, over = !!lv && istHM() >= 930;
    if (x && x.buy && x.gap) return { k: 'gap', x, at: lv.at };
    if (x && x.buy) return { k: num(x.price) > num(x.level) ? 'crossed' : 'back', x, at: lv.at, over };
    if (x) return { k: over ? 'no' : 'wait', x, at: lv.at };
    return { k: 'wait', x: null };
  }
  const nlForm = (r, p, st) => `<div class="s2-f"><label>Price paid <input class="n" type="number" step="0.05" min="0" inputmode="decimal" data-f="p" value="${num(p).toFixed(2)}"></label><label>Stop <input class="n" type="number" step="0.05" min="0" inputmode="decimal" data-f="st" value="${num(st).toFixed(2)}"></label><label>Bought on <input class="n" type="date" max="${istDate()}" data-f="d" value="${istDate()}"></label>
      <button type="button" data-act="nl-save" data-sym="${esc(r.symbol)}" data-sec="${esc(nlSec(r) || '')}">Save on this phone</button><p class="meta warn-t" data-f="msg"></p></div>`;
  function nlFellRow(r, day, short) {
    const bx = r.today.box, hi = nlBar(r).h, s0 = (num(((NL() || {}).rules || {}).stopPct) || 5) / 100, z = nlState(r), x = z.x, lim = nlLimits(r), skip = lim.stops, k = 'nlb:' + r.symbol, op = S.open.has(k);
    const buy = x && x.buy && !x.gap ? num(x.buy) : hi, st = x && x.buy && !x.gap ? num(x.stop) : hi * (1 - s0), nd = nlNext(), when = nd ? s2Day(nd) : 'next session', t = z.at ? s2Hm(z.at) : '', seen = x && x.at ? s2Hm(x.at) : '';
    const tag = z.k === 'crossed' ? '<span class="tag go">Crossed today</span>' : z.k === 'back' ? '<span class="tag warn">Crossed, now back under</span>' : z.k === 'gap' ? '<span class="tag bad">Opened too high</span>' : z.k === 'no' ? '<span class="tag">Did not cross</span>' : `<span class="tag">${x ? 'Not crossed yet' : 'Waiting'}</span>`;
    const now = z.k === 'crossed' ? `<b>Went above ${inr(hi)} today</b>, seen at ${seen}. ${z.over ? 'It was above it at the last price.' : `Now ${inr(x.price)} at ${t}. Your buy-stop has filled, or buy at 3:15 to 3:25 pm if it is still above.`}`
      : z.k === 'back' ? `<b>Went above ${inr(hi)} today</b>, seen at ${seen}, but ${z.over ? 'ended' : 'is now'} back at ${inr(x.price)}. ${z.over ? '' : 'Without a filled order, buy only if it is above again at 3:15 pm.'}`
      : z.k === 'gap' ? `It opened ${num(x.openPct).toFixed(1)}% above the level, so skip it.`
      : z.k === 'no' ? `It stayed under ${inr(hi)} today. The next update moves it to the buy orders if it still has a tight box, or takes it off.`
      : x ? `Now ${inr(x.price)} at ${t}, ${((hi / num(x.price) - 1) * 100).toFixed(1)}% under the level.` : `Watch it on ${when}. The buy price is the ${day} high, ${((hi / num(r.close) - 1) * 100).toFixed(1)}% above the close.`;
    const lev = [`Buy above <b class="n">${inr(hi)}</b>`, `Stop <b class="n">${inr(st)}</b>`, `Shares <b class="n">${nlQty(buy, st)}</b>`, x ? `Now <b class="n">${inr(x.price)}</b>` : `Close <b class="n">${inr(r.close)}</b>`];
    const did = r.today.gap ? `On ${day} it opened ${num(r.today.openPct).toFixed(1)}% above its box, so your rule took no buy.` : `If your ${day} buy-stop was set, it filled at ${inr(r.today.buy)}: you hold it already, with the stop at ${inr(r.today.stop)}.`;
    return `<div class="wrow"${skip.length ? ' data-skip="1"' : ''}><div class="wtop"><b>${esc(r.symbol)}</b>${tag}${resBadge(r.symbol)}</div><div class="wlev">${lev.map(v => `<span>${v}</span>`).join('')}</div>`
      + `${lim.held ? '<div class="wnow"><b>You already hold it.</b></div>' : skip.length ? `<div class="skip-why">Your limits skip it: ${esc(skip.join('; '))}.</div>` : ''}<div class="wnow">${now}${lim.notes.length ? ` ${esc(lim.notes.join(' '))}` : ''}</div>`
      + (short ? '' : `<details class="wmore"><summary>More</summary><div>${nlChart(r, null, hi, st)}Box high ${inr(bx.high)}. ${did} ${nlInfo({ ...r, kind: '' }, bx)}</div></details>`
        + (lim.held ? '' : `<button type="button" class="more-btn" data-act="tog" data-k="${esc(k)}" aria-expanded="${op}">${op ? 'Cancel' : 'I bought this'}</button>${op ? nlForm(r, buy, st) : ''}`)) + '</div>';
  }
  // The PEAD exit on daily closes, as position_view works it out: the stop until a close at +1R, then cost, half under the
  // 10 EMA and the rest under the 20 EMA; from a close at +3R the 20 and 50 EMA. bars = [[date, close]], e0 = EMAs before them.
  function nlPead(t, bars, e0) {
    const e = num(t.p), st = num(t.st), R = e - st, N = [10, 20, 50], em = e0 ? e0.map(num) : [null, null, null], o = { e, st, R, best: null, half: null, out: null, n: 0 };
    for (const [d, c] of bars) {
      N.forEach((n, i) => { em[i] = em[i] === null ? c : em[i] + 2 / (n + 1) * (c - em[i]); });
      if (d < t.d) continue;
      o.n++; o.best = Math.max(o.best ?? c, c); o.last = c; o.at = d;
      const one = o.best >= e + R, wide = o.best >= e + 3 * R, fast = wide ? em[1] : em[0], slow = wide ? em[2] : em[1];
      o.one = one; o.wide = wide; o.rest = one ? Math.max(e, slow) : st; o.fast = one ? Math.max(o.rest, fast) : null;
      o.restName = !one ? 'your stop' : slow > e ? `the ${wide ? 50 : 20} EMA` : 'the price you paid'; o.fastName = `the ${wide ? 20 : 10} EMA`;
      if (c < o.rest) { o.out = { d, c, name: o.restName, line: o.rest }; break; }
      if (one && !o.half && c < o.fast) o.half = { d, c, name: o.fastName };
    }
    if (!o.n) { o.rest = st; o.restName = 'your stop'; }
    return o;
  }
  function nlBars(sym) {
    const b = NL() || {}, r = (b.rows || []).find(x => x.symbol === sym), c = r && r.chart, cal = b.sessions || [];
    const ds = c && c.c ? (c.d || cal.slice(-c.c.length)) : [];
    return ds.length && ds.length === c.c.length && (!c.start || c.e0) ? { bars: ds.map((d, i) => [d, num(c.c[i])]), e0: c.e0 || null } : null;
  }
  // [label, class, sentence] for one trade typed here
  function nlDo(t) {
    const y = nlBars(t.s); if (!y) return { a: ['No price', 'warn', 'This stock is not in the last data run, so its line cannot be worked out. Keep to your stop.'], o: null };
    const o = nlPead(t, y.bars, y.e0), asOf = (NL() || {}).asOf, lv = nlLive(), wx = lv ? ((lv.watch || {})[t.s] || (lv.hits || {})[t.s]) : null, q = String(asOf) < istDate() ? s2Quote(t.s) || (wx && num(wx.price) ? { p: num(wx.price), at: s2Hm(lv.at) } : null) : null;
    const p = q ? q.p : o.last ?? null, live = !!q, halfDue = o.one && !o.half, res = (label, c, txt) => ({ a: [label, c, txt], o, p, live, at: q ? q.at : null });
    if (o.out) return res('Sell all', 'bad', `It closed at ${inr(o.out.c)} on ${dt(o.out.d)}, below ${o.out.name} (${inr(o.out.line)}). Sell all of it at the next 3:15 to 3:25 pm.`);
    if (live && p < o.rest) return res('Sell all at 3:15', 'bad', `It is below ${o.restName} (${inr(o.rest)}). If it still is at 3:15 pm, sell all of it by 3:25.`);
    if (live && halfDue && p < o.fast) return res('Sell half at 3:15', 'warn', `It is below ${o.fastName} (${inr(o.fast)}). If it still is at 3:15 pm, sell half by 3:25.`);
    if (o.half && o.half.d === asOf) return res('Sell half', 'warn', `It closed below ${o.half.name} on ${dt(o.half.d)}. Sell half at the next 3:15 to 3:25 pm.`);
    if (!o.n) return res('Hold', 'good', `Your stop is ${inr(o.st)}. If the price is under it at 3:15 pm, sell.`);
    return res('Hold', 'good', !o.one ? `The stop stays at ${inr(o.st)} until a close at ${inr(o.e + o.R)}.` : `${o.half ? `Half was due on ${dt(o.half.d)}. The rest goes` : `Half goes on a close below ${inr(o.fast)} (${o.fastName}), the rest`} on a close below ${inr(o.rest)} (${o.restName}).`);
  }
  function nlTradeCard(t) {
    const z = nlDo(t), k = 'nlx:' + t.id, ask = S.open.has(k), r = z.p !== null && z.p !== undefined && z.o ? (z.p - z.o.e) / z.o.R : null;
    return `<div class="wrow"><div class="wtop"><b>${esc(t.s)}</b><span class="tag ${z.a[1] === 'good' ? 'go' : z.a[1]}">${z.a[0]}</span></div><div class="wlev">${[`Bought <b class="n">${inr(t.p)}</b> on ${dt(t.d)}`, `Stop <b class="n">${inr(z.o ? z.o.rest : t.st)}</b>`, z.p ? `${z.live ? 'Now' : 'Close'} <b class="n">${inr(z.p)}</b>` : '', r === null ? '' : `<b class="n ${cls(r)}">${r >= 0 ? '+' : '−'}${Math.abs(r).toFixed(1)}R</b>`].filter(Boolean).map(v => `<span>${v}</span>`).join('')}</div><div class="wnow">${z.a[2]}</div>
      <button type="button" class="linkbtn s2-rm" data-act="nl-del" data-id="${esc(t.id)}">${ask ? 'Tap again to remove it from this phone' : 'Sold it, or typed it wrong? Remove'}</button></div>`;
  }
  const nlTradesHtml = () => { const own = nlTrades(); return own.length ? `<h3 class="s2-h">Your new-listing trades <span class="tag">${own.length}</span></h3><div class="dv-list wlist">${own.map(nlTradeCard).join('')}</div><p class="meta">Saved on this phone only, with no phone alert. Look here at 3:15 pm each trading day.</p>` : ''; };
  // how last session's watch ended
  function nlWasHtml(rows) {
    const l = rows.filter(r => r.was && r.liquid); if (!l.length) return '';
    const d = dt((NL() || {}).asOf), end = r => { const w = r.was;
      const next = nlFell(r) ? 'It closed back below its box, so it is on the watch again.' : r.status === 'waiting' && r.liquid ? `It is in the buy orders now, above ${inr(r.buy)}.` : r.status === 'today' ? '' : 'It has no tight box now, so it is off the list.';
      return w.gap ? `opened 3% or more above ${inr(w.level)} on ${d}: no buy. ${next}` : w.crossed ? `crossed ${inr(w.level)} on ${d} and closed at ${inr(w.close)}. ${next}` : `did not cross ${inr(w.level)} on ${d}. ${next}`; };
    return `<details class="dv-day s2-fold"><summary><b>How the ${dt(l[0].was.date)} watch ended (${l.length})</b></summary><div class="dv-list wlist">${l.map(r => `<div class="wrow"><div class="wnow"><b>${esc(r.symbol)}</b> ${end(r)}</div></div>`).join('')}</div></details>`;
  }
  // 2.9.179: the next step for a listing too new for a box (fewer than 3 sessions). Same test as newlist_box for its first box.
  const nlYoungNote = (r, ru = {}) => {
    const bm = ru.boxMin || 3, w = ru.widthPct || 15, n = num(r.age) || 0, hi = num(r.high), floor = hi / (1 + w / 100);
    const ls = (r.chart && r.chart.l ? r.chart.l.slice(-n) : [r.listLow]).map(num).filter(v => v !== null), lo = ls.length ? Math.min(...ls) : null;
    if (bm - n > 1) return `${bm - n} more sessions before a box can form.`;
    return lo !== null && lo >= floor ? `If the next session trades between ${inr(floor)} and ${inr(hi)}, its first box forms: buy-stop at ${inr(hi)} from the session after.`
      : `Already more than ${w}% from low to high: waits for a tighter box.`;
  };
  function viewNewlist() {
    const b = NL(), g = (S.data || {}).market || {}, gz = GZ[g.regime], { rk } = riskSet(), f = num(g.riskFactor) ?? 0;
    if (!b || !b.rows) return '<div class="empty">The new-listings list appears after the next data run.</div>';
    const t = b.test || {}, ru = b.rules || {}, rows = b.rows, by = k => rows.filter(r => r.status === k), lvx = nlLive(), hits = lvx ? Object.entries(lvx.hits || {}) : [];
    const liveAt = (rows.map(r => nlQ(r.symbol)).find(Boolean) || {}).at || '';
    const byS = Object.fromEntries(rows.map(r => [r.symbol, r])), okAll = by('waiting').filter(r => r.liquid), ok = okAll.filter(r => !nlSkip(r).length), skipd = okAll.filter(r => nlSkip(r).length), thin = by('waiting').filter(r => !r.liquid), fell = rows.filter(nlFell).sort((x, y) => nlUnder(x) - nlUnder(y)), tod = by('today').filter(r => !fell.includes(r));
    const missH = rows.filter(nlMissHigh).sort((x, y) => num(y.offHighPct) - num(x.offHighPct)), day = dt(b.asOf);
    const mkt = b.market && b.market.ok === false ? '<span class="warn-t"><b>Market filter off:</b> no new buys.</span>' : gz ? `${gz[0]} market, ${f > 0 ? `risk ${(rk * f).toFixed(2).replace(/\.?0+$/, '')}% a trade` : '<b>buy nothing</b>'}` : '';
    const ip = (b.market || {}).ipo, n5 = (b.market || {}).nifty500;   // 2.9.171 both filters
    const filt = `<p class="meta">${n5 === false ? '<span class="warn-t">✗</span>' : '✓'} NIFTY 500 above its 50-day · ${ip ? `${ip.ok ? '✓' : '<span class="warn-t">✗</span>'} NIFTY IPO ${ip.ok ? 'above' : 'below'} its 50-day (${num(ip.close).toFixed(0)} vs ${num(ip.ema50).toFixed(0)})` : 'NIFTY IPO: no data yet'}</p>`;
    const head = `<section class="card nl-top"><h3>New listings</h3><p>${mkt}</p>${filt}<p class="meta">Set a <b>buy-stop</b> at "Buy above" before 9:15. Cancel it if the stock opens 3% or more higher. Stop is 5% below. Exit like PEAD.</p>${b.note ? `<p class="meta warn-t">${esc(b.note)}</p>` : ''}</section>`;
    const live = hits.filter(([, h]) => !h.gap);
    // 2.9.182: the limits that matter when several orders are set: free places, one trade per sector, sectors nobody has given
    const mxT = num(g.maxTrades), openN = nlOpen().size, free = mxT === null ? null : Math.max(0, mxT - openN), bySec = {}, noSec = ok.filter(r => !nlSec(r)).map(r => r.symbol);
    ok.forEach(r => { const k = nlSec(r); if (k) (bySec[k] = bySec[k] || []).push(r.symbol); });
    const twins = Object.entries(bySec).filter(([, l]) => l.length > 1).sort((x, y) => y[1].length - x[1].length);
    const lim = ok.length ? `<div class="nl-lim">${free === null ? '' : free === 0 ? `<p class="warn-t"><b>All ${mxT} trade places are used:</b> set none of these.</p>` : `<p><b>${free} free place${free === 1 ? '' : 's'}</b> (${openN} of ${mxT} used). Once ${free === 1 ? 'one fills' : `${free} fill`}, cancel the rest.</p>`}${twins.length ? `<p><b>One per sector:</b> ${twins.map(([k, l]) => `${esc(k)} (${l.map(esc).join(', ')})`).join('; ')}.</p>` : ''}${noSec.length ? `<p class="warn-t"><b>Sector not known, check it yourself:</b> ${noSec.map(esc).join(', ')}.</p>` : ''}</div>` : '';
    const skipHtml = skipd.length ? `<details class="dv-day s2-fold"><summary><b>Your rules skip ${skipd.length}</b> <span class="meta">${skipd.map(r => esc(r.symbol)).join(', ')}</span></summary><div class="nl-t">${nlHead(['Stock', 'Buy above', 'Stop', 'To go', ''])}${skipd.map(r => nlRow([esc(r.symbol), nlP(r.buy), nlP(r.stop), nlAway(r), ''], `<span class="warn-t">Skip: ${esc(nlSkip(r).join('; '))}.</span> ${nlChart(r, r.box, r.buy, r.stop)}${nlInfo(r, r.box)}`)).join('')}</div></details>` : '';
    const liveHtml = hits.length ? `<h3 class="s2-h">Crossed today <span class="tag warn">Live ${esc(lvx.at || '')}</span></h3><div class="nl-t">${nlHead(['Stock', 'Bought at', 'Stop', 'Now', 'Shares'])}${live.map(([s, h]) => nlRow([esc(s), nlP(h.buy), nlP(h.stop), nlP(h.price), byS[s] && nlSkip(byS[s]).length ? (nlOpen().has(s) ? 'Held' : 'Skip') : nlQty(h.buy, h.stop)], nlChart(byS[s] || {}, (byS[s] || {}).box, h.buy, h.stop) + nlInfo(byS[s] || {}, (byS[s] || {}).box) + `${num(h.price) !== null && num(h.price) <= num(((byS[s] || {}).box || {}).high) ? ' <b>Now back under its box high.</b>' : ''}${byS[s] && nlSkip(byS[s]).length ? ` <b class="warn-t">Your rules skip it: ${esc(nlSkip(byS[s]).join('; '))}.</b>` : ''} Bought only if your buy-stop filled. Tell Claude to add it to My trades.`, 'go')).join('') || '<p class="meta nl-e">None yet.</p>'}</div>${hits.filter(([, h]) => h.gap).map(([s, h]) => `<p class="meta">${esc(s)} opened ${num(h.openPct).toFixed(1)}% above its box: no buy.</p>`).join('')}` : '';
    const waitHtml = `<h3 class="s2-h">Buy orders for the next session <span class="tag">${ok.length}</span></h3>${ok.length ? `<p class="meta">${liveAt ? `To go = from the live price (${esc(liveAt)}).` : 'To go = from the last close.'}</p>${lim}<div class="nl-t">${nlHead(['Stock', 'Buy above', 'Stop', 'To go', 'Shares'])}${ok.map(r => nlRow([esc(r.symbol), nlP(r.buy), nlP(r.stop), nlAway(r), nlQty(r.buy, r.stop)], nlChart(r, r.box, r.buy, r.stop) + nlInfo(r, r.box) + (nlQ(r.symbol) ? ` Live ${inr(nlQ(r.symbol).p)} (${esc(nlQ(r.symbol).at)}), last close ${inr(r.close)}.` : ` Last close ${inr(r.close)}.`), nlWarn(r).length ? 'wn' : '')).join('')}</div>` : `<div class="empty">${skipd.length ? 'Your rules skip every box below.' : 'No new listing is in a tight box at its highs.'} Nothing to set.</div>`}${skipHtml}`;
    const fold = (n, title, body) => n ? `<details class="dv-day s2-fold"><summary><b>${title}</b></summary>${body}</details>` : '';
    const past = fold(tod.length, `Crossed on ${day} and closed above (${tod.length}): don't chase`, `<p class="meta">If your buy-stop was set, it filled at "Bought at": hold it by the stop. If you missed it, wait for the next box.</p><div class="nl-t">${nlHead(['Stock', 'Bought at', 'Stop', 'Close', ''])}${tod.map(r => nlRow([esc(r.symbol), nlP(r.today.buy), nlP(r.today.stop), nlP(nlQ(r.symbol) ? nlQ(r.symbol).p : r.close), ''], nlChart(r, null, r.today.buy, r.today.stop) + nlInfo(r, r.today.box))).join('')}</div>`);
    const x = NL_FAIL;
    const nd = nlNext(), fellHtml = `<h3 class="s2-h" id="nl-fell">Crossed the box, closed back below <span class="tag">${fell.length}</span></h3>${fell.length ? `<p class="meta">A separate kind of trade, not one of your buy rules. In past data these did about as well as a normal box, not better.</p><div class="dv-list wlist">${fell.map(r => nlFellRow(r, day)).join('')}</div>
      <div class="card nl-how"><b>To buy one${nd ? ` on ${s2Day(nd)}` : ' next session'}</b><ol><li>Before 9:15 am, set a <b>buy-stop</b> at "Buy above" for the shares shown.</li><li>Cancel it if the stock opens 3% or more above that price.</li><li>No order set? Look here at 3:15 pm and buy by 3:25 if it is still above the price.</li><li>Tap <b>I bought this</b>. The page then shows its stop and when to sell.</li></ol><p class="meta">Each stock is watched for one session. If it does not cross, it moves to the buy orders above while it still has a tight box, or drops off. While the market is open the prices here come about every 5 minutes. No phone alert is sent for this group.</p></div>` : `<div class="empty">No new listing did this on ${day}.</div>`}${nlWasHtml(rows)}`
      + hint(`<p><b>${x.n} past cases</b> (new listings, 2018 to 2 Dec 2026, market filter on): the next session ${x.again} in 100 traded above that day's high and ${x.closeOver} in 100 closed above it.</p><p><b>Buying above that day's high</b>, 5% stop, PEAD exit: ${x.trades} trades, +${x.r}R each after costs, but +${x.rec}R in 2024-26 (${x.recN} trades). A normal box buy made +${x.boxR}R and +${x.boxRec}R the same way, so this is about as good as a normal box, not clearly better.</p><p>The gain came from stocks that closed within ${x.near}% of the box. Those that closed further below made about nothing. A few big winners make most of the average, so treat it as a watch.</p>`, 'What past data says');
    const missHtml = fold(missH.length, `Crossed the previous day's high, closed below it (${missH.length})`, `<p class="meta">For information. In ${x.pdN.toLocaleString('en-IN')} past cases the next day averaged +${x.pd}%, against +${x.all}% for any new listing on any day: no edge. Closest to its highest price first.</p><div class="nl-t">${nlHead(['Stock', 'Close', "Day's high", 'Prev high', 'From top'])}${missH.map(r => { const q = nlBar(r); return nlRow([esc(r.symbol), nlP(r.close), nlP(q.h), nlP(q.ph), `${num(r.offHighPct).toFixed(1)}%`], nlChart(r, null, null, null) + nlInfo(r, r.box) + (r.status === 'waiting' ? ` It has a buy order above ${inr(r.buy)}, in the table at the top.` : ' It has no tight box, so no buy level.')); }).join('')}</div>`);
    const plain = list => `<div class="nl-t">${nlHead(['Stock', 'Close', 'From high', 'Age', ''])}${list.map(r => nlRow([esc(r.symbol), nlP(nlQ(r.symbol) ? nlQ(r.symbol).p : r.close), `${num(r.offHighPct).toFixed(1)}%`, `${r.age}d`, ''], nlInfo(r, r.box) + ` Listing day ${inr(r.listLow)} to ${inr(r.listHigh)}${r.issue ? `, issue price ${inr(r.issue)}` : ''}.`)).join('')}</div>`;
    // 2.9.179 (owner, 29 Dec: "why no new IPO is added after listing? e.g. Carlsberg"): a listing with fewer than 3 sessions
    // cannot have a box yet; it was folded under "No tight box" and looked missing. Shown on its own, with the next step.
    const bm = ru.boxMin || 3, young = by('nobox').filter(r => !fell.includes(r) && num(r.age) < bm);
    const noB = by('nobox').filter(r => !fell.includes(r) && !young.includes(r));
    const youngHtml = young.length ? `<h3 class="s2-h">Just listed, box not formed yet <span class="tag">${young.length}</span></h3><p class="meta">A box needs ${bm} sessions. These are tracked and move to "Buy orders" when one forms.</p><div class="nl-t">${nlHead(['Stock', 'Listed', 'Close', 'High so far', ''])}${young.map(r => nlRow([esc(r.symbol), dt(r.listed), nlP(nlQ(r.symbol) ? nlQ(r.symbol).p : r.close), nlP(r.high), ''], `${nlYoungNote(r, ru)} ${nlLockTxt(r)} Listing day ${inr(r.listLow)} to ${inr(r.listHigh)}${r.issue ? `, issue price ${inr(r.issue)}` : ''}.`)).join('')}</div>` : '';
    const about = hint(`<p><b>Box:</b> 3 to 20 sessions, at most ${ru.widthPct || 15}% from low to high, with the box high within 5% of the highest price since listing.</p><p><b>Buy:</b> buy-stop at the box high; no buy if it opens ${ru.gapPct || 3}%+ above. <b>Stop:</b> 5% under the buy. <b>Exit:</b> PEAD exit. NIFTY 500 above its 50 EMA and NIFTY IPO above its 50-day (added 25 Dec: buys under it lost -0.50R a trade in 2025-26), ₹5 Cr a day.</p><p><b>Test</b> (all NSE listings 2018 to 2026): ${t.trades} trades, +${t.r}R a trade; added to your system ${t.cagr}% a year vs ${(t.base || {}).cagr}%, same worst fall.</p>`, 'How it works');
    return nlTradesHtml() + head + liveHtml + waitHtml + nlLockHtml(rows) + youngHtml + fellHtml + past + missHtml + fold(thin.length, `In a box but too thin, under ₹5 Cr a day (${thin.length})`, plain(thin)) + fold(noB.length, `No tight box at their highs (${noB.length})`, plain(noB)) + fold(by('old').length, `Older than ${ru.maxAge || 120} sessions (${by('old').length})`, plain(by('old'))) + about;
  }


  const RS_NOTE = '<b>RS 90+</b> / <b>RS 85+</b> mark Darvas stocks with the strongest RS rating: in the 8-year test their Darvas signals made about 8 times more a trade (2024-26: +0.32R against +0.04R) and fell less. Look at these first; the others stay on the list.';
  // 2.9.132 (owner, 9 Dec: "sectors show 'Darvas 4%', 'PEAD': no sense; give pattern options"): every pattern says in
  // plain words where the stock is and what would make it a buy; the sector view gets pattern filter chips.
  const PAT_KINDS = ['PEAD', 'Darvas pullback', 'Darvas breakout'];   // 2.9.139: Humble / Ziddi removed (lost money in 2024-26; owner: confusing)
  const PAT_NOTE = {
    'PEAD': 'Results setups are your main edge: earnings gap +0.52R a trade in 2024-26, day 2 +0.21R.',
    'Darvas pullback': 'Buy is a 10 EMA reversal at 3:15-3:25 pm. RS 90+ made +0.32R a trade in 2024-26; under 90, about +0.04R.',
    'Darvas breakout': 'A 4% breakout day is not the buy: the buy comes on the pullback to the 10 EMA (it then moves to "Darvas pullback").',
    'Humble': 'Reference only: Humble lost money in 2024-26 even in trending sectors with RS 90+ (about -0.11R a trade); not in your Buy list.',
    'Ziddi': 'Reference only: Ziddi lost money in 2024-26 even in trending sectors with RS 90+ (-0.15R to -0.32R a trade); not in your Buy list.' };
  function patternTags(it) {
    const t = [], D = S.data.darvas || {}, dr = (D.rows || []).find(r => r.symbol === it.symbol), v = verdictPead(it), pl = P(it).plan || {};
    if (v[0] === 'Buy') t.push({ kind: 'PEAD', c: 'good', short: 'PEAD: in the buy zone', text: `Results setup in its buy zone: buy at 3:15-3:25 pm if it holds above ${inr(pl.entry)}; stop ${inr(pl.sl)}.` });
    else if (v[0] === 'Watch') t.push({ kind: 'PEAD', c: 'warn', short: 'PEAD: watching', text: `Results setup, ${esc(v[1])}. Trigger ${inr(pl.entry)}, stop ${inr(pl.sl)}.` });
    if (dr) {
      const x = dvLive(dr, D), far = x.dist !== null ? `${Math.abs(x.dist).toFixed(1)}% ${x.dist >= 0 ? 'above' : 'below'} the 10 EMA` : '';
      if (dr.watch) t.push({ kind: 'Darvas pullback', c: x.key === 'zone' ? 'good' : x.key === 'fail' ? 'bad' : 'go', short: `Darvas: ${x.label.replace(/:.*$/, '').toLowerCase()}`,
        text: `${esc(x.text)} Breakout ${x.hit ? dt(x.hit.date) : '—'}; now ${far}.` });
      else if (dr.signal === 'FAILED') t.push({ kind: 'Darvas breakout', c: 'bad', short: dr.stage2 ? `4% day ${dt(dr.lastHit)}: under the 20 EMA` : `4% day ${dt(dr.lastHit)}: not Stage 2`,
        text: dr.stage2 ? `Up 4%+ on ${dt(dr.lastHit)}, then closed below the 20 EMA: no Darvas buy unless it recovers.` : `Up 4%+ on ${dt(dr.lastHit)}, but the stock is not in a Stage 2 uptrend (50-day average under the 200-day): your Darvas rule does not buy it.` });
      else t.push({ kind: 'Darvas breakout', c: 'go', short: `4% breakout ${dt(dr.lastHit)}`, text: `Up 4%+ on ${dt(dr.lastHit)}; now ${far}. Not a buy yet: wait for the pullback to the 10 EMA.` });
    }
    if (false) ((D.patterns || {})[it.symbol] || []).forEach(p => t.push({ kind: p.pattern, c: '', p, short: `${p.pattern} ${p.state}`,
      text: `${p.state === 'forming' ? 'Forming: a buy only on a close above' : p.state === 'today' ? 'Entry closed today at' : 'Triggered in the last 3 sessions at'} ${inr(p.trigger)}, stop ${inr(p.stop)} (risk ${num(p.riskPct).toFixed(1)}%). Reference only.` }));
    return t;
  }
  function patternCell(it) {
    const t = patternTags(it);
    return t.length ? `<div class="pats">${t.map(x => `<span class="tag ${x.c}">${esc(x.short)}</span>`).join('')}</div>` : '';
  }
  // 2.9.130 (owner, 9 Dec: "tell me where exactly they are"): every Humble / Ziddi stock in one list, top of Sectors
  function patternBoard() {
    const P_ = (S.data.darvas || {}).patterns || {}, items = {};
    (S.data.items || []).forEach(it => { if (!(it.symbol in items)) items[it.symbol] = it; });
    const ord = { today: 0, recent: 1, forming: 2 }, rows = [];
    Object.entries(P_).forEach(([sym, l]) => (l || []).forEach(x => rows.push({ sym, x, it: items[sym] })));
    if (!rows.length) return '';
    rows.sort((a, b) => ord[a.x.state] - ord[b.x.state] || (rsOf(b.sym) ?? 0) - (rsOf(a.sym) ?? 0));
    const word = { today: 'Entry closed today', recent: 'Triggered in the last 3 sessions', forming: 'Forming: buy only above' };
    const open = S.open.has('patboard'), shown = open ? rows : rows.slice(0, 8);
    return `<h2 class="day">Humble &amp; Ziddi today <span class="meta">${rows.length}</span></h2>
      <p class="note">Sumit Gupta's two setups, as you described them, found at the ${dt((S.data.darvas || {}).asOf)} close. <b>Reference only:</b> in the 8-year test they made money in 2019-23 but lost in 2024-26, so they are not in your Buy list and send no alerts.</p>
      <div class="dv-list wlist">${shown.map(({ sym, x, it }) => `<div class="wrow" role="button" tabindex="0" data-act="open-stock" data-sym="${esc(sym)}"><div class="wtop"><b>${esc(sym)}</b><span class="tag">${esc(x.pattern)}</span>${rsBadge(sym, true)}<span class="meta" style="margin-left:auto">${esc(it ? P(it).sectorKey || it.industry || '' : '')}</span></div>
        <div class="wlev"><span>${esc(word[x.state])} <b class="n">${inr(x.trigger)}</b></span><span>Stop <b class="n">${inr(x.stop)}</b></span><span class="meta">risk ${num(x.riskPct).toFixed(1)}%</span></div>
        <div class="meta">Box breakout ${dt(x.breakout)} (breakout no. ${x.breakoutNo}) · ${x.pattern === 'Humble' ? 'pullback to the 10 EMA, then a close above the previous high' : 'tight flat range while the 10 EMA catches up, then a close above the range'}</div></div>`).join('')}</div>
      ${rows.length > shown.length ? `<p class="meta"><button type="button" data-act="patboard-all">Show all ${rows.length}</button></p>` : ''}`;
  }
  function sectorStocks(sector, all, byIndustry) {
    const list = (S.data.items || []).filter(it => (byIndustry ? it.industry === sector : P(it).sectorKey === sector) && liquidOk(it))
      .sort((a, b) => (patternTags(b).length ? 1 : 0) - (patternTags(a).length ? 1 : 0) || (num(P(b).rsRating) ?? -1) - (num(P(a).rsRating) ?? -1));
    if (!list.length) return '<p class="meta">No liquid stocks with prices in this sector yet.</p>';
    const cnt = {};
    list.forEach(it => new Set(patternTags(it).map(x => x.kind)).forEach(k => { cnt[k] = (cnt[k] || 0) + 1; }));
    const f = S.patF && cnt[S.patF] ? S.patF : 'All';
    const chips = `<div class="patf" role="group" aria-label="Filter by pattern">${['All'].concat(PAT_KINDS.filter(k => cnt[k])).map(k => `<button type="button" class="chip${f === k ? ' on' : ''}" aria-pressed="${f === k}" data-act="patf" data-v="${esc(k)}">${esc(k === 'All' ? 'All stocks' : k)} <span>${k === 'All' ? list.length : cnt[k]}</span></button>`).join('')}</div>`;
    if (f !== 'All') {
      const l = list.filter(it => patternTags(it).some(x => x.kind === f));
      return `${chips}<p class="meta">${esc(PAT_NOTE[f] || '')}</p><div class="dv-list wlist">${l.map(it => { const t = patternTags(it), main = t.filter(x => x.kind === f), other = t.filter(x => x.kind !== f);
        return `<div class="wrow" role="button" tabindex="0" data-act="open-stock" data-sym="${esc(it.symbol)}"><div class="wtop"><b>${esc(it.symbol)}</b>${rsBadge(it.symbol, true)}${px(it).stage?.stage ? `<span class="tag ${px(it).stage.stage === 2 ? 'good' : px(it).stage.stage === 4 ? 'bad' : ''}">Stage ${px(it).stage.stage}</span>` : ''}<span class="n" style="margin-left:auto">${inr(scrLast(it))}</span></div>
          ${main.map(x => `<div class="pat-line"><span class="tag ${x.c}">${esc(x.short)}</span> ${x.text}</div>`).join('')}
          ${other.length ? `<div class="meta">Also: ${other.map(x => esc(x.short)).join(' · ')}</div>` : ''}</div>`; }).join('')}</div>
        <p class="meta">Tap a stock to open its card. Buy only what shows in your Buy list.</p>`;
    }
    const shown = all ? list : list.slice(0, 15);
    return `${chips}<p class="meta">${Object.keys(cnt).length ? 'Tap a pattern to see only those stocks, with what would make each a buy.' : 'No stock here is in a PEAD or Darvas pattern right now.'}</p><div class="tscroll"><table class="sectbl secstk"><thead><tr><th>Stock</th><th>Your system</th><th class="r">RS</th><th>Stage</th><th class="r">1 month</th><th class="r">3 months</th><th class="r">Price</th></tr></thead><tbody>
      ${shown.map(it => { const v = setupStatus(it), st = px(it).stage?.stage;
        return `<tr class="secstk-row" role="button" tabindex="0" data-act="open-stock" data-sym="${esc(it.symbol)}"><td><b>${esc(it.symbol)}</b>${patternCell(it)}</td><td><span class="vpill ${v[1]}">${v[0]}</span></td><td class="r n">${num(P(it).rsRating) ?? '—'}</td><td>${st ? `<span class="tag ${st === 2 ? 'good' : st === 4 ? 'bad' : ''}">Stage ${st}</span>` : '—'}</td><td class="r n ${cls(px(it).ret_21d_pct)}">${pct(px(it).ret_21d_pct)}</td><td class="r n ${cls(px(it).ret_63d_pct)}">${pct(px(it).ret_63d_pct)}</td><td class="r n">${inr(scrLast(it))}</td></tr>`; }).join('')}
      </tbody></table></div>${list.length > shown.length ? `<p class="meta"><button type="button" data-act="sector-all" data-sector="${esc((byIndustry ? 'ind:' : '') + sector)}">Show all ${list.length}</button></p>` : ''}
      <p class="meta">Stocks in a pattern first, then strongest first (RS rating). "No setup now" means no buy pattern yet, not a weak stock. Tap a stock to open its card. Buy only when it shows up in your Buy list.</p>`;
  }
  // 2.9.126: industries (finer than sectors: "Aerospace & Defense" sits inside Capital Goods), strongest first
  function industryTable() {
    const g = {};
    (S.data.items || []).filter(it => it.industry && liquidOk(it) && num(P(it).rsRating) !== null).forEach(it => (g[it.industry] = g[it.industry] || []).push(it));
    const med = a => { const v = a.filter(x => x !== null).sort((x, y) => x - y); return v.length ? v[Math.floor(v.length / 2)] : null; };
    const rows = Object.entries(g).filter(([, l]) => l.length >= 4).map(([ind, l]) => ({ ind, n: l.length, rs: med(l.map(it => num(P(it).rsRating))),
      m1: med(l.map(it => num(px(it).ret_21d_pct))), m3: med(l.map(it => num(px(it).ret_63d_pct))), s2: l.filter(it => px(it).stage?.stage === 2).length, l }))
      .sort((a, b) => b.s2 / b.n - a.s2 / a.n || (b.rs ?? 0) - (a.rs ?? 0));   // 2.9.154: Stage 2 share first
    if (!rows.length) return '';
    const open = S.open.has('indlist');
    const shown = open ? rows : rows.slice(0, 15);
    return `<h2 class="day">Industries</h2><p class="note"><b>Tap an industry to see its stocks.</b> Industries with 4 or more liquid stocks, sorted by the share in a Stage 2 uptrend, then the median RS rating. "Rank" is the industry's place by the tested industry RS (3- and 6-month returns), the number Today rows show. "Rank trail" is that rank 30, 15 and 5 sessions ago, then today (▲ / ▼ = 10+ places up or down). "Trend" counts sessions since the 10 EMA of an equal-weight index of its liquid stocks crossed its 20 EMA: fresh = 10 or fewer, late = more than 30.</p>
      <div class="tscroll"><table class="sectbl"><thead><tr><th>Industry</th><th class="r">RS</th><th class="r">Rank${(() => { indRank(''); const n = indTrailN(); return n ? ` <small>of ${n}</small>` : ''; })()}</th><th class="r" title="Rank 30, 15 and 5 sessions ago, then today">Rank trail</th><th class="r" title="Sessions since the 10 EMA crossed the 20 EMA (equal-weight index of its liquid stocks)">Trend</th><th class="r">Stage 2</th><th class="r">1 month</th><th class="r">3 months</th></tr></thead><tbody>
      ${shown.map(r => `<tr class="hrow" role="button" tabindex="0" data-hsector="ind:${esc(r.ind)}" aria-expanded="${S.open.has('heat:ind:' + r.ind)}"><td><span class="chev-s" aria-hidden="true">${S.open.has('heat:ind:' + r.ind) ? '▾' : '▸'}</span> ${esc(r.ind)} <span class="meta">(${r.n})</span></td><td class="r n">${r.rs ?? '—'}</td><td class="r n">${(x => x ? x.rank : '—')(indRank((r.l[0] || {}).symbol))}</td><td class="r n" title="${esc(trailTitle(trailOf(r.ind)))}">${trailTxt(trailOf(r.ind)) || '—'}</td><td class="r n">${(t => t ? `<span class="tag ${t.cls}" title="${esc(trendTitle(r.ind, trendOf(r.ind)))}">${t.txt.replace(/^Trend /, '')}</span>` : '—')(trendTxt(trendOf(r.ind)))}</td><td class="r n">${r.s2} of ${r.n}</td><td class="r n ${cls(r.m1)}">${pct(r.m1)}</td><td class="r n ${cls(r.m3)}">${pct(r.m3)}</td></tr>${S.open.has('heat:ind:' + r.ind) ? `<tr class="sdetail"><td colspan="8">${sectorStocks(r.ind, S.open.has('secall:ind:' + r.ind), true)}</td></tr>` : ''}`).join('')}
      </tbody></table></div>${rows.length > shown.length ? `<p class="meta"><button type="button" data-act="ind-all">Show all ${rows.length} industries</button></p>` : ''}`;
  }
  function sectorPeers(sector) {
    const list = (S.data.items || []).filter(it => P(it).sectorKey === sector && num(px(it).ret_63d_pct) !== null)
      .sort((a, b) => num(px(b).ret_63d_pct) - num(px(a).ret_63d_pct));
    if (!list.length) return '<p class="meta">No priced peers yet.</p>';
    const role = { LEADER: ['leader', 'warn'], LAGGARD: ['laggard', 'good'], MIDDLE: ['mid', ''] };
    return `<ol class="plist">${list.map(it => { const r = role[P(it).peers?.role]; const d = daysTo(it.resultDate);
      return `<li><b>${esc(it.symbol)}</b> <span class="n ${cls(px(it).ret_63d_pct)}">${pct(px(it).ret_63d_pct)}</span>${r ? ` <span class="tag ${r[1]}">${r[0]}</span>` : ''}
        <span class="meta">${it.resultsReleased ? `reported ${dt(it.resultDate)}${num(it.priceContext?.resultDayPct) !== null ? `, reaction ${pct(it.priceContext.resultDayPct)}` : ''}` : d !== null && d >= 0 ? `reports ${d === 0 ? 'today' : `in ${d}d`}` : ''}</span></li>`; }).join('')}</ol>
      <p class="meta">Ranked by 3-month move. Laggards in a sector whose reporters reacted well have more room to catch up.</p>`;
  }

  // 2.9.63: sector rotation heatmap (median return of liquid stocks; RS = median RS rating).
  function heatMap() {
    const rows = S.data.sectorHeat || [];
    if (!rows.length) return '';
    const shade = v => { const n = num(v); if (n === null) return ''; const a = Math.min(1, Math.abs(n) / 12) * 0.55 + 0.08;
      return `background:${n >= 0 ? `rgba(30,142,62,${a.toFixed(2)})` : `rgba(200,50,50,${a.toFixed(2)})`}`; };
    const rsShade = v => { const n = num(v); return n === null ? '' : shade((n - 50) / 3); };
    // 2.9.147 (owner, 13 Dec: "All three", the sector board): each sector's RS change over 4 weeks (median of its liquid
    // stocks' weekly RS rank now minus 4 weeks ago, needs 5+ stocks with history) and the sectors you already hold.
    const med = a => { const v = a.filter(x => x !== null).sort((x, y) => x - y); return v.length ? (v.length % 2 ? v[(v.length - 1) / 2] : (v[v.length / 2 - 1] + v[v.length / 2]) / 2) : null; };
    const rsCh = {}, held = heldSectors();
    for (const r of rows) {
      const hs = (S.data.items || []).filter(it => P(it).sectorKey === r.sector && liquidOk(it)).map(rsHist).filter(h => h && h.length >= 5 && num(h[h.length - 1]) !== null && num(h[h.length - 5]) !== null);
      rsCh[r.sector] = hs.length >= 5 ? Math.round(med(hs.map(h => num(h[h.length - 1]))) - med(hs.map(h => num(h[h.length - 5])))) : null;
    }
    // 2.9.154 (owner, 15 Dec: "Build both"): sorted by the share of liquid stocks in a Stage 2 uptrend, then the RS 4w
    // change. Median RS is slow: on 14 Dec Media sat on top with RS 80 while down 6.9% in a month.
    const s2 = {};
    for (const r of rows) { const l = (S.data.items || []).filter(it => P(it).sectorKey === r.sector && liquidOk(it) && px(it).stage?.stage);
      s2[r.sector] = l.length ? { k: l.filter(it => px(it).stage.stage === 2).length, n: l.length } : null; }
    const s2p = r => s2[r.sector] ? s2[r.sector].k / s2[r.sector].n : -1;
    // 2.9.163 (owner, 19 Dec review): a sector with under 5 liquid stocks goes below the rest (Forest Materials, 3 of 3
    // in Stage 2, sat on top of a 22-sector table).
    const small = r => (s2[r.sector] ? s2[r.sector].n : 0) < 5 ? 1 : 0;
    const sorted = rows.slice().sort((a, b) => small(a) - small(b) || s2p(b) - s2p(a) || (rsCh[b.sector] ?? -99) - (rsCh[a.sector] ?? -99));
    const ranked = rows.filter(r => rsCh[r.sector] !== null).sort((a, b) => rsCh[b.sector] - rsCh[a.sector]);
    const up = ranked.filter(r => rsCh[r.sector] >= 3).slice(0, 3), dn = ranked.filter(r => rsCh[r.sector] <= -3).slice(-3).reverse();
    const nm = l => l.map(r => `<b>${esc(r.sector)}</b> ${rsCh[r.sector] > 0 ? '+' : '−'}${Math.abs(rsCh[r.sector])}`).join(', ');
    const board = ranked.length ? `<div class="sboard">${up.length ? `<p><span class="tag good">RS rising</span> ${nm(up)}</p>` : ''}${dn.length ? `<p><span class="tag bad">RS falling</span> ${nm(dn)}</p>` : ''}${!up.length && !dn.length ? '<p class="meta">No sector moved 3 or more RS points in 4 weeks.</p>' : ''}${held.size ? `<p class="meta">You hold: ${[...held].map(([sec, l]) => `${esc(sec)} (${l.map(esc).join(', ')})`).join(' · ')}. Your rule allows one trade per sector.</p>` : ''}</div>` : '';
    return `<h2 class="day">Sector rotation</h2>
      <p class="note"><b>Tap a sector to see its stocks.</b> Sorted by the share of its liquid stocks in a Stage 2 uptrend, then the RS 4w change. Median move of the liquid stocks in each sector. Money moving in shows as green spreading from 3 months to 1 week. RS is the sector's median RS rating (1-99); RS 4w is how much that median rank changed in 4 weeks. Display only.</p>${board}
      <div class="tscroll"><table class="sectbl heatmap"><thead><tr><th>Sector</th><th class="r">RS</th><th class="r">RS 4w</th><th class="r">Stage 2</th><th class="r" title="Sessions since the 10 EMA crossed the 20 EMA (equal-weight index of its liquid stocks)">Trend</th><th class="r">1 week</th><th class="r">1 month</th><th class="r">3 months</th></tr></thead><tbody>
      ${sorted.map(r => { const ch = rsCh[r.sector], hh = held.get(r.sector), q = s2[r.sector];
        return `<tr class="hrow" role="button" tabindex="0" data-hsector="${esc(r.sector)}" aria-expanded="${S.open.has('heat:' + r.sector)}"><td><span class="chev-s" aria-hidden="true">${S.open.has('heat:' + r.sector) ? '▾' : '▸'}</span> ${esc(r.sector)} <span class="meta">(${r.n})</span>${hh ? ` <span class="tag held" title="You hold ${esc(hh.join(', '))}">held</span>` : ''}</td><td class="r n" style="${rsShade(r.rs)}">${num(r.rs) === null ? '—' : Math.round(r.rs)}</td><td class="r n"><b class="${ch > 0 ? 'up' : ch < 0 ? 'down' : ''}">${ch === null ? '—' : `${ch > 0 ? '▲' : ch < 0 ? '▼' : ''}${Math.abs(ch)}`}</b></td><td class="r n">${q ? `${Math.round(q.k / q.n * 100)}%` : '—'}</td><td class="r n">${(t => t ? `<span class="tag ${t.cls}" title="${esc(trendTitle(r.sector, trendOf(r.sector, true)))}">${t.txt.replace(/^Trend /, '')}</span>` : '—')(trendTxt(trendOf(r.sector, true)))}</td>${['w1', 'm1', 'm3'].map(k => `<td class="r n" style="${shade(r[k])}">${pct(r[k])}</td>`).join('')}</tr>${S.open.has('heat:' + r.sector) ? `<tr class="sdetail"><td colspan="8">${sectorStocks(r.sector, S.open.has('secall:' + r.sector))}</td></tr>` : ''}`; }).join('')}
      </tbody></table></div>`;
  }
  // 2.9.102 (owner, 4 Dec: "he knows which sector is moving ... we lag behind"): industries by their stocks' median move
  // 2.9.157 (owner, 16 Dec: "industry movers should options to open further and see stocks which are eligible"): each
  // mover opens to the stocks in that industry that meet your live buy rules now, then the near ones, then all of them.
  // Eligible = the same tests as Today's Buy list: a PEAD buy at its trigger, a live board or Darvas pullback row
  // today, or a Darvas pullback that formed at the last scan close. Display only.
  function moverSets(ind) {
    const d = S.data, lv = S.liveRaw || {}, today = istDate(), dv = d.darvas || {};
    const list = (d.items || []).filter(it => it.industry === ind);
    const brd = lv.board && lv.board.date === today ? lv.board.rows || [] : [], ds = lv.darvasSetups && lv.darvasSetups.date === today ? lv.darvasSetups.setups || {} : {};
    const K = { peg: 'Power earnings gap', d2: 'PEAD day 2', dv4: 'Darvas 4% day' };
    const why = it => { const sym = it.symbol, b = brd.find(r => r.symbol === sym), dr = (dv.rows || []).find(r => r.symbol === sym);
      if (b) return [K[b.kind] || b.label || 'Board buy', 'today'];
      if (ds[sym]) return ['Darvas pullback', 'today'];
      if (verdictPead(it, true)[0] === 'Buy') return ['PEAD at its trigger', 'now'];
      if (dr && dr.formedToday && dr.v2 && dr.v2.ok && String(dr.asOf) === String(dv.asOf) && !(dr.noEntry || []).length) return ['Darvas pullback', `${dt(dr.asOf)} close`];
      return null; };
    const near = it => { const dr = (dv.rows || []).find(r => r.symbol === it.symbol), v = verdictPead(it, true);
      if (dr && dr.watch && dr.next && dr.next.ok && !(dr.noEntry || []).length) return `Darvas zone ${zoneTxt(dr.next)}`;
      if (v[0] === 'Watch' && BUY_SIG.has(P(it).plan?.signal)) return `PEAD: ${v[1]}`;
      return null; };
    const el = [], nr = [];
    for (const it of list) { const w = why(it); if (w) el.push({ it, w }); else { const n = near(it); if (n) nr.push({ it, n }); } }
    const sr = x => (num(P(x.it).rsRating) ?? -1);
    el.sort((a, b) => sr(b) - sr(a)); nr.sort((a, b) => sr(b) - sr(a));
    return { list, el, nr };
  }
  function moverStocks(ind) {
    const { list, el, nr } = moverSets(ind);
    const line = (it, tag, txt, c) => `<div class="wrow" role="button" tabindex="0" data-act="open-stock" data-sym="${esc(it.symbol)}"><div class="wtop"><b>${esc(it.symbol)}</b>${rsBadge(it.symbol, true)}<span class="tag ${c}">${esc(tag)}</span>${heldPos(it) ? '<span class="tag bad">Already held</span>' : ''}<span class="n" style="margin-left:auto">${inr(scrLast(it))}</span></div>${txt ? `<div class="meta">${esc(txt)}</div>` : ''}</div>`;
    return `<div class="mov-open"><p class="meta"><b>Meets your buy rules now</b> ${el.length ? `(${el.length})` : ''}</p>
      ${el.length ? `<div class="dv-list wlist">${el.map(x => line(x.it, x.w[0], `${x.w[1] === 'today' ? 'Live row today' : x.w[1] === 'now' ? 'At its trigger now' : 'Formed at the ' + x.w[1]}; buy only from Today's Buy list at 3:15-3:25 pm`, 'good')).join('')}</div>` : '<p class="meta">None in this industry right now.</p>'}
      ${nr.length ? `<p class="meta"><b>Near a buy</b> (${nr.length})</p><div class="dv-list wlist">${nr.slice(0, 8).map(x => line(x.it, 'Near', x.n, 'watch')).join('')}</div>` : ''}
      <p class="meta"><b>All ${list.length} stocks</b></p>${sectorStocks(ind, S.open.has('secall:ind:' + ind), true)}</div>`;
  }
  const moverCount = ind => moverSets(ind).el.length;
  function industryMovers() {
    const m = S.data.industryMovers;
    if (!m || !(m.top || []).length) return '';
    const row = r => { const k = 'mov:' + r.industry, op = S.open.has(k);
      return `<div class="dv-row"><div class="dv-top"><b class="dv-name">${esc(r.industry)}</b><span class="dv-px n ${cls(r.w1)}">${pct(r.w1)} <small>week</small></span></div>
      <div class="dv-line">1 month <b class="n ${cls(r.m1)}">${pct(r.m1)}</b> · ${r.up} of ${r.stocks} stocks up this week <span class="meta">(${esc(r.sector || '')})</span></div>
      <div class="dv-sub">${r.w1 >= 0 ? 'Leaders' : 'Weakest'}: ${(r.w1 >= 0 ? r.leaders : r.laggards || r.leaders || []).map(x => `<b>${esc(x.symbol)}</b> ${pct(x.w1)}`).join(', ')}</div>
      <button type="button" class="more-btn" data-act="tog" data-k="${esc(k)}" aria-expanded="${op}">${op ? '▾ Hide stocks' : (n => `▸ Stocks: ${n ? `${n} meet${n === 1 ? 's' : ''} your buy rules now` : 'none meets your buy rules now'}`)(moverCount(r.industry))}</button>${op ? moverStocks(r.industry) : ''}</div>`; };
    return `<section class="card dv-now"><h3>Industry movers</h3>
      <p class="meta">Each industry's median move over the week (${dt(m.from1w)} to ${dt(m.asOf)}) across its liquid ₹1,000 Cr+ stocks; ${m.industries} industries with 3 or more such stocks. All of them together: week ${pct(m.market.w1)}, month ${pct(m.market.m1)}.</p>
      <p class="meta"><b>Moving up this week</b></p><div class="dv-list">${m.top.map(row).join('')}</div>
      ${(m.bottom || []).length ? `<p class="meta"><b>Weakest this week</b></p><div class="dv-list">${m.bottom.map(row).join('')}</div>` : ''}
      <p class="note">For awareness, not a buy signal. In the past year's backtest, Darvas trades in the month's hottest industries made about 0R a trade while middle-strength industries made about +0.5R; only the weakest industries were clearly worse. Use it to know where money is moving and keep to your entry rules.</p></section>`;
  }
  function viewSectors() {
    const rows = (S.data.sectors || []).filter(r => !S.q || r.sector.toLowerCase().includes(S.q.toLowerCase()));
    if (!rows.length) return '<div class="empty">Sector data appears once prices are tracked.</div>';
    const max = Math.max(10, ...rows.map(r => Math.abs(num(r.relativeToMarket) ?? 0)));
    const bar = v => { const n = num(v); if (n === null) return '—'; const w = Math.abs(n) / max * 50; return `<div class="bar" title="${pct(n)} vs market"><i style="left:${n >= 0 ? 50 : 50 - w}%;width:${w}%;background:${n >= 0 ? 'var(--gain)' : 'var(--loss)'}"></i><i style="left:50%;width:1px;background:var(--ink-3)"></i></div>`; };
    // 2.9.139: Sectors in three sections instead of one long page
    const [seg, segBar] = segs('sectors', [['ind', 'Industries'], ['hot', 'Hot industries'], ['policy', 'Policy news'], ['check', 'Sector checklist']], 'ind');
    if (seg === 'hot') return segBar + heatCard(true);
    if (seg === 'policy') return segBar + policyCard(true);
    if (seg === 'ind') return segBar + industryMovers() + heatMap() + industryTable();
    return `${segBar}<h2 class="day">Sector checklist</h2><p class="note">Tailwind combines how tracked peers moved over 3 months versus the whole universe, and how many peers that already reported had strong earnings. Checklist: five sector questions (demand, orders &amp; capex, earnings, peer confirmation, market strength), scored only where the data exists. Favour: five signs a sector is losing favour (relative weakness, poor reaction to good results, failed breakouts, shrinking participation, paying less for growth); "out of favour" with growing results is sentiment, "deteriorating" means results are weakening too. Tap a sector for details.</p>
      <div class="tscroll"><table class="sectbl"><thead><tr><th>Sector</th><th class="hide-sm">3-month vs market</th><th class="r">Relative</th><th>Favour</th><th class="r hide-sm">Reported</th><th class="r hide-sm">Strong</th><th class="r">Checklist</th><th class="hide-sm">Tailwind</th></tr></thead><tbody>
      ${rows.map(r => `<tr class="srow" role="button" tabindex="0" data-sector="${esc(r.sector)}" aria-expanded="${S.open.has('sector:' + r.sector)}"><td><span class="chev-s" aria-hidden="true">${S.open.has('sector:' + r.sector) ? '▾' : '▸'}</span> ${esc(r.sector)} <span class="meta">(${r.stocks})</span></td><td class="hide-sm">${bar(r.relativeToMarket)}</td><td class="r n ${cls(r.relativeToMarket)}">${pct(r.relativeToMarket)}</td><td>${favTag(r.favour)}</td><td class="r n hide-sm">${r.declared}</td><td class="r n hide-sm">${r.strongResults}</td><td class="r n">${r.checklist && r.checklist.measured ? `${r.checklist.score}/${r.checklist.measured}` : '—'}</td><td class="hide-sm">${r.tailwind ? `<span class="tag ${TAIL_TONE[r.tailwind] || ''}">${r.tailwind.toLowerCase()}</span>` : '—'}</td></tr>${S.open.has('sector:' + r.sector) ? `<tr class="sdetail"><td colspan="8"><p class="meta">${r.index ? `<b>${esc(r.index.name)}</b> 1W ${pct(r.index.ret1w)} · 1M ${pct(r.index.ret1m)}${num((S.data.regime || {}).index1w) !== null ? ` (NIFTY 500 1W ${pct(S.data.regime.index1w)})` : ''}. ` : ''}<button type="button" data-act="sector-results" data-sector="${esc(r.sector)}">Show its ${r.declared} declared results</button></p>${favourBlock(r.favour)}${r.checklist ? `<div class="td"><div class="td-h"><b>Sector checklist</b> <span class="meta">${r.checklist.score} of ${r.checklist.measured} measured pass</span></div>${checklistChips(r.checklist)}</div>` : ''}${sectorStocks(r.sector, S.open.has('secall:' + r.sector))}</td></tr>` : ''}`).join('')}
      </tbody></table></div>`;
  }

  // 2.9.62: backtest of the exit rule on every logged entry.
  function backtestTable(bt) {
    if (!bt || !(bt.rows || []).length) return '';
    const R = v => num(v) === null ? '—' : `${num(v) > 0 ? '+' : ''}${num(v).toFixed(2)}R`, rate = v => num(v) === null ? '—' : num(v).toFixed(0) + '%';
    return `<h2 class="day">Backtest: your exit rule on every entry the screener logged</h2>
      ${num(bt.logged) && bt.rows[0].n < bt.logged * 0.9 ? `<p class="note warn-t">Partial: ${bt.rows[0].n} of ${bt.logged} logged entries so far. The rest appear as each stock's chart is rebuilt over the next scans; do not read the numbers yet.</p>` : ''}
      <p class="note">${esc(bt.metric)}. Open trades are marked to the last close, so this changes as the quarter runs: read the closed count before trusting a row. "Stop only" holds with the first stop and no trailing, for comparison. Evidence only: no rule changes from it.</p>
      <div class="tscroll"><table><thead><tr><th>Entries</th><th class="r">Trades</th><th class="r">Closed / open</th><th class="r">Win rate</th><th class="r">Avg</th><th class="r">Total</th><th class="r">Profit factor</th><th class="r">Reached +1R</th><th class="r">Stop only</th></tr></thead><tbody>
      ${bt.rows.map(r => `<tr><td>${esc(r.group)}</td><td class="r n">${r.n}</td><td class="r n">${r.closed} / ${r.open}</td><td class="r n">${rate(r.winRate)}</td><td class="r n ${cls(r.avgR)}">${R(r.avgR)}</td><td class="r n ${cls(r.totalR)}">${R(r.totalR)}</td><td class="r n">${num(r.profitFactor) === null ? '—' : num(r.profitFactor).toFixed(2)}</td><td class="r n">${rate(r.reached1R)}</td><td class="r n ${cls(r.stopOnlyAvgR)}">${R(r.stopOnlyAvgR)}</td></tr>`).join('')}
      </tbody></table></div>`;
  }
  // 2.9.71: the shadow book (every logged entry with the grade it had that day, through your exit rule).
  function shadowBlock() {
    const sh = S.data.shadow;
    if (!sh) return '';
    const R = v => num(v) === null ? '—' : `${num(v) > 0 ? '+' : ''}${num(v).toFixed(2)}R`, rate = v => num(v) === null ? '—' : num(v).toFixed(0) + '%';
    const js = (S.data.journal || {}).stats || {};
    const rows = sh.rows || [];
    return `<h2 class="day">Shadow portfolio: the screener followed perfectly</h2>
      <p class="note">Every entry the screener logs from ${dt(sh.since)} is kept with the grade it had that day and run through your exit rule on daily closes. ${sh.measured} of ${sh.logged} logged entries have prices to measure. Compare it with your own trades: the gap is what timing and discretion cost or add.</p>
      ${rows.length ? `<div class="tscroll"><table><thead><tr><th>Book</th><th class="r">Trades</th><th class="r">Closed / open</th><th class="r">Win rate</th><th class="r">Avg</th><th class="r">Total</th></tr></thead><tbody>
      ${rows.map(r => `<tr><td>${esc(r.group)}</td><td class="r n">${r.n}</td><td class="r n">${r.closed} / ${r.open}</td><td class="r n">${rate(r.winRate)}</td><td class="r n ${cls(r.avgR)}">${R(r.avgR)}</td><td class="r n ${cls(r.totalR)}">${R(r.totalR)}</td></tr>`).join('')}
      ${num(js.trades) ? `<tr><td><b>Your closed trades</b></td><td class="r n">${js.trades}</td><td class="r n">${js.trades} / 0</td><td class="r n">${rate(js.winRate)}</td><td class="r n ${cls(js.expectancyR)}">${R(js.expectancyR)}</td><td class="r n ${cls(js.totalR)}">${R(js.totalR)}</td></tr>` : ''}
      </tbody></table></div>` : '<p class="meta">No measured shadow trades yet: entries appear from the next trigger.</p>'}
      ${(sh.trades || []).length ? `<details class="about"><summary>Grade A shadow trades (${sh.trades.length})</summary><div class="tscroll"><table class="sectbl"><thead><tr><th>Stock</th><th class="r">Entered</th><th class="r">Result</th><th>Now</th></tr></thead><tbody>
        ${sh.trades.map(t => `<tr><td><b>${esc(t.symbol)}</b> <span class="gpill gA">A ${t.score ?? ''}</span></td><td class="r n">${dt(t.entryDate)}</td><td class="r n ${cls(t.r)}">${R(t.r)}</td><td>${t.open ? (t.oneR ? 'Open, past +1R' : 'Open') : `Closed ${dt(t.exitOn)} (${esc(({ STOP: 'stop', COST: 'cost', EMA20: '20 EMA' })[t.how] || t.how || '')})`}</td></tr>`).join('')}
        </tbody></table></div></details>` : ''}`;
  }
  function viewScore() {
    const sc = S.data.scorecard || { rows: [] };
    return `${shadowBlock()}${backtestTable(sc.backtest)}<h2 class="day">Q1 reaction vs what came next</h2><p class="note">${esc(sc.metric)}. This checks the core idea behind the buckets: did stocks with a strong Q1 reaction keep drifting? It fills in as more results are tracked; treat small samples as anecdotes.</p>
      <div class="tscroll"><table><thead><tr><th>Group</th><th class="r">Stocks</th><th class="r">Average</th><th class="r">Median</th><th class="r">Positive</th></tr></thead><tbody>
      ${sc.rows.map(r => `<tr><td>${esc(r.group)}</td><td class="r n">${r.n}</td><td class="r n ${cls(r.avg)}">${pct(r.avg)}</td><td class="r n ${cls(r.median)}">${pct(r.median)}</td><td class="r n">${num(r.winRate) === null ? '—' : num(r.winRate).toFixed(0) + '%'}</td></tr>`).join('')}
      </tbody></table></div>
      <h2 class="day">Entry timing: on the result vs after the concall</h2>
      <p class="note">Every triggered entry is recorded once: the starter taken before the call, and the full entry after it (or when no call is held). Returns run to today, or to the stop if it was hit.</p>
      <div class="tscroll"><table><thead><tr><th>Entry</th><th class="r">Trades</th><th class="r">Average</th><th class="r">Median</th><th class="r">Positive</th><th class="r">Stopped</th></tr></thead><tbody>
      ${(sc.timing || []).map(r => `<tr><td>${esc(r.group)}</td><td class="r n">${r.n}</td><td class="r n ${cls(r.avg)}">${pct(r.avg)}</td><td class="r n ${cls(r.median)}">${pct(r.median)}</td><td class="r n">${num(r.winRate) === null ? '—' : num(r.winRate).toFixed(0) + '%'}</td><td class="r n">${r.stopped ?? 0}</td></tr>`).join('')}
      </tbody></table></div>${runupTable(sc.runup)}`;
  }
  // 2.9.19: does a big run-up into the numbers spoil the reaction and the drift?
  function runupTable(ru) {
    if (!ru || !(ru.rows || []).length) return '';
    const rate = v => num(v) === null ? '—' : num(v).toFixed(0) + '%';
    return `<h2 class="day">Run-up into the result vs drift after it</h2>
      <p class="note">${esc(ru.metric)}. Drift is close to close after the reaction session, so it only counts stocks with at least one session since; it is days old this early in the season. Display only: no rule uses it.</p>
      <div class="tscroll"><table><thead><tr><th>20-day run-up</th><th class="r">Stocks</th><th class="r">Avg reaction</th><th class="r">With drift</th><th class="r">Avg drift</th><th class="r">Median drift</th><th class="r">Positive</th></tr></thead><tbody>
      ${ru.rows.map(r => `<tr><td>${esc(r.group)}</td><td class="r n">${r.n}</td><td class="r n ${cls(r.avgReaction)}">${pct(r.avgReaction)}</td><td class="r n">${r.nDrift}</td><td class="r n ${cls(r.avgDrift)}">${pct(r.avgDrift)}</td><td class="r n ${cls(r.medianDrift)}">${pct(r.medianDrift)}</td><td class="r n">${rate(r.winRate)}</td></tr>`).join('')}
      </tbody></table></div>`;
  }

  function viewHealth() {
    const h = S.data.health || {}, c = S.data.counts || {};
    const box = (l, v) => `<div class="hbox"><span>${l}</span><b>${v ?? '—'}</b></div>`;
    const sa = h.selfAudit || {};
    const tone = { OK: 'good', WARN: 'warn', FAIL: 'bad' };
    const nOk = (sa.checks || []).filter(c => c.status === 'OK').length, nIssue = (sa.checks || []).length - nOk;
    const shown = (sa.checks || []).filter(c => !S.issuesOnly || c.status !== 'OK');
    const audit = (sa.checks || []).length ? `<div class="audit"><h3>Automatic data check <span class="tag ${tone[sa.status] || ''}">${esc(sa.status || '')}</span></h3>
      ${nIssue ? `<button type="button" data-act="issues-only">${S.issuesOnly ? `Show all ${(sa.checks || []).length} checks` : `Show only the ${nIssue} to look at`}</button>` : ''}
      ${shown.map(c => `<div class="arow"><span class="tag ${tone[c.status] || ''}">${esc(c.status)}</span>
        <div><b>${esc(c.check)}</b>${c.count ? ` <span class="muted">(${c.count})</span>` : ''}${(c.examples || []).length ? `<div class="muted">${esc(c.examples.join(', '))}</div>` : ''}${c.status !== 'OK' && c.note ? `<div class="muted">${esc(c.note)}</div>` : ''}</div></div>`).join('')}</div>` : '';
    return audit + `<div class="health">
      ${box('Companies tracked', `${h.activeDashboardEvents ?? '—'} / ${h.eventsTracked ?? '—'}`)}
      ${box('Results declared', h.resultsFiled)}${box('Financials verified', h.financialsVerified)}
      ${box('Financials flagged', h.financialsFlagged)}${box('Reaction measured', h.reactionReady)}
      ${box('Tradeable (liquid)', c.liquid)}${box('Completeness of declared', h.declaredCompletenessPct != null ? Math.round(h.declaredCompletenessPct) + '%' : '—')}
      ${box('Fetch failures', h.fetchesFailed)}${box('Integrity revocations', h.integrity?.revoked)}${box('Duplicates merged', h.integrity?.duplicatesMerged)}${box('Wrong-company links fixed', h.integrity?.identityRepaired)}
      ${box('Price history ready', `${(S.data.items || []).filter(i => P(i).price).length} / ${(S.data.items || []).length}`)}
      ${box('Sector known', `${(S.data.items || []).filter(i => P(i).sectorKey).length} / ${(S.data.items || []).length}`)}
      ${box('Market data as of', esc(S.data.regime?.asOf || '—'))}
    </div><p class="foot">Engine ${esc(S.data.version || '')}. Generated ${S.data.generatedAt ? new Date(S.data.generatedAt).toLocaleString('en-IN') : '—'}.</p>`;
  }

  // ---------- header / chips ----------
  const PAGE_VERSION = '2.9.183';   // must match the engine version (install check)
  function savedBanner() {                                          // 2.9.115
    const sv = S.saved;
    if (!sv) return '';
    const at = sv.at ? new Date(sv.at).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—';
    return `<div class="install-bad saved-copy"><b>${sv.offline ? 'Offline.' : 'Getting the latest…'}</b> Showing the copy saved on this phone (updated ${esc(at)})${sv.offline ? '. It tries again when you come back to the page.' : '.'}</div>`;
  }
  // 2.9.157 (owner, 16 Dec: "Build all 7"): separate times for the live prices and for the evening scan, instead of a
  // version-mismatch note (2.9.157: freshness times, no "out of sync" banner) when the page and data versions differ for a while
  function freshness() {
    const d = S.data || {}, lv = S.liveRaw || {}, t = x => new Date(x).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata' });
    const day = x => { const s = String(x || ''); return s ? `${new Date(s + 'T00:00:00Z').toLocaleDateString('en-IN', { weekday: 'short', timeZone: 'UTC' })} ${dt(s)}` : ''; };
    const lvAt = lv.generatedAt ? new Date(lv.generatedAt) : null, today = istDate();
    const lvDay = lvAt ? new Date(lvAt.getTime() + 330 * 60000).toISOString().slice(0, 10) : null;
    const dv = d.darvas || {}, scanDay = dv.asOf || (d.buyBoard || {}).asOf;
    const parts = [
      lvAt ? `Prices ${lvDay !== today ? day(lvDay) + ' ' : ''}${t(lvAt)}` : 'Prices: none yet',
      scanDay ? `Scan ${day(scanDay)} ${dv.provisional ? 'early close' : 'close'}` : '',
      d.generatedAt ? `Run ${new Date(new Date(d.generatedAt).getTime() + 330 * 60000).toISOString().slice(0, 10) !== today ? day(new Date(new Date(d.generatedAt).getTime() + 330 * 60000).toISOString().slice(0, 10)) + ' ' : ''}${t(d.generatedAt)}` : '',
    ].filter(Boolean);
    return parts.join(' · ');
  }
  function installBanner() {
    const d = S.data || {}, ic = (d.health || {}).installCheck || {};
    const engine = ic.engine || (String(d.version || '').match(/(\d+\.\d+\.\d+)\s*$/) || [])[1];
    const bad = [];
    // 2.9.27: a code push publishes the page at once while the data follows with
    // the next engine run (15-20 min). Newer page + recent data = "updating", not an error.
    const ver = v => String(v || '').split('.').map(Number);
    const newer = (a, b) => { const x = ver(a), y = ver(b); for (let i = 0; i < 3; i++) { if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0); } return false; };
    const ageMin = d.generatedAt ? (Date.now() - new Date(d.generatedAt).getTime()) / 6e4 : Infinity;
    if (engine && engine !== PAGE_VERSION) {
      if (newer(PAGE_VERSION, engine) && ageMin < 90 && ic.ok !== false)
        return `<div class="install-wait"><b>Update in progress.</b> Version ${esc(PAGE_VERSION)} was just published; the data refreshes with the next run (usually within 20 minutes). Figures below are from ${esc(engine)} and still valid.</div>`;
      // 2.9.157: a version gap is usually a run still on its way; say how fresh each file is, not "out of sync"
      return `<div class="install-wait"><b>${esc(freshness())}.</b> ${newer(engine, PAGE_VERSION) ? 'A newer page is out: reload to get it.' : `The data is from version ${esc(engine)}; the next run brings ${esc(PAGE_VERSION)}. Prices and levels shown are still valid.`}</div>`;
    }
    if (ic.ok === false) bad.push(`the engine's two files differ (pead_plus.py ${ic.pead_plus}, pead_v2.py ${ic.engine}); the next push fixes it`);
    return bad.length ? `<div class="install-bad"><b>Engine check.</b> ${esc(bad.join('; '))}.</div>` : '';
  }
  function header() {
    const d = S.data, r = d.regime || {}, c = d.counts || {};
    { const sa = (d.health || {}).selfAudit || {}, hd = $('hdot'), st = sa.status, nI = (sa.checks || []).filter(c => c.status !== 'OK').length;   // 2.9.116
      // WARN = standing coverage notes (illiquid results not parsed and the like), not a broken feed: green, with the count;
      // only FAIL (a source down) turns it red
      hd.hidden = !st; hd.className = 'hdot ' + (st === 'FAIL' ? 'bad' : '');
      hd.textContent = st === 'FAIL' ? `Data problem: ${nI} to check` : st === 'WARN' ? `Data OK, ${nI} note${nI === 1 ? '' : 's'}` : st ? 'Data OK' : ''; hd.title = 'Open Records → Data health'; }
    $('sub').textContent = freshness();   // 2.9.157: live prices, evening scan and data run, each with its own time
    { const o = openRiskPill(), el = $('orisk'); if (el) { el.innerHTML = o; el.hidden = !o; } }
    const tone = { 'RISK-ON': 'on', MIXED: 'mixed', 'RISK-OFF': 'off' }[r.label] || '';
    const br = r.breadth || {}, ad = r.advanceDecline, fl = r.flows;
    const crs = v => { const n = num(v); return n === null ? '—' : `${n >= 0 ? '+' : '−'}₹${Math.abs(n).toLocaleString('en-IN', { maximumFractionDigits: 0 })} Cr`; };
    const gz = !!(d.market && GZ[d.market.regime]);   // 2.9.149: with the gauge, one breadth number (its % above the 50-day)
    const internals = [
      !gz && num(br.above63Pct) !== null ? `Breadth: ${num(br.above63Pct).toFixed(0)}% of tracked stocks above their 63-day average${num(br.above21Pct) !== null ? `, ${num(br.above21Pct).toFixed(0)}% above 21-day` : ''}` : '',
      ad && num(ad.advancePct) !== null ? `NIFTY 500 last session: ${ad.advances} up / ${ad.declines} down` : '',
      fl ? `FII ${crs(fl.fiiNetCr)}, DII ${crs(fl.diiNetCr)} on ${dt(fl.date)}${num(fl.days) > 1 ? ` (last ${fl.days} days: FII ${crs(fl.fii5dCr)}, DII ${crs(fl.dii5dCr)})` : ''}${fl.fiiStreak ? `; FIIs net ${fl.fiiStreak > 0 ? 'buyers' : 'sellers'} ${Math.abs(fl.fiiStreak)} day${Math.abs(fl.fiiStreak) > 1 ? 's' : ''} running` : ''}` : '',
    ].filter(Boolean);
    $('internals').innerHTML = internals.map(t => `<span>${esc(t)}</span>`).join('');
    const g = d.market || null;
    // 2.9.141: market strip (index levels from the last data run) and market-health tiles; display only, no rule reads them
    { const gm = ((d.globalMarkets || {}).markets || []), ix = [];
      if (num(r.last) !== null) ix.push(`<span class="ix lead"><b>${esc(r.index || 'NIFTY 500')}</b><span class="v">${num(r.last).toLocaleString('en-IN', { maximumFractionDigits: 0 })}</span>${num(r.index1d) !== null ? `<span class="${cls(r.index1d)}">${pct(r.index1d, 2)}</span>` : ''}${num(r.index1w) !== null ? `<span class="${cls(r.index1w)}">${pct(r.index1w, 2)}</span><small>1 week</small>` : ''}${num(r.ret20dPct) !== null ? `<span class="${cls(r.ret20dPct)}">${pct(r.ret20dPct)}</span><small>20 days</small>` : ''}</span>`);
      const SN = { 'NIFTY 50': 'Nifty 50', 'NIFTY MIDCAP 150': 'Midcap 150', 'NIFTY SMALLCAP 250': 'Smallcap 250' };     // 2.9.142
      (r.strip || []).filter(m => num(m.last) !== null).forEach(m => ix.push(`<span class="ix"><b>${esc(SN[m.name] || m.name)}</b><span class="v">${num(m.last).toLocaleString('en-IN', { maximumFractionDigits: 0 })}</span>${num(m.chg1dPct) !== null ? `<span class="${cls(m.chg1dPct)}">${pct(m.chg1dPct, 2)}</span>` : ''}${num(m.ret1w) !== null ? `<span class="${cls(m.ret1w)}">${pct(m.ret1w, 2)}</span><small>1 week</small>` : ''}</span>`));
      const nm = { 'S&P 500': 'S&P 500', Nasdaq: 'Nasdaq', 'US VIX': 'VIX', 'USD/INR': 'USD/INR', 'Brent crude': 'Brent', Gold: 'Gold', 'Nikkei 225': 'Nikkei', 'Hang Seng': 'Hang Seng', 'Dollar index': 'DXY', 'US 10Y yield': 'US 10Y' };
      gm.filter(m => num(m.last) !== null).forEach(m => ix.push(`<span class="ix"><b>${esc(nm[m.name] || m.name)}</b><span class="v">${num(m.last).toLocaleString('en-IN', { maximumFractionDigits: num(m.last) < 200 ? 2 : 0 })}</span>${num(m.chg1dPct) !== null ? `<span class="${cls(m.chg1dPct)}">${pct(m.chg1dPct, 2)}</span>` : ''}</span>`));
      $('istrip').innerHTML = ix.join(''); }
    const mhT = (l, v, sub, tone) => `<div class="mh-t ${tone || ''}"><div class="mh-l">${esc(l)}</div><div class="mh-v">${v}</div><div class="mh-s">${esc(sub || '')}</div></div>`;
    const mh = [], tn = (x, mid) => x === null ? '' : x >= mid ? 'good' : 'bad';
    if (ad && num(ad.advancePct) !== null) mh.push(mhT('Advance / decline', `${num(ad.advancePct).toFixed(0)}%`, `${ad.advances} up · ${ad.declines} down`, tn(num(ad.advancePct), 50)));
    if (g && num(g.above50Pct) !== null) mh.push(mhT('Above 50-day', `${num(g.above50Pct).toFixed(0)}%`, `bull at ${g.bullAbove50 ?? 55}%`, num(g.above50Pct) >= (num(g.bullAbove50) ?? 55) ? 'good' : num(g.above50Pct) >= 40 ? 'warn' : 'bad'));
    if (!gz && num(br.above21Pct) !== null) mh.push(mhT('Above 21-day', `${num(br.above21Pct).toFixed(0)}%`, 'short-term trend', tn(num(br.above21Pct), 50)));
    if (!gz && num(br.above63Pct) !== null) mh.push(mhT('Above 63-day', `${num(br.above63Pct).toFixed(0)}%`, 'medium-term trend', tn(num(br.above63Pct), 50)));
    if (g && num(g.highs10d) !== null) mh.push(mhT('New highs / lows', `${g.highs10d} / ${g.lows10d}`, '52-week, last 10 days', num(g.highs10d) >= num(g.lows10d) ? 'good' : 'bad'));
    if (g && num(g.up4_10d) !== null) mh.push(mhT('4% up / down days', `${g.up4_10d} / ${g.dn4_10d}`, `ratio ${num(g.ratio10) !== null ? num(g.ratio10).toFixed(1) : '—'}, last 10 days`, num(g.up4_10d) >= num(g.dn4_10d) ? 'good' : 'bad'));
    if (g && g.index && num(g.index.close) !== null) mh.push(mhT(`${r.index || 'NIFTY 500'} trend`, g.index.aboveEma50 && g.index.aboveSma200 ? 'Up' : !g.index.aboveEma50 && !g.index.aboveSma200 ? 'Down' : 'Mixed', `${g.index.aboveEma50 ? 'above' : 'below'} 50-day, ${g.index.aboveSma200 ? 'above' : 'below'} 200-day`, g.index.aboveEma50 && g.index.aboveSma200 ? 'good' : !g.index.aboveEma50 && !g.index.aboveSma200 ? 'bad' : 'warn'));
    if (fl && num(fl.fiiNetCr) !== null) mh.push(mhT('FII net', crs(fl.fiiNetCr).replace(' Cr', ''), `Cr · DII ${crs(fl.diiNetCr)}`, num(fl.fiiNetCr) >= 0 ? 'good' : 'bad'));
    const mhHtml = mh.length ? `<div class="mh">${mh.join('')}</div>` : '';
    if (mhHtml) $('internals').innerHTML = mhHtml + $('internals').innerHTML;                                    // 2.9.109: the market gauge leads
    if (g && GZ[g.regime]) {
      const f = num(g.riskFactor) ?? 0, rk = num(store.get('risk', 1)) ?? 1;
      $('regime').innerHTML = `<span class="dot ${GZ[g.regime][1]}"></span><b>${GZ[g.regime][0]} market</b>: ${g.regime === 'BEAR' ? 'no new trades' : `${(rk * f).toFixed(2).replace(/\.?0+$/, '')}% risk a trade · max ${g.maxTrades} trades`}${num(g.above50Pct) !== null ? ` · ${num(g.above50Pct).toFixed(0)}% above the 50-day (bull at ${g.bullAbove50 ?? 55}%)` : ''}`;   // 2.9.140: one short line
      $('internals').innerHTML = mhHtml + internals.map(t => `<span>${esc(t)}</span>`).join('') + '<span><a href="#record" data-go="record">Gauge details and the rules</a></span>';
    } else
    $('regime').innerHTML = r.label ? `<span class="dot ${tone}"></span><b>Market ${esc(r.label.toLowerCase())}</b>. ${esc(r.note)}${num(r.ret20dPct) !== null ? ` ${esc(r.index || 'Index')} ${pct(r.ret20dPct)} over 20 days.` : ''}` : `<span class="dot"></span>${esc(r.note && r.note !== 'Index history unavailable' ? r.note : 'Market regime appears after the next data refresh.')}`;
    const decl = declared(), act = decl.filter(it => sig(it)[1] === 'go').length;
    const soon = upcoming().filter(it => { const n = daysTo(it.resultDate); return n !== null && n >= 0 && n <= 7; }).length;
    const sa = (d.health || {}).selfAudit || {};
    const fails = (sa.checks || []).filter(c => c.status === 'FAIL');
    const auditBanner = fails.length ? `<div class="install-bad"><b>Data check found ${fails.length} problem${fails.length > 1 ? 's' : ''}:</b> ${esc(fails.map(c => c.check).join('; '))}. Details in Records → Data health.</div>` : '';
    $('season').innerHTML = savedBanner() + (S.saved ? '' : installBanner()) + auditBanner + (S.tab !== 'setups' ? '' : `<strong>${decl.length}</strong> results declared, <strong>${act}</strong> with an actionable setup, <strong>${soon}</strong> companies reporting in the next 7 days.`);
    // 2.9.114: four tabs (Today, My trades, Stocks, Records); the old tab counts now label the sub-tabs
    const setC = (id, v) => { const el = $(id); if (el) el.textContent = v; };
    const lvT = S.liveRaw || {}, tdy = istDate();
    const nBuy = ((lvT.board && lvT.board.date === tdy ? lvT.board.rows || [] : []).filter(r => !r.held).length)
      + Object.keys(lvT.darvasSetups && lvT.darvasSetups.date === tdy ? lvT.darvasSetups.setups || {} : {}).length
      + radarAll().filter(it => verdict(it)[0] === 'Buy').length;
    const hmT = istHM();
    setC('c-today', nBuy && sessionDay() && hmT <= 930 ? `${nBuy} buy` : '');      // while the market is open
    setC('c-trades', (d.positions || []).length || '');
    const rAll = radarAll().filter(it => !heldPos(it)), rBuy = rAll.filter(it => verdict(it)[0] === 'Buy').length;
    S.cnt = {
      setups: S.liquid ? decl.filter(liquidOk).length : decl.length,
      radar: rBuy ? `${rBuy} buy · ${rAll.length}` : `${rAll.length}`,
      darvas: (() => { const r = (d.darvas || {}).rows || []; const t = r.filter(x => x.entry !== null && x.entry !== undefined).length; return r.length ? (t ? `${t} buy · ${r.length}` : `${r.length}`) : ''; })(),
      setup2: (() => { const b = S2(); if (!b || !b.rows) return ''; const n = s2Split(b.rows).fresh.length; return n ? `${n} new` : ''; })(),   // 2.9.168
      newlist: (() => { const b = NL(); if (!b || !b.rows) return ''; const n = nlReady(b).length, x = Object.values((nlLive() || {}).hits || {}).filter(h => !h.gap).length; return x ? `${x} crossed` : n ? `${n} set` : ''; })(),   // 2.9.169
      watch: upcoming().filter(it => { const n = daysTo(it.resultDate); return (n === null || n >= 0) && (!S.liquid || liquidOk(it)); }).length,
      sectors: (d.sectors || []).length,
      news: (S.data.catalysts ? reactingNews().length : 0) || '',      // 2.9.121: the reacting ones
      intraday: (() => { const t = lvT.intraday; return t && t.date === tdy && (t.picks || []).length ? String(t.picks.length) : ''; })(),
    };
  }

  function chips() {
    const box = $('chips');
    if (!['setups', 'watch'].includes(S.tab)) { box.innerHTML = ''; return; }
    let list = S.tab === 'setups' ? declared() : upcoming();
    if (S.liquid) list = list.filter(liquidOk);                       // 2.9.111: counts match the list shown
    const counts = {};
    list.forEach(it => { const k = P(it).bucket?.code || 'NONE'; counts[k] = (counts[k] || 0) + 1; });
    const labels = { ALL: 'All', CONFIRMATION: 'Confirmation', RE_PEAD: 'Re-PEAD', FRESH_PEAD: 'Fresh PEAD', NO_CONFIRMATION: 'Not confirmed', PENDING: 'Q2 pending',
      WATCH_CONFIRM: 'Q1 held', WATCH_REPEAD: 'Q1 faded', WATCH_FRESH: 'No Q1 setup', NONE: 'No Q1 data' };
    const keys = ['ALL', ...Object.keys(counts).sort((a, b) => counts[b] - counts[a])];
    if (!keys.includes(S.bucket)) S.bucket = 'ALL';
    box.innerHTML = keys.map(k => `<button type="button" class="chip" data-bucket="${k}" aria-pressed="${S.bucket === k}">${labels[k] || k}${k !== 'ALL' ? ` <span class="n">${counts[k]}</span>` : ''}</button>`).join('');
  }

  // 2.9.68: a long explanation at the top of a tab folds into "How to read this" (one tap to open).
  function foldNotes(root) {
    const p = [...root.children].slice(0, 4).find(el => el.matches('p.note:not(.warn-t):not(.keep)'));
    if (!p || p.textContent.length < 140) return;
    const d = document.createElement('details');
    d.className = 'about';
    d.innerHTML = '<summary>How to read this</summary>';
    p.replaceWith(d);
    p.className = '';
    d.appendChild(p);
  }
  function render() {
    if (!S.data) return;
    header(); chips();
    $('controls').style.display = ['screen', 'setups', 'radar', 'watch', 'sectors'].includes(S.tab) ? '' : 'none';
    $('sizing').style.display = S.tab === 'setups' || S.gear ? '' : 'none';   // 2.9.116: or opened from ⚙ on any tab
    $('gear').setAttribute('aria-expanded', String(!!S.gear));
    // 2.9.19: a hint only; the risk input keeps whatever the viewer typed.
    const mk = S.data.market, rOff = (S.data.regime || {}).label === 'RISK-OFF', rNow = num(store.get('risk', 1));
    $('riskhint').innerHTML = mk && GZ[mk.regime]   // 2.9.149: from the market gauge when it exists
      ? (mk.regime === 'BEAR' ? '<span class="tag bad">Bear market: no new trades</span>' : mk.regime === 'MIXED' && rNow !== null ? `<span class="tag warn">Mixed market: ${(rNow * (num(mk.riskFactor) ?? 0.75)).toFixed(2).replace(/\.?0+$/, '')}% a trade at your ${rNow}%</span>` : '')
      : rOff && rNow !== null && rNow > 0.5 ? '<span class="tag warn">Market risk-off: suggested 0.5% risk</span>' : '';
    $('liquid').parentElement.style.display = S.tab === 'sectors' ? 'none' : '';
    $('sort').style.display = S.tab === 'setups' ? '' : 'none';
    $('dir').style.display = S.tab === 'setups' ? '' : 'none';
    // 2.9.114: four top tabs; Stocks and Records have sub-tabs (the old tabs, nothing removed)
    const top = TOP_OF[S.tab] || 'today', subs = SUBS[top];
    document.querySelectorAll('.tab').forEach(t => t.setAttribute('aria-selected', String(t.dataset.top === top)));
    const sb = $('subtabs');
    sb.innerHTML = subs ? subs.map(([k, l]) => `<button type="button" class="stab" data-sub="${k}" aria-pressed="${k === S.tab}">${l}${(S.cnt || {})[k] ? ` <span class="c">${(S.cnt || {})[k]}</span>` : ''}</button>`).join('') : '';
    sb.style.display = subs ? '' : 'none';
    // 2.9.48: move the strip sideways only (scrollIntoView also scrolled the page)
    const active = sb.querySelector('[aria-pressed="true"]');
    if (active && sb.scrollTo) sb.scrollTo({ left: Math.max(0, active.offsetLeft - sb.offsetLeft - (sb.clientWidth - active.offsetWidth) / 2) });
    const fresh = S.lastTab !== S.tab; S.lastTab = S.tab;
    $('view').classList.toggle('enter', fresh);
    $('view').innerHTML = { today: viewToday, record: viewRecord, news: viewNews, drivers: viewDrivers, screen: viewScreen, setups: viewSetups, radar: viewRadar, trades: viewTrades, darvas: viewDarvas, setup2: viewSetup2, newlist: viewNewlist, intraday: viewIntraday, watch: viewWatch, sectors: viewSectors, score: viewScore, health: viewHealth }[S.tab]();
    if (S.data.positions && S.data.positions.length) $('view').insertAdjacentHTML('afterbegin', actionStrip());   // 2.9.147
    foldNotes($('view'));
    if (S.hashTarget) { const el = document.getElementById(S.hashTarget); if (el) { el.scrollIntoView({ block: 'start' }); S.hashTarget = null; } }
  }

  // ---------- events ----------
  // 2.9.114: go(tab) opens any inner view; a top tab reopens the sub-tab last used under it
  function go(tab, keepScroll) {
    if (!TOP_OF[tab]) tab = 'today';
    S.tab = tab; S.bucket = 'ALL'; S.setupsShown = 15;
    store.set('tab', tab); if (SUBS[TOP_OF[tab]]) store.set('sub:' + TOP_OF[tab], tab);
    render(); if (!keepScroll) window.scrollTo(0, 0);
  }
  document.querySelectorAll('.tab').forEach(t => t.addEventListener('click', () => {
    const top = t.dataset.top, subs = SUBS[top], last = subs ? store.get('sub:' + top, subs[0][0]) : top;
    go(subs && !subs.some(x => x[0] === last) ? subs[0][0] : last, true);
  }));
  $('gear').addEventListener('click', () => { S.gear = !S.gear; render(); if (S.gear) $('sizing').scrollIntoView({ block: 'nearest' }); });   // 2.9.116
  $('hdot').addEventListener('click', () => go('health'));
  $('subtabs').addEventListener('click', e => { const b = e.target.closest('[data-sub]'); if (b) go(b.dataset.sub, true); });
  $('internals').addEventListener('click', e => { const a = e.target.closest('[data-go]'); if (a) { e.preventDefault(); go(a.dataset.go); } });   // 2.9.109
  $('q').addEventListener('input', e => { S.q = e.target.value.trim(); render(); });
  $('liquid').addEventListener('change', e => { S.liquid = e.target.checked; store.set('liquid', S.liquid); render(); });
  $('sort').addEventListener('change', e => { S.sort = e.target.value; store.set('sort', S.sort); render(); });
  const showDir = () => { $('dir').textContent = S.dir === 'asc' ? '↑ Low → high' : '↓ High → low'; $('dir').setAttribute('aria-label', S.dir === 'asc' ? 'Ascending' : 'Descending'); };
  $('dir').addEventListener('click', () => { S.dir = S.dir === 'asc' ? 'desc' : 'asc'; store.set('dir', S.dir); showDir(); render(); });
  $('chips').addEventListener('click', e => { const b = e.target.closest('[data-bucket]'); if (b) { S.bucket = b.dataset.bucket; render(); } });
  ['cap', 'risk', 'pcap'].forEach(id => $(id).addEventListener('change', e => { store.set(id, num(e.target.value)); render(); }));
  $('view').addEventListener('click', e => {
    const dg = e.target.closest('[data-go]'); if (dg) { e.preventDefault(); go(dg.dataset.go); return; }      // 2.9.114
    const bc = e.target.closest('[data-act="big-chart"]'); if (bc) { e.preventDefault(); e.stopPropagation(); openBig(bc.dataset.sym, bc.dataset.ov); return; }   // 2.9.147
    const sg = e.target.closest('[data-seg]'); if (sg) { store.set('seg.' + sg.dataset.seg, sg.dataset.v); render(); window.scrollTo(0, Math.min(window.scrollY, $('view').offsetTop)); return; }   // 2.9.139
    const rf = e.target.closest('[data-act="refresh-now"]');                // 2.9.116: skips every cache
    if (rf) { rf.disabled = true; rf.textContent = 'Refreshing…'; loadFresh(false, true); pullLive(false, true).finally(() => render()); return; }
    const tl = e.target.closest('a[href^="#t-"]');                       // 2.9.114: a trade on Today opens it in My trades
    if (tl && S.tab !== 'trades') { e.preventDefault(); S.hashTarget = tl.getAttribute('href').slice(1); go('trades'); return; }
    if (e.target.closest('[data-act="show-illiquid"]')) { S.liquid = false; $('liquid').checked = false; render(); return; }
    if (e.target.closest('[data-act="issues-only"]')) { S.issuesOnly = !S.issuesOnly; render(); return; }
    if (e.target.closest('[data-act="more-setups"]')) { const y = window.scrollY; S.setupsShown = (S.setupsShown || 15) + 15; render(); window.scrollTo(0, y); return; }
    const sr = e.target.closest('[data-act="sector-results"]');
    if (sr) { S.tab = 'setups'; S.q = sr.dataset.sector; $('q').value = S.q; S.bucket = 'ALL'; render(); window.scrollTo(0, 0); return; }
    const cp = e.target.closest('[data-copy]');
    if (cp) {
      const txt = copyText(cp.dataset.copy, S_COPY[cp.dataset.key] || []), msg = document.querySelector(`[data-copy-msg="${cp.dataset.key}"]`);
      const done = ok => { if (msg) msg.textContent = ok ? (cp.dataset.copy === 'tv' ? 'Copied: in TradingView, Watchlist → Import list / paste.' : 'Copied as CSV.') : 'Copy blocked by the browser.'; };
      (navigator.clipboard ? navigator.clipboard.writeText(txt).then(() => done(true), () => done(false)) : done(false));
      return;
    }
    if (e.target.closest('[data-act="export-trades"]')) { exportTrades(); return; }
    const qx = e.target.closest('[data-act="qty-copy"]');
    if (qx) {
      const out = (S.data.positions || []).map(p => { let q = null; try { q = localStorage.getItem('qty:' + p.symbol); } catch (err) { /* blocked */ } return q ? `${p.symbol}=${q}` : null; }).filter(Boolean).join(';');
      const m = $('qty-msg'); (navigator.clipboard ? navigator.clipboard.writeText(out).then(() => { if (m) m.textContent = out ? 'Copied. Paste it on your other device.' : 'No quantities entered yet.'; }, () => { if (m) m.textContent = out; }) : (m && (m.textContent = out)));
      return;
    }
    if (e.target.closest('[data-act="qty-apply"]')) {
      const v = ($('qty-in') || {}).value || '';
      let n = 0;
      v.split(/[;,\s]+/).forEach(pair => { const m = pair.match(/^([A-Za-z0-9&-]+)=(\d+)$/); if (m) { try { localStorage.setItem('qty:' + m[1].toUpperCase(), m[2]); n += 1; } catch (err) { /* blocked */ } } });
      render(); const m = $('qty-msg'); if (m) m.textContent = n ? `Saved ${n} quantit${n > 1 ? 'ies' : 'y'} on this device.` : 'Nothing recognised (format HCLTECH=114;GROWW=750).';
      return;
    }
    const sc = e.target.closest('[data-scr]');
    if (sc) {
      const st = scrState(), k = sc.dataset.scr;
      if (k === '__more') st.shown += 60;
      else if (k === '__cols') { st.all = !st.all; store.set('scrAll', st.all ? '1' : ''); }
      else if (k === '__chips') { st.allF = !st.allF; store.set('scrAllF', st.allF ? '1' : ''); }
      else { if (k === '__clear') { st.f = {}; st.sec = st.ind = ''; store.set('scrSec', ''); store.set('scrInd', ''); } else st.f[k] = !st.f[k]; st.shown = 60; store.set('scr2', JSON.stringify(st.f)); }
      const cl = document.querySelector('.scr-chips')?.scrollLeft || 0, y = window.scrollY;
      render(); const c2 = document.querySelector('.scr-chips'); if (c2) c2.scrollLeft = cl; window.scrollTo(0, y); return;
    }
    const sh = e.target.closest('[data-scrsort]');
    if (sh) {
      const st = scrState(), k = sh.dataset.scrsort, left = sh.closest('.tscroll')?.scrollLeft || 0;
      if (st.sort === k) st.dir = st.dir === 'asc' ? 'desc' : 'asc'; else { st.sort = k; st.dir = ['sym', 'risk', 'trig'].includes(k) ? 'asc' : 'desc'; }
      store.set('scrSort', st.sort); store.set('scrDir', st.dir); render();
      const w = document.querySelector('.scr-wrap'); if (w) w.scrollLeft = left;
      return;
    }
    const srw = e.target.closest('.scr-row');
    if (srw && !e.target.closest('a')) {
      const id = srw.dataset.id, top = srw.getBoundingClientRect().top, left = srw.closest('.tscroll')?.scrollLeft || 0;
      S.open.has(id) ? S.open.delete(id) : S.open.add(id); render();
      const w = document.querySelector('.scr-wrap'); if (w) w.scrollLeft = left;
      const again = [...document.querySelectorAll('.scr-row')].find(r => r.dataset.id === id);
      if (again) window.scrollBy(0, again.getBoundingClientRect().top - top);
      return;
    }
    const sm = e.target.closest('[data-act="s2-seen"]'); if (sm) { store.set(sm.dataset.k, !store.get(sm.dataset.k, false)); render(); return; }   // 2.9.168
    const ss = e.target.closest('[data-act="s2-save"]');
    if (ss) {
      const box = ss.closest('.s2-f'), v = f => box.querySelector(`[data-f="${f}"]`).value, p = num(v('p')), st = num(v('st')), d = String(v('d') || ''), msg = box.querySelector('[data-f="msg"]');
      const bad = !(p > 0) || !(st > 0) ? 'Type the price you paid and the stop.' : !(st < p) ? 'The stop has to be below the price you paid.' : !/^\d{4}-\d\d-\d\d$/.test(d) || d > istDate() ? 'Pick the day you bought it.' : '';
      if (bad) { msg.textContent = bad; return; }
      store.set('s2t', [...s2Trades(), { id: ss.dataset.sym + ':' + Date.now(), s: ss.dataset.sym, d, p, st, sec: ss.dataset.sec }]);
      S.open.delete('s2b:' + ss.dataset.sym); render(); window.scrollTo(0, 0); return;
    }
    const sd = e.target.closest('[data-act="s2-del"]');
    if (sd) { const k = 's2x:' + sd.dataset.id; if (S.open.has(k)) { S.open.delete(k); store.set('s2t', s2Trades().filter(t => t.id !== sd.dataset.id)); } else S.open.add(k); render(); return; }
    const ns = e.target.closest('[data-act="nl-save"]');               // 2.9.176
    if (ns) {
      const box = ns.closest('.s2-f'), v = f => box.querySelector(`[data-f="${f}"]`).value, p = num(v('p')), st = num(v('st')), d = String(v('d') || ''), msg = box.querySelector('[data-f="msg"]');
      const bad = !(p > 0) || !(st > 0) ? 'Type the price you paid and the stop.' : !(st < p) ? 'The stop has to be below the price you paid.' : !/^\d{4}-\d\d-\d\d$/.test(d) || d > istDate() ? 'Pick the day you bought it.' : '';
      if (bad) { msg.textContent = bad; return; }
      store.set('nlt', [...nlTrades(), { id: ns.dataset.sym + ':' + Date.now(), s: ns.dataset.sym, d, p, st, sec: ns.dataset.sec }]);
      S.open.delete('nlb:' + ns.dataset.sym); render(); window.scrollTo(0, 0); return;
    }
    const nd = e.target.closest('[data-act="nl-del"]');
    if (nd) { const k = 'nlx:' + nd.dataset.id; if (S.open.has(k)) { S.open.delete(k); store.set('nlt', nlTrades().filter(t => t.id !== nd.dataset.id)); } else S.open.add(k); render(); return; }
    const tg = e.target.closest('[data-act="tog"]'); if (tg) { const k = tg.dataset.k; S.open.has(k) ? S.open.delete(k) : S.open.add(k); render(); return; }   // 2.9.157
    const hrow = e.target.closest('.hrow'); if (hrow) { const k = 'heat:' + hrow.dataset.hsector; S.open.has(k) ? S.open.delete(k) : S.open.add(k); render(); return; }   // 2.9.126
    if (e.target.closest('[data-act="ind-all"]')) { S.open.add('indlist'); render(); return; }
    if (e.target.closest('[data-act="heat-all"]')) { S.open.add('heatall'); render(); return; }   // 2.9.133
    const pf_ = e.target.closest('[data-act="patf"]'); if (pf_) { S.patF = pf_.dataset.v; render(); return; }   // 2.9.132
    if (e.target.closest('[data-act="patboard-all"]')) { S.open.add('patboard'); render(); return; }   // 2.9.130
    const sall = e.target.closest('[data-act="sector-all"]'); if (sall) { S.open.add('secall:' + sall.dataset.sector); render(); return; }
    const tp = e.target.closest('[data-act="tip"]'); if (tp) { S.tip = tp.dataset.sym; render(); return; }      // 2.9.182
    const ost = e.target.closest('[data-act="open-stock"]'); if (ost) { S.q = ost.dataset.sym; const qi = $('q'); if (qi) qi.value = S.q; go('screen'); return; }
    const srow = e.target.closest('.srow'); if (srow) { const k = 'sector:' + srow.dataset.sector; S.open.has(k) ? S.open.delete(k) : S.open.add(k); render(); return; }
    const row = e.target.closest('.row'); if (row && !e.target.closest('a')) {
      const id = row.dataset.id, top = row.getBoundingClientRect().top;
      S.open.has(id) ? S.open.delete(id) : S.open.add(id); render();
      const again = [...document.querySelectorAll('.row')].find(r => r.dataset.id === id);      // keep the tapped row where it was
      if (again) window.scrollBy(0, again.getBoundingClientRect().top - top);
    }
  });
  $('view').addEventListener('submit', e => { if (e.target.id !== 'tipf') return; e.preventDefault(); S.tip = $('tipq').value.trim(); render(); });      // 2.9.182
  $('view').addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && (e.target.classList.contains('row') || e.target.classList.contains('srow') || e.target.classList.contains('hrow') || e.target.classList.contains('secstk-row') || e.target.dataset.act === 'open-stock' || e.target.dataset.act === 'big-chart')) { e.preventDefault(); e.target.click(); } });
  const applyTheme = t => { if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme; const dk = (t || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')) === 'dark'; $('theme').textContent = dk ? '☀' : '☾'; $('theme').title = dk ? 'Light mode' : 'Dark mode'; $('theme').setAttribute('aria-label', $('theme').title); };   // 2.9.140: icon
  $('theme').addEventListener('click', () => { const cur = document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'); const next = cur === 'dark' ? 'light' : 'dark'; store.set('theme', next); applyTheme(next); });

  // ---------- boot ----------
  S.tab = store.get('tab', 'today');
  if (!store.get('seen4tabs', false)) { S.tab = 'today'; store.set('seen4tabs', true); }   // 2.9.114: Today opens first once
  if (!TOP_OF[S.tab]) S.tab = 'today';
  // 2.9.74: links from alerts: #t-SYMBOL opens that trade, #s-SYMBOL finds the stock in the screener; #today,
  // #darvas (the 3 pm alert), #intraday (the 9:20 alert's link) and any other view name open that view.
  const hashTab = (location.hash || '').slice(1);
  if (TOP_OF[hashTab]) S.tab = hashTab;
  const hashLink = (location.hash || '').match(/^#([ts])-([A-Za-z0-9&-]+)$/);
  if (hashLink) {
    S.tab = hashLink[1] === 't' ? 'trades' : 'screen';
    if (hashLink[1] === 's') { S.q = hashLink[2].toUpperCase(); const qi = $('q'); if (qi) qi.value = S.q; }
    S.hashTarget = hashLink[1] === 't' ? 't-' + hashLink[2].toUpperCase() : null;
  } S.liquid = store.get('liquid', true); S.sort = store.get('sort', 'conviction');
  S.dir = store.get('dir', 'desc');
  if (!$('sort').querySelector(`option[value="${S.sort}"]`)) S.sort = 'conviction';
  $('liquid').checked = S.liquid; $('sort').value = S.sort; showDir();
  $('cap').value = store.get('cap', 1000000); $('risk').value = store.get('risk', 1); $('pcap').value = store.get('pcap', 15);
  applyTheme(store.get('theme', null));
  // 2.9.54: load the slim page.json (a few MB) instead of the 50+ MB intelligence.json; fall back to the
  // full file until the first run has written page.json. 'no-cache' revalidates, so an unchanged file
  // is not downloaded again.
  const getJson = (f, bust) => fetch(f + '?t=' + (bust ? Date.now() : Math.floor(Date.now() / 60000)), { cache: bust ? 'reload' : 'no-cache' }).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); });
  // 2.9.59: live prices (Upstox, every 5 minutes in market hours) from live.json, laid over the
  // published data. Plans and stops still use daily closes; only the price shown is live.
  function applyLive(lv) {
    const d = S.data;
    if (!d || !lv || !lv.prices || !lv.generatedAt) return false;
    const at = lv.generatedAt, ageMin = (Date.now() - new Date(at)) / 60000;
    if (!(ageMin >= -5 && ageMin < 40)) return false;              // older than 40 minutes: not live any more
    let changed = false;
    for (const it of d.items || []) {
      const q = lv.prices[it.symbol], pl = (it.plus = it.plus || {});
      if (!q || num(q[0]) === null) continue;
      if (pl.live && pl.live.at && String(pl.live.at) > String(at)) continue;
      const entry = num(pl.plan && pl.plan.entry), price = num(q[0]);
      const dist = entry ? (price - entry) / entry * 100 : null;
      pl.live = { price, at, source: 'UPSTOX', entry, distancePct: dist,
        state: dist === null ? null : dist >= 0 ? 'ABOVE_TRIGGER' : dist >= -2 ? 'NEAR_TRIGGER' : 'BELOW_TRIGGER' };
      changed = true;
    }
    for (const p of d.positions || []) {
      const q = lv.prices[p.symbol]; if (!q || num(q[0]) === null) continue;
      const e = num(p.entryPrice), r = num(p.riskPerShare);
      p.last = num(q[0]); p.live = true; p.at = at;
      const c = num(p.avgPrice) ?? e;
      if (c) p.pnlPct = (p.last / c - 1) * 100;
      if (e && r) p.rNow = (p.last - e) / r;
      changed = true;
    }
    d.liveAt = at;
    return changed;
  }
  function marketOpenIST() {
    const n = new Date(Date.now() + (330 + new Date().getTimezoneOffset()) * 60000), m = n.getHours() * 60 + n.getMinutes();
    return sessionDay() && m >= 555 && m <= 935;
  }
  // 2.9.131 (owner, 9 Dec 3:08 pm: prices 21 minutes old in the buy window): the website copy of live.json only changes
  // when GitHub Pages finishes publishing (about 4 minutes), and every new commit cancels the publish in progress, so in
  // the 3 pm rush it could fall 20+ minutes behind. The same file is read straight from the repository (raw), which is
  // current seconds after the live job commits; the newer of the two copies is used.
  const RAW_LIVE = 'https://raw.githubusercontent.com/rajpurohitchethan-ai/pead-scanner/main/live.json';
  const rawLive = () => fetch(RAW_LIVE + '?t=' + Date.now(), { cache: 'no-store' }).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); });
  const newestLive = bust => Promise.allSettled([rawLive(), getJson('live.json', bust)]).then(rs => {
    const ok = rs.filter(r => r.status === 'fulfilled' && r.value && r.value.generatedAt).map(r => r.value);
    if (!ok.length) throw new Error('no live.json');
    return ok.sort((a, b) => String(b.generatedAt).localeCompare(String(a.generatedAt)))[0];
  });
  function pullLive(first, bust) {
    return newestLive(bust).then(lv => {
      S.liveRaw = lv || {};                                          // 2.9.96: the Darvas 3 pm list and confirmations
      const ch = applyLive(lv);
      if (ch || (S.tab === 'darvas' && (lv.darvasList || lv.darvasSetups)) || (S.tab === 'intraday' && lv.intraday) || (S.tab === 'setup2' && lv.setup2) || (S.tab === 'newlist' && lv.newListings) || (S.tab === 'today' && (lv.board || lv.darvasSetups)) || (first && (lv.intraday || lv.board))) { const y = window.scrollY; render(); if (!first) window.scrollTo(0, y); }
    }).catch(() => {});
  }
  // every 5 minutes in market hours; every 2 minutes in the 2:55-3:30 pm buy window
  let lastPull = 0;
  setInterval(() => { if (!S.data || !marketOpenIST() || document.hidden) return; const hm = istHM(), gap = hm >= 895 && hm <= 930 ? 2 : 5;
    if (Date.now() - lastPull >= gap * 60000 - 5000) { lastPull = Date.now(); pullLive(false); } }, 60000);
  // 2.9.115 (owner, 7 Dec: "faster opening"): the last page.json is kept on this phone (Cache Storage). It is drawn at
  // once with a line saying it is the saved copy, while the fresh file downloads; then the fresh one replaces it. Offline,
  // the saved copy stays up with an "offline" line. Nothing is worked out from the saved copy that the fresh one would not.
  const DATA_CACHE = 'pead-data-v1';
  let freshIn = false;
  const savedPage = () => { try { return window.caches ? caches.open(DATA_CACHE).then(c => c.match('page.json')).then(r => r ? r.json() : null).catch(() => null) : Promise.resolve(null); } catch (e) { return Promise.resolve(null); } };
  const freshPage = bust => fetch('page.json?t=' + (bust ? Date.now() : Math.floor(Date.now() / 60000)), { cache: bust ? 'reload' : 'no-cache' }).then(r => {
    if (!r.ok) throw new Error(r.status);
    try { if (window.caches) { const c2 = r.clone(); caches.open(DATA_CACHE).then(c => c.put('page.json', c2)).catch(() => {}); } } catch (e) { /* storage blocked */ }
    return r.json();
  });
  const savedP = savedPage().then(d => {
    if (!d || freshIn || S.data || !Array.isArray(d.items)) return;
    S.data = d; S.saved = { at: d.generatedAt, offline: false }; render(); pullLive(true);
  });
  let loading = false;
  function loadFresh(first, bust) {
    if (loading) return; loading = true; S.loadedAt = Date.now();
    freshPage(bust).catch(e => first ? getJson('intelligence.json') : Promise.reject(e))
      .then(d => {
        loading = false; freshIn = true;
        if (!first && S.data && !S.saved && d.generatedAt === S.data.generatedAt) return;   // same file: nothing to redraw
        const had = !!S.data, y = window.scrollY;
        S.data = d; S.saved = null;
        if (S.liveRaw) applyLive(S.liveRaw);
        render(); if (had) window.scrollTo(0, y);
        pullLive(true);
        if (!d.moreFile) return;
        // the illiquid rest arrives after the page is up; a mismatched file (another run) is ignored
        getJson(d.moreFile).then(m => {
          if (!m || m.generatedAt !== d.generatedAt || !Array.isArray(m.items) || S.data !== d) return;
          const y2 = window.scrollY;
          S.data.items = S.data.items.concat(m.items); S.data.moreLoaded = true;
          render(); window.scrollTo(0, y2);
        }).catch(() => {});
      })
      .catch(err => { loading = false; return savedP.then(() => {          // wait for the saved copy before giving up
        if (S.data && S.saved) { S.saved.offline = true; render(); return; }
        if (S.data) return;                                                 // a failed refresh keeps what is shown
        $('view').innerHTML = `<div class="empty">Could not load the data (${esc(err.message)}). Reload the page to try again; it shows data once the engine has published at least once.</div>`;
      }); });
  }
  loadFresh(true);
  // 2.9.115: an installed app has no pull-to-refresh and stays open in the background, so the data is fetched again when
  // it comes back after 5+ minutes and every 15 minutes while on screen ('no-cache' revalidates: an unchanged file is
  // not downloaded again).
  document.addEventListener('visibilitychange', () => {
    if (document.hidden || !S.data) return;
    if (Date.now() - (S.loadedAt || 0) > 5 * 60000) loadFresh(false);
    if (marketOpenIST()) pullLive(false);
  });
  setInterval(() => { if (!document.hidden && S.data && Date.now() - (S.loadedAt || 0) > 15 * 60000) loadFresh(false); }, 60000);
  // 2.9.115: installable as an app (manifest.webmanifest, sw.js); the service worker only helps offline
  try { if ('serviceWorker' in navigator && location.protocol === 'https:') navigator.serviceWorker.register('sw.js').catch(() => {}); } catch (e) { /* not supported */ }
})();
