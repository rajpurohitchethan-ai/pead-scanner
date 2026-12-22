"""One-off research fetch (US auto-component lead study): daily history from Yahoo via yfinance.
Writes data/<TICKER>.csv (date,open,high,low,close,adjclose,volume). Research only; not used by the engine."""
import os, time
import yfinance as yf

TICKERS = ['APTV', 'ATI', 'AXL', 'BWA', 'CARZ', 'CE', 'CF', 'COPX', 'DAN', 'DCH', 'DOW', 'EMN', 'GDX', 'GRID', 'HUN', 'HWM', 'IAI', 'IGV', 'IHI', 'ITA', 'ITB', 'IYT', 'JETS', 'KBE', 'KIE', 'KRE', 'LEA', 'LIT', 'LYB', 'MEC', 'MOO', 'MOS', 'NNBR', 'NTR', 'PAVE', 'PBJ', 'PKOH', 'RBC', 'SLX', 'SMH', 'SOCL', 'SPY', 'TAN', 'TKR', 'URA', 'XBI', 'XHB', 'XLE', 'XLF', 'XLI', 'XLK', 'XLP', 'XLU', 'XME', 'XOP', 'XPH', 'XRT', '^GSPC', '^CRSLDX', '^CNXAUTO']
os.makedirs('data', exist_ok=True)
ok, bad = [], []
for t in TICKERS:
    for attempt in range(3):
        try:
            df = yf.download(t, start='2013-01-01', interval='1d', auto_adjust=False, progress=False, threads=False)
            if df is None or df.empty:
                raise RuntimeError('empty')
            if hasattr(df.columns, 'levels'):
                df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
            df = df.rename(columns={'Open': 'open', 'High': 'high', 'Low': 'low', 'Close': 'close', 'Adj Close': 'adjclose', 'Volume': 'volume'})
            df.index.name = 'date'
            df[['open', 'high', 'low', 'close', 'adjclose', 'volume']].to_csv(f"data/{t.replace('^', 'IDX_')}.csv", float_format='%.6f')
            ok.append(f"{t} {len(df)} {df.index[0].date()} {df.index[-1].date()}")
            break
        except Exception as e:
            if attempt == 2:
                bad.append(f"{t} {e}")
            time.sleep(3)
open('data/_log.txt', 'w').write('OK\n' + '\n'.join(ok) + '\nFAILED\n' + '\n'.join(bad) + '\n')
