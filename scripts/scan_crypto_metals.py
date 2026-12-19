
"""Kalshi V2 alerts-only scanner. Never places orders."""
import asyncio, csv, json, os
from datetime import datetime, timezone
from pathlib import Path
import httpx

KALSHI='https://external-api.kalshi.com/trade-api/v2'
BINANCE='https://data-api.binance.vision/api/v3'
STATE=Path('alerts_state.json'); HISTORY=Path('signals_history.csv')
TOKEN=os.getenv('TELEGRAM_BOT_TOKEN'); CHAT_ID=os.getenv('TELEGRAM_CHAT_ID')
ASSETS={
 'BTC':(('bitcoin','btc'),'BTCUSDT'),'ETH':(('ethereum','ether','eth'),'ETHUSDT'),
 'SOL':(('solana','sol'),'SOLUSDT'),'XRP':(('xrp','ripple'),'XRPUSDT'),
 'DOGE':(('dogecoin','doge'),'DOGEUSDT'),'BNB':(('bnb','binance coin'),'BNBUSDT'),
 'HYPE':(('hyperliquid','hype'),None),'NEAR':(('near protocol','near'),None),
 'ZEC':(('zcash','zec'),None),'GOLD':(('gold','oro'),None),'SILVER':(('silver','plata'),None)}

FIELDS=['timestamp','asset','ticker','market','direction','yes_pressure','no_pressure','yes_bid','no_bid','yes_ask_est','no_ask_est','spread_yes_est','depth','price','change_1m','change_5m','change_15m','trend','alignment','score','confidence','decision','result','evaluated_at','version']

def now(): return datetime.now(timezone.utc).isoformat()

def identify_asset(text):
 text=text.lower()
 for asset,(words,_) in ASSETS.items():
  if any(w in text for w in words): return asset
 return None

def is_15m(s):
 t=' '.join(str(s.get(k,'')) for k in ('ticker','title','frequency')).lower()
 return any(x in t for x in ('15m','15-min','15 min','15 minute'))

def depth(levels): return sum(float(x[1]) for x in levels[-5:])

async def get_json(client,url,params=None):
 for attempt in range(5):
  try:
   r=await client.get(url,params=params)
   if r.status_code==429 or r.status_code>=500:
    await asyncio.sleep(min(2**attempt*2,30)); continue
   r.raise_for_status()
   return r.json()
  except (httpx.TimeoutException,httpx.TransportError):
   if attempt==4: raise
   await asyncio.sleep(min(2**attempt*2,30))
 raise RuntimeError('API sin respuesta')

async def price_snapshot(client,asset):
 symbol=ASSETS[asset][1]
 if not symbol: return None
 data=await get_json(client,f'{BINANCE}/klines',{'symbol':symbol,'interval':'1m','limit':16})
 if len(data)<16: return None
 c=[float(x[4]) for x in data]; p=c[-1]
 a=(p/c[-2]-1)*100; b=(p/c[-6]-1)*100; d=(p/c[0]-1)*100
 trend='ALCISTA' if a>0 and b>0 else 'BAJISTA' if a<0 and b<0 else 'MIXTA'
 return {'price':p,'change_1m':a,'change_5m':b,'change_15m':d,'trend':trend}

def score_signal(direction,ratio,price):
 trend=price['trend']
 aligned=(direction=='YES' and trend=='ALCISTA') or (direction=='NO' and trend=='BAJISTA')
 mixed=trend=='MIXTA'
 pressure=min(1,abs(ratio-.5)/.30)
 momentum=min(1,(abs(price['change_1m'])+abs(price['change_5m']))/.40)
 score=max(0,min(100,round(35+35*pressure+20*momentum+(10 if aligned else -20 if not mixed else 0))))
 confidence='BAJA' if score<60 else 'MEDIA' if score<78 else 'ALTA'
 decision='SEÑAL FUERTE (PAPER)' if aligned and score>=78 else 'SEÑAL MODERADA (PAPER)' if aligned and score>=60 else 'OBSERVAR' if mixed else 'NO JUGAR'
 return score,confidence,decision,'ALINEADA' if aligned else 'MIXTA' if mixed else 'CONTRARIA'

async def telegram(client,message):
 if not TOKEN or not CHAT_ID: raise RuntimeError('Faltan los GitHub Secrets de Telegram')
 r=await client.post(f'https://api.telegram.org/bot{TOKEN}/sendMessage',json={'chat_id':CHAT_ID,'text':message},timeout=20)
 r.raise_for_status()

def load_state():
 try: return json.loads(STATE.read_text())
 except (FileNotFoundError,json.JSONDecodeError): return {}

def ensure_history_schema():
 if not HISTORY.exists() or HISTORY.stat().st_size == 0:
  return
 with HISTORY.open(newline='', encoding='utf-8') as f:
  reader=csv.DictReader(f)
  old_fields=list(reader.fieldnames or [])
  rows=list(reader)
 if 'version' in old_fields:
  return
 fields=old_fields+['version']
 temp=HISTORY.with_suffix('.csv.tmp')
 with temp.open('w',newline='',encoding='utf-8') as f:
  writer=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore')
  writer.writeheader()
  for row in rows:
   row['version']=''
   writer.writerow(row)
 temp.replace(HISTORY)

def save_row(row):
 ensure_history_schema()
 new=not HISTORY.exists() or HISTORY.stat().st_size==0
 row['version']='V2'
 with HISTORY.open('a',newline='',encoding='utf-8') as f:
  w=csv.DictWriter(f,fieldnames=FIELDS,extrasaction='ignore')
  if new: w.writeheader()
  w.writerow(row)

async def scan():
 ensure_history_schema()
 old=load_state(); new={}; alerts=errors=0
 async with httpx.AsyncClient(timeout=25) as client:
  series=(await get_json(client,f'{KALSHI}/series')).get('series',[])
  targets=[]
  for s in series:
   if is_15m(s):
    asset=identify_asset(f"{s.get('ticker','')} {s.get('title','')}")
    if asset: targets.append((s['ticker'],asset))
  print(f'Series 15m: {len(targets)}')
  for st,asset in targets:
   try:
    markets=(await get_json(client,f'{KALSHI}/markets',{'series_ticker':st,'status':'open','limit':100})).get('markets',[])
    price=await price_snapshot(client,asset)
    if price is None:
     print(f'{asset}: sin feed externo validado, omitido')
     continue
    for m in markets:
     ticker=m.get('ticker')
     if not ticker: continue
     try:
      book=(await get_json(client,f'{KALSHI}/markets/{ticker}/orderbook',{'depth':10})).get('orderbook_fp',{})
      yes,no=book.get('yes_dollars',[]),book.get('no_dollars',[])
      if not yes or not no: continue
      yd,nd=depth(yes),depth(no); total=yd+nd
      if total<25: continue
      ratio=yd/total
      direction='YES' if ratio>=.68 else 'NO' if ratio<=.32 else None
      if not direction: continue
      key=f'{ticker}:{direction}'; new[key]=True
      if old.get(key): continue
      yb,nb=float(yes[-1][0]),float(no[-1][0])
      ya,na=1-nb,1-yb
      score,conf,decision,alignment=score_signal(direction,ratio,price)
      row={'timestamp':now(),'asset':asset,'ticker':ticker,'market':m.get('title',ticker),'direction':direction,'yes_pressure':round(ratio*100,2),'no_pressure':round((1-ratio)*100,2),'yes_bid':yb,'no_bid':nb,'yes_ask_est':ya,'no_ask_est':na,'spread_yes_est':ya-yb,'depth':round(total,2),**price,'alignment':alignment,'score':score,'confidence':conf,'decision':decision,'result':'PENDING','evaluated_at':''}
      msg=(f"📊 KALSHI V2 | {decision}\n\nActivo: {asset}\nMercado: {row['market']}\nDirección libro: {direction}\nPrecio externo: {price['price']:,.6f}\n1m: {price['change_1m']:+.3f}% | 5m: {price['change_5m']:+.3f}% | 15m: {price['change_15m']:+.3f}%\nTendencia: {price['trend']} ({alignment})\nPresión YES/NO: {ratio*100:.1f}% / {(1-ratio)*100:.1f}%\nYES bid: {yb:.3f} | YES ask estimado: {ya:.3f}\nSpread YES estimado: {(ya-yb)*100:.1f}¢ | Profundidad: {total:.0f}\nScore técnico: {score}/100 | Confianza heurística: {conf}\nTicker: {ticker}\n\nEl score NO es probabilidad. No hay objetivo ni entrada automática. Solo alertas/paper; no se envían órdenes.")
      await telegram(client,msg)
      save_row(row)
      alerts+=1
     except Exception as e:
      errors+=1
      print(f'Mercado {ticker}: {e}')
   except Exception as e:
    errors+=1
    print(f'Serie {st}: {e}')
 STATE.write_text(json.dumps(new,indent=2))
 print(f'Alertas={alerts}; errores={errors}')
 if errors and not alerts:
  raise RuntimeError('Escaneo con errores y sin alertas')

if __name__=='__main__':
 asyncio.run(scan())
