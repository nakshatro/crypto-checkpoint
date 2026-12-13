#!/usr/bin/env python3
"""Per-coin, per-horizon forecast evaluation with leakage-safe expanding base-rate baseline."""
import json,bisect
from datetime import datetime,timezone,timedelta
from pathlib import Path
DATA=Path(__file__).resolve().parents[1]/"docs"/"data"
def select_non_overlapping_forecasts(rows,hours):
 """Keep the first eligible forecast, then require a full horizon before the next one."""
 selected=[]; last=None
 for row in sorted(rows,key=lambda x:x["forecast_time_utc"]):
  stamp=datetime.fromisoformat(row["forecast_time_utc"].replace("Z","+00:00"))
  if last is not None and (stamp-last).total_seconds()<hours*3600:continue
  selected.append(row);last=stamp
 return selected


def load_forecast_history(data_dir=DATA):
 """Merge legacy history.json and the longer-lived point-in-time JSONL archive."""
 by_time={}
 legacy_path=Path(data_dir)/"history.json"
 try:
  legacy=json.loads(legacy_path.read_text(encoding="utf-8"))
 except Exception:
  legacy=[]
 for row in legacy:
  if isinstance(row,dict) and row.get("updated_at"):
   by_time[row["updated_at"]]=row
 archive_path=Path(data_dir)/"feature_snapshots.jsonl"
 if archive_path.exists():
  with archive_path.open("r",encoding="utf-8") as stream:
   for line in stream:
    try:
     record=json.loads(line)
     stamp=record.get("captured_at_utc")
     if not stamp: continue
     coins={}
     for coin,value in (record.get("coins") or {}).items():
      model=value.get("model") or {}
      horizons=model.get("horizons") or {}
      price=value.get("price")
      if price is None or not horizons: continue
      coins[coin]={"price":price,"model":{"horizons":horizons}}
     if coins:
      by_time[stamp]={"updated_at":stamp,"coins":coins,"source":"feature_snapshots.jsonl"}
    except (ValueError,TypeError):
     continue
 rows=list(by_time.values())
 rows.sort(key=lambda x:x["updated_at"])
 return rows


def main():
 hist=load_forecast_history(DATA)
 series={}
 for row in hist:
  try:t=datetime.fromisoformat(row["updated_at"].replace("Z","+00:00"))
  except Exception:continue
  for c,v in (row.get("coins") or {}).items():
   if v.get("price") is not None and "error" not in v:series.setdefault(c,[]).append((t,v))
 out={"updated_at":datetime.now(timezone.utc).isoformat(),"method":"Nearest archived snapshot within 90m of target; combines legacy history.json with the longer-lived feature_snapshots.jsonl archive. At most one forecast origin per coin per horizon interval is scored to reduce overlapping outcomes. Historical base-rate baseline is expanding and uses only earlier matured outcomes for that coin/horizon (starts at 50% until prior outcomes exist), avoiding look-ahead.","horizons":{}}
 for hz,hours in (("4h",4),("24h",24),("72h",72)):
  result={}; pooled=[]
  for coin,ss in sorted(series.items()):
   ss.sort(key=lambda z:z[0]); ts=[z[0] for z in ss]; raw=[]
   for t,v in ss:
    p=((v.get("model",{}).get("horizons") or {}).get(hz) or {}).get("p_up"); price=v.get("price")
    if not isinstance(p,(int,float)) or not isinstance(price,(int,float)):continue
    target=t+timedelta(hours=hours); pos=bisect.bisect_left(ts,target); cand=[k for k in (pos-1,pos) if 0<=k<len(ss) and abs((ts[k]-target).total_seconds())<=5400]
    if not cand:continue
    k=min(cand,key=lambda z:abs((ts[z]-target).total_seconds())); fp=ss[k][1].get("price")
    if isinstance(fp,(int,float)):raw.append({"forecast_time_utc":t.isoformat(),"outcome_time_utc":ts[k].isoformat(),"price_at_forecast":price,"price_at_outcome":fp,"p_up":round(float(p),4),"actual_up":bool(fp>price),"return_pct":round((fp/price-1)*100,4)})
   raw=select_non_overlapping_forecasts(raw,hours)
   # Calculate baseline probability using only outcomes that matured before this forecast was made.
   matured=[]
   for r in raw:
    ft=datetime.fromisoformat(r["forecast_time_utc"]); prior=[x for x in matured if x["outcome_dt"]<=ft]
    r["base_rate_p_up"]=round((sum(x["outcome"] for x in prior)+0.5)/(len(prior)+1),4)
    matured.append({"outcome_dt":datetime.fromisoformat(r["outcome_time_utc"]),"outcome":int(r["actual_up"])})
   result[coin]=score(raw);pooled.extend(raw)
  result["ALL_COINS_POOLED"]=score(pooled);out["horizons"][hz]=result
 (DATA/"calibration_detailed.json").write_text(json.dumps(out,indent=2,allow_nan=False),encoding="utf-8")
 print(json.dumps({h:{c:{k:v for k,v in s.items() if k!="rows"} for c,s in r.items()} for h,r in out["horizons"].items()},indent=2))
def score(rows):
 n=len(rows)
 if not n:return {"n":0,"rows":[]}
 y=[int(r["actual_up"]) for r in rows];p=[r["p_up"] for r in rows];basep=[r["base_rate_p_up"] for r in rows]
 b=sum((a-b)**2 for a,b in zip(p,y))/n;cb=sum((a-b)**2 for a,b in zip(basep,y))/n
 return {"n":n,"brier":round(b,5),"coinflip_brier":.25,"skill_vs_coinflip":round(1-b/.25,5),"expanding_historical_base_rate_brier":round(cb,5),"skill_vs_expanding_historical_rate":round(1-b/cb,5) if cb else None,"directional_hit_rate":round(sum((a>=.5)==bool(yv) for a,yv in zip(p,y))/n,4),"rows":rows}
if __name__=="__main__":main()
