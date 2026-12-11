import pickle, pead8
E = pickle.load(open('events_true.pkl', 'rb'))
IR = pickle.load(open('ir.pkl', 'rb'))
rows = pead8.build_rows(E, IR)
pickle.dump(rows, open('pead8_rows.pkl', 'wb'))
pead8.report(rows, 'True result days 2018-2026 (BSE announcements to Mar 2025, NSE listing after)')
for kind in ('CUR', 'DAY0'):
    for key in ('owner', 'darvas'):
        pead8.filters(rows, kind, key)
