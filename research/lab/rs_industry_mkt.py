exec(open('rs_industry_bt.py').read().split("for six, lab6 in")[0])
ix = json.load(open(R + '/master/index_nifty500.json')); ix2 = json.load(open(SD + '/nifty500.json'))
MK = {**pp.market_ok_by_date(ix2['dates'], ix2['closes']), **pp.market_ok_by_date(ix['dates'], ix['closes'])}
mk = run(False, 0, 0, 'market'); mkt = defaultdict(list)
for d, _, r in mk: mkt[d].append(r)
print("3-month RS, rebalances where the market filter is known (from mid-March):")
for lab, rows in (('MARKET', mk), ('top 10 RS stocks, any industry', run(False, 10, 1, 'top_rs_any')),
                  ('top 3 RS industries x top 3 stocks', run(False, 3, 3, 'rs')),
                  ('top 4 industries, highest RS not 15%+ above 50-day', run(False, 4, 2, 'rs_not_extended'))):
    for ok, nm in ((True, 'NIFTY 500 above its 50 EMA'), (False, 'NIFTY 500 below')):
        sel = [x for x in rows if MK.get(x[0]) is ok]
        per = defaultdict(list)
        for d, _, r in sel: per[d].append(r)
        if per:
            print(f"  {lab:52s} {nm:28s} rebalances {len(per):2d}  20-day avg {np.mean([np.mean(v) for v in per.values()]):+5.2f}%")
