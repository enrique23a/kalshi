"""Resolve pending alerts. This script never places orders."""
import asyncio,csv
from datetime import datetime,timezone
from pathlib import Path
import httpx
BASE='https://external-api.kalshi.com/trade-api/v2'; FILE=Path('signals_history.csv')
async def main():
 if not FILE.exists(): print('No existe historial'); return
 with FILE.open(newline='',encoding='utf-8') as f:
  reader=csv.DictReader(f,restkey='_extra'); fields=list(reader.fieldnames or []); rows=[{k:v for k,v in r.items() if k in fields} for r in reader]
 if not rows: print('Historial vacío'); return
 for c in ('result','evaluated_at'):
  if c not in fields: fields.append(c)
 pending=[r for r in rows if r.get('result','').upper()=='PENDING']; updated=errors=0
 async with httpx.AsyncClient(timeout=20) as client:
  for row in pending:
   ticker=row.get('ticker','').strip(); direction=row.get('direction','').lower()
   if not ticker or direction not in ('yes','no'): errors+=1; continue
   try:
    res=await client.get(f'{BASE}/markets/{ticker}'); res.raise_for_status(); payload=res.json(); market=payload.get('market',payload); outcome=str(market.get('result','')).lower()
    if outcome in ('yes','no'):
     row['result']='WIN' if direction==outcome else 'LOSS'; row['evaluated_at']=datetime.now(timezone.utc).isoformat(); updated+=1
   except Exception as e: errors+=1; print(f'{ticker}: {e}')
   await asyncio.sleep(.2)
 with FILE.open('w',newline='',encoding='utf-8') as f:
  w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore'); w.writeheader(); w.writerows(rows)
 wins=sum(r.get('result')=='WIN' for r in rows); losses=sum(r.get('result')=='LOSS' for r in rows); pending_n=sum(r.get('result')=='PENDING' for r in rows); settled=wins+losses
 print(f'WIN={wins} LOSS={losses} PENDING={pending_n}'); print(f'Hit rate={wins/settled*100:.1f}%' if settled else 'Sin resultados resueltos'); print(f'Actualizadas={updated} Errores={errors}'); print('El hit rate no equivale a rentabilidad: no incluye precio de entrada, comisiones ni slippage.')
if __name__=='__main__': asyncio.run(main())
