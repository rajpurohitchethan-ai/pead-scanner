# New listings that crossed the box high (or the previous day's high) and closed back below (26 Dec 2026)
Ask (Chethan, 26 Dec): these "can have a good potential for a next day". Research plus a display change (2.9.175). No rule changed.

Data: every NSE mainboard listing since Mar 2018 in research-daily / -daily2 / -daily3 (561 listings, incl. ones that collapsed), sessions 3-119, Rs 5 Cr a day,
NIFTY 500 above its 50 EMA, to 2 Dec 2026. Box = the live rule's box. Cost 0.6%, 5% stop judged on the close, PEAD exit. The same set-up gives the approved rule +0.51R (approved test: +0.55R).

## Verdict: partly right. About as good as a normal box buy, not better. Previous-day-high version: no edge.
1. 53% of box crossings (690 of 1,306) close back under the box.
2. After such a close, next day +0.48% on average (median 0, 50% up), against +0.21% for a stock waiting in its box and +0.73% for one that closed above. The +0.26 point lead over waiting is about 2 standard errors. A one-day trade loses 0.12% after costs.
3. Next session: 55% trade above the box again, 28% close above it; 34% trade above the failed day's high, 18% close above it.
4. Trades:
| Buy | n | all | 2018-23 | 2024-26 | stop as an intraday order, 2024-26 |
|---|---|---|---|---|---|
| that close | 690 | +0.45R | +0.85R | +0.20R | +0.04R |
| next session above the box high | 368 | +0.42R | +0.85R | +0.15R | -0.12R |
| next session above the failed day's high | 233 | +0.59R | +1.01R | +0.33R (144) | +0.09R |
| normal box buy-stop (comparison) | 663 | +0.45R | +0.90R | +0.11R | -0.33R |
| closed above the box: buy that close | 616 | +0.62R | +0.83R | +0.46R | +0.31R |
Standard errors are 0.2-0.3R, so these do not differ reliably.
5. Depth (looked at after the main result, so a hint): closed within 2% of the box +0.80R at the close (387), further below about 0.0R (303).
6. The approved buy-stop that filled on a failed day made -0.08R (2024-26 -0.37R) against +1.17R when the day closed above. Selling at that close is not better: the stock did +0.45R from there.
7. Previous day's high crossed, closed below, no box cross: 6,119 cases, next day +0.05% against +0.13% for any day. Within 10% of the high: +0.18% against +0.11% for no cross. 10%+ below the high: nothing.

## Account (10 seeds; ranges about +-5 points)
Both market filters (live rule): live set 28.2% a year; + the approved rule 35.8% / 21% fall / 34.5% in 2024-26; + also buying the failed day's high next session 38.3% / 21% / 37.3%. With the NIFTY 500 filter only 31.4 -> 33.7%. Better in both but well inside the seed range: February candidate, not proven.

## How far to trust it
2024-26 is much weaker than 2018-23, and the top 1% of trades is a third to a half of the average. Daily bars: a buy and a stop on one day cannot be ordered. The approved backtest leaves out a second buy within 3 sessions of a cross; the live list only skips the next session.
24 Dec 2026 cases: INTEGRIS, ARMEE, GUJVICTORY. Data for them comes from the page, not from this test.
Files: base.py (loader), study.py, study2.py, fl_acct.py (runs in the rebuilt lab, s8/), out_*.txt.
