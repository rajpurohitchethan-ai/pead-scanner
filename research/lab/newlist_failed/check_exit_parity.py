import json, random, subprocess, sys; sys.path.insert(0,'/home/claude/pead-scanner'); import pead_plus as pp
from datetime import date
JS=open('/home/claude/pead-scanner/intelligence.js',encoding='utf-8').read(); blk=JS[JS.index("  function nlPead(t, bars, e0) {"):JS.index("  function nlBars(sym) {")]
import pickle; F,_,_=pickle.load(open('/home/user/lab/fl.pkl','rb')); random.seed(4); T=[]; want=[]
for _ in range(600):
    f=F[random.choice(list(F))]; n=len(f['c'])
    if n<70: continue
    k0=random.choice([0,random.randint(1,n-60)]); i=random.randint(k0,min(k0+58,n-2)); c=[round(float(x),2) for x in f['c']]; end=min(n,k0+60)
    p=round(c[i]*random.uniform(.97,1.01),2); st=round(p*.95,2); e={m:pp._ema_series(c,m) for m in (10,20,50)}
    st_={}; half=out=None; pos=dict(symbol='X',entryDate=f['d'][i],entryPrice=p,stop=st)
    for j in range(i,end):
        v,st_=pp.position_view(pos,{'priceContext':{'lastClose':c[j]},'plus':{'price':{'last_session':f['d'][j],'ema10':e[10][j],'ema20':e[20][j],'ema50':e[50][j]}}},st_,date(2026,12,26))
        if v['status']=='EXIT': out=f['d'][j]; break
        if v['status']=='SELL_HALF' and not half: half=f['d'][j]
    want.append([half,out,None if out else v['restStop']]); T.append([dict(p=p,st=st,d=f['d'][i]),[[f['d'][j],c[j]] for j in range(k0,end)],[round(e[m][k0-1],3) for m in (10,20,50)] if k0 else None])
src="const num=v=>v===null||v===undefined||isNaN(v)?null:Number(v);\n"+blk+"\nconst T=JSON.parse(require('fs').readFileSync(0));console.log(JSON.stringify(T.map(([t,b,e])=>{const o=nlPead(t,b,e);return [o.half?o.half.d:null,o.out?o.out.d:null,o.out?null:o.rest]})));"
got=json.loads(subprocess.run(['node','-e',src],input=json.dumps(T),capture_output=True,text=True,check=True).stdout)
bad=[(a,b) for a,b in zip(want,got) if a[:2]!=b[:2] or (a[2] is not None and abs(a[2]-b[2])>max(.02,a[2]*2e-5))]
print(len(want),'trades; halves',sum(w[0] is not None for w in want),'exits',sum(w[1] is not None for w in want),'mismatches',len(bad),bad[:4])
# newlist_was / fell on the full history: "was" at t must equal the page's fell test at t-1
n=ok=0
for s,f in list(F.items())[:300]:
    o,h,l,c,v=[list(map(float,f[k])) for k in 'ohlcv']
    for t in range(4,min(len(c),110)):
        d=f['d'][:t+1]; w=pp.newlist_was(d,o[:t+1],h[:t+1],l[:t+1],c[:t+1]); y=pp.newlist_row(s,d[:t],o[:t],h[:t],l[:t],c[:t],v[:t],True); y['liquid']=True; y['chart']={'h':h[:t]}; fell=pp.newlist_fell(y)
        n+=1; ok+= (bool(w)==bool(fell)) or (bool(w) and not fell and y['status']=='waiting' and y['today']['gap'])
print('was = fell the day before:',ok,'of',n)
