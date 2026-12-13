#!/usr/bin/env python3
"""Paper-trade model setups against completed OKX hourly candles. No real orders."""
import json, math
from datetime import datetime, timezone
from pathlib import Path
import requests
ROOT=Path(__file__).resolve().parents[1]; DATA=ROOT/"docs"/"data"; DATA.mkdir(parents=True,exist_ok=True)
S=requests.Session(); S.headers.update({"User-Agent":"CryptoCheckpointPaperTrader/1.0"})
SYMS={"BTC":"BTC-USDT-SWAP","ETH":"ETH-USDT-SWAP","XRP":"XRP-USDT-SWAP","SOL":"SOL-USDT-SWAP"}
FEE_SIDE=.0005; SLIP_SIDE=.0002; MAX_HOURS=72; REENTRY_COOLDOWN_HOURS=72; MAX_OPEN_TRADES=1; MIN_P_UP_LONG=.60; MAX_P_UP_SHORT=.40; MIN_CONFIDENCE=.50; MIN_COVERAGE=.65; MAX_SNAPSHOT_AGE_MINUTES=90
def read(p,d):
 try:return json.loads(p.read_text(encoding="utf-8"))
 except Exception:return d

def is_fresh_timestamp(value, now, max_age_minutes=MAX_SNAPSHOT_AGE_MINUTES):
 try:
  stamp=datetime.fromisoformat(str(value).replace("Z","+00:00"))
  age=(now-stamp).total_seconds()
  return -300<=age<=max_age_minutes*60
 except Exception:
  return False


def directional_return_pct(side, entry, exit_price):
 if entry<=0:return 0.0
 return ((exit_price/entry-1) if side=="long" else ((entry-exit_price)/entry))*100


def stop_or_target_exit(side, stop, target, candle):
 """Return conservative intrabar exit; stop is checked first and gaps fill at open."""
 if side=="long":
  if candle["o"]<=stop:return candle["o"],"stop_gap"
  if candle["l"]<=stop:return stop,"stop_loss"
  if candle["h"]>=target:return target,"take_profit_1"
 else:
  if candle["o"]>=stop:return candle["o"],"stop_gap"
  if candle["h"]>=stop:return stop,"stop_loss"
  if candle["l"]<=target:return target,"take_profit_1"
 return None,None


def realized_funding_cost_pct(events, side):
 """Return signed funding cost in percent; positive means paid, negative means received."""
 if not events:return 0.0,0,True
 rates=[]
 for event in events:
  value=event.get("realizedRate")
  if value in (None,""):return None,len(events),False
  try:rates.append(float(value))
  except (TypeError,ValueError):return None,len(events),False
 sign=1 if side=="long" else -1
 return round(sum(rate*100*sign for rate in rates),8),len(rates),True


def fetch_realized_funding_events(inst, start_ms, end_ms):
 """Fetch actual OKX settlement rates for the position holding interval (max 72h)."""
 response=S.get(
  "https://www.okx.com/api/v5/public/funding-rate-history",
  params={"instId":inst,"limit":"100"},
  timeout=(5,12),
 )
 response.raise_for_status()
 payload=response.json()
 if str(payload.get("code"))!="0":
  raise RuntimeError("OKX funding history error: "+str(payload.get("msg","unknown")))
 raw_rows=payload.get("data",[])
 if not raw_rows:
  raise RuntimeError("OKX returned no funding history; settlement coverage cannot be verified")
 try:
  oldest=min(int(row["fundingTime"]) for row in raw_rows)
 except (KeyError,TypeError,ValueError) as exc:
  raise RuntimeError("Malformed OKX funding history timestamps") from exc
 if start_ms<oldest:
  raise RuntimeError("OKX funding history page does not reach this trade's entry time; funding coverage is incomplete")
 events=[]
 for row in raw_rows:
  try:
   stamp=int(row["fundingTime"])
   if start_ms<stamp<=end_ms:events.append(row)
  except (KeyError,TypeError,ValueError):
   continue
 return sorted(events,key=lambda x:int(x["fundingTime"]))


def candles(inst,after):
 r=S.get("https://www.okx.com/api/v5/market/candles",params={"instId":inst,"bar":"1H","limit":"100"},timeout=(5,12)); r.raise_for_status(); j=r.json()
 if str(j.get("code"))!="0": raise RuntimeError(j.get("msg","OKX candle error"))
 return sorted([{"t":int(x[0]),"o":float(x[1]),"h":float(x[2]),"l":float(x[3]),"c":float(x[4])} for x in j.get("data",[]) if len(x)>=9 and str(x[8])=="1" and int(x[0])>=after],key=lambda x:x["t"])
def candidate(coin,v,now,forecast_time=None):
 h=((v.get("model") or {}).get("horizons") or {}).get("24h") or {}; p=h.get("p_up"); conf=((v.get("model") or {}).get("confidence") or {}).get("value",0); cov=h.get("coverage",0); price=v.get("price"); band=h.get("range")
 if not isinstance(p,(int,float)) or not isinstance(price,(int,float)) or not isinstance(band,list) or len(band)<2:return None
 side="long" if p>=MIN_P_UP_LONG else "short" if p<=MAX_P_UP_SHORT else None
 if not side or conf<MIN_CONFIDENCE or cov<MIN_COVERAGE:return None
 edge=float(band[0] if side=="long" else band[1]); risk=price-edge if side=="long" else edge-price
 if risk<=0:return None
 risk=max(risk,price*.005); stop=price-risk if side=="long" else price+risk; tp=price+1.5*risk if side=="long" else price-1.5*risk
 stamp=forecast_time or now
 entry_stamp=v.get("price_time") or forecast_time or now
 try: dt=datetime.fromisoformat(stamp.replace("Z","+00:00"))
 except Exception: dt=datetime.fromisoformat(now.replace("Z","+00:00"))
 try: entry_dt=datetime.fromisoformat(entry_stamp.replace("Z","+00:00"))
 except Exception: entry_dt=dt
 key=coin+"|"+side+"|"+dt.strftime("%Y-%m-%dT%H")
 fr=((v.get("derivatives") or {}).get("funding_rate") or {})
 if isinstance(fr,list): fr=fr[-1] if fr else {}
 try: funding_rate=float(fr.get("fundingRate")) if isinstance(fr,dict) and fr.get("fundingRate") is not None else None
 except Exception: funding_rate=None
 return {"trade_id":key,"coin":coin,"side":side,"funding_rate_at_entry":funding_rate,"funding_source_at_entry":fr.get("source") if isinstance(fr,dict) else None,"signal_time_utc":dt.isoformat(),"entry_time_utc":entry_dt.isoformat(),"entry_price":float(price),"stop_loss":round(stop,10),"take_profit_1":round(tp,10),"p_up":float(p),"confidence":float(conf),"coverage":float(cov),"risk_pct":round(risk/price*100,4),"reward_risk":1.5,"status":"open","exit_price":None,"exit_time_utc":None,"exit_reason":None,"gross_return_pct":None,"net_return_pct":None,"round_trip_cost_pct":round(2*(FEE_SIDE+SLIP_SIDE)*100,4),"evaluation":"Completed 1h candles; if stop and target both hit in one candle, stop is assumed first."}
def reprice_legacy_closed_trade(trade):
 """Correct legacy short PnL math while clearly retaining estimated funding status."""
 if trade.get("status")!="closed" or "funding_complete" in trade:return False
 entry=trade.get("entry_price"); exit_price=trade.get("exit_price")
 if not isinstance(entry,(int,float)) or not isinstance(exit_price,(int,float)) or entry<=0:return False
 gross=directional_return_pct(trade.get("side"),float(entry),float(exit_price))
 cost=trade.get("fees_slippage_cost_pct",trade.get("round_trip_cost_pct",0))
 try:cost=float(cost or 0)
 except (TypeError,ValueError):cost=0.0
 legacy_funding=trade.get("funding_cost_pct_estimate")
 try:funding=float(legacy_funding) if legacy_funding is not None else 0.0
 except (TypeError,ValueError):funding=0.0
 trade.update(
  gross_return_pct=round(gross,4),
  net_return_pct=round(gross-cost-funding,4),
  funding_complete=False,
  funding_source="legacy entry-rate estimate" if legacy_funding is not None else None,
  funding_note="Legacy trade repriced with linear-contract PnL; funding remains an entry-rate estimate or unavailable, not verified realized settlements.",
  return_calculation="linear USDT-perpetual PnL",
 )
 return True


def close(t,price,ts,reason):
 e=t["entry_price"]; gross=directional_return_pct(t["side"],e,price); cost=2*(FEE_SIDE+SLIP_SIDE)*100
 start=datetime.fromisoformat((t.get("entry_time_utc") or t["signal_time_utc"]).replace("Z","+00:00")); end=datetime.fromtimestamp(ts/1000,timezone.utc)
 start_ms=int(start.timestamp()*1000)
 try:
  events=fetch_realized_funding_events(SYMS[t["coin"]],start_ms,ts)
  funding_cost,funding_count,funding_complete=realized_funding_cost_pct(events,t["side"])
  funding_times=[datetime.fromtimestamp(int(x["fundingTime"])/1000,timezone.utc).isoformat() for x in events]
  funding_rates=[float(x["realizedRate"]) for x in events if x.get("realizedRate") not in (None,"")]
  funding_note=("Actual realized OKX funding cashflows." if funding_complete and events else "No OKX funding settlement occurred while position was open." if funding_complete else "At least one realized funding rate was missing; net return excludes funding.")
  funding_source="OKX public funding-rate-history"
 except Exception as exc:
  funding_cost=None; funding_count=0; funding_complete=False; funding_times=[]; funding_rates=[]
  funding_note="OKX realized funding unavailable; net return excludes funding: "+str(exc)[:140]
  funding_source=None
 net=gross-cost-(funding_cost or 0)
 deadline_ms=start_ms+MAX_HOURS*3600000
 exit_delay_hours=max(0,(ts-deadline_ms)/3600000)
 t.update(status="closed",exit_price=round(price,10),exit_time_utc=end.isoformat(),exit_reason=reason,gross_return_pct=round(gross,4),fees_slippage_cost_pct=round(cost,4),funding_events_count=funding_count,funding_cost_pct=round(funding_cost,6) if funding_cost is not None else None,funding_complete=funding_complete,funding_source=funding_source,funding_event_times_utc=funding_times,funding_realized_rates=funding_rates,funding_note=funding_note,exit_delay_after_72h_hours=round(exit_delay_hours,2),data_gap_exit=exit_delay_hours>1,net_return_pct=round(net,4))
def main():
 now=datetime.now(timezone.utc).isoformat(); snap=read(DATA/"latest.json",{}); path=DATA/"paper_trades.json"
 store=read(path,{"created_at":now,"method":"Paper simulation only. No real orders. One open position per coin; 72h re-entry cooldown; top-ranked candidates only; max two simultaneous trades.","assumptions":{"fee_per_side_pct":FEE_SIDE*100,"slippage_per_side_pct":SLIP_SIDE*100,"max_hold_hours":MAX_HOURS,"reentry_cooldown_hours":REENTRY_COOLDOWN_HOURS,"max_simultaneous_open_trades":MAX_OPEN_TRADES,"signal_gate":{"long_p_up_min":0.65,"short_p_up_max":0.35,"confidence_min":0.65,"coverage_min":0.80},"same_candle_stop_target":"stop first","funding":"estimated from entry funding rate and 8h intervals; not realized historical funding"},"trades":[]})
 trades=store.get("trades",[]); errors=[]
 store["method"]="Paper simulation only; no real orders. One portfolio position total; 72h re-entry cooldown after exit; 72h maximum hold; highest-ranked eligible signal only. All gate values are recorded below."
 store["assumptions"]={"fee_per_side_pct":FEE_SIDE*100,"slippage_per_side_pct":SLIP_SIDE*100,"max_hold_hours":MAX_HOURS,"reentry_cooldown_hours":REENTRY_COOLDOWN_HOURS,"max_simultaneous_open_trades":MAX_OPEN_TRADES,"signal_gate":{"long_p_up_min":MIN_P_UP_LONG,"short_p_up_max":MAX_P_UP_SHORT,"confidence_min":MIN_CONFIDENCE,"coverage_min":MIN_COVERAGE},"same_candle_stop_target":"stop first; gaps through stop fill at candle open","stale_snapshot_gate_minutes":MAX_SNAPSHOT_AGE_MINUTES,"funding":"actual realized OKX funding-rate-history settlements during each holding interval; if unavailable, net excludes funding and is flagged"}
 for t in trades:
  if t.get("status")!="open":continue
  try:
   start=int(datetime.fromisoformat((t.get("entry_time_utc") or t["signal_time_utc"]).replace("Z","+00:00")).timestamp()*1000)
   for c in candles(SYMS[t["coin"]],start+1):
    deadline=start+MAX_HOURS*3600000
    if c["t"]>=deadline:
     close(t,c["o"],c["t"],"time_exit_72h_late_data");break
    exit_price,exit_reason=stop_or_target_exit(t["side"],t["stop_loss"],t["take_profit_1"],c)
    if exit_reason:
     close(t,exit_price,c["t"]+3600000,exit_reason);break
    if c["t"]+3600000>=deadline:
     close(t,c["c"],c["t"]+3600000,"time_exit_72h");break
  except Exception as e:errors.append(t["coin"]+": "+str(e)[:150])
 # Enforce one open position per coin, a 72h cooldown after the latest entry,
 # and a portfolio cap. Rank all qualifying candidates, then take only the strongest.
 now_dt=datetime.now(timezone.utc)
 active={t["coin"] for t in trades if t.get("status")=="open"}
 last_entry={}
 for old in trades:
  try:
   dt=datetime.fromisoformat((old.get("exit_time_utc") or old.get("entry_time_utc") or old["signal_time_utc"]).replace("Z","+00:00"))
   if old["coin"] not in last_entry or dt>last_entry[old["coin"]]:last_entry[old["coin"]]=dt
  except Exception:pass
 open_count=sum(t.get("status")=="open" for t in trades)
 candidates=[]
 forecast_time=snap.get("updated_at")
 snapshot_fresh=is_fresh_timestamp(forecast_time,now_dt)
 if not snapshot_fresh:
  errors.append("Latest forecast snapshot is stale or has no timestamp; new paper entries blocked.")
 for coin,v in (snap.get("coins") or {}).items():
  if coin not in SYMS or "error" in v or coin in active or not snapshot_fresh:continue
  price_stamp=v.get("price_time") or v.get("candle_time")
  if not is_fresh_timestamp(price_stamp,now_dt):
   errors.append(coin+": stale price/candle timestamp; new paper entry blocked.")
   continue
  last=last_entry.get(coin)
  if last and (now_dt-last).total_seconds()<REENTRY_COOLDOWN_HOURS*3600:continue
  t=candidate(coin,v,now,forecast_time=forecast_time)
  if not t or any(x.get("trade_id")==t["trade_id"] for x in trades):continue
  # Rank signal strength using probability distance from 50%, confidence, coverage,
  # with a mild penalty for larger stop distance. Ranking selects, it does not promise edge.
  t["selection_score"]=round(abs(t["p_up"]-.5)*2*0.50+t["confidence"]*0.30+t["coverage"]*0.20-min(t["risk_pct"]/100,0.10)*0.10,6)
  candidates.append(t)
 candidates.sort(key=lambda t:(t["selection_score"],t["confidence"],t["coverage"]),reverse=True)
 slots=max(0,MAX_OPEN_TRADES-open_count)
 for t in candidates[:slots]:
  t["selection_rule"]="Top-ranked eligible signal; one open portfolio trade total; 72h re-entry cooldown; 72h maximum hold."
  trades.append(t);active.add(t["coin"])
 for trade in trades:
  if trade.get("status")=="closed":reprice_legacy_closed_trade(trade)
 closed=[t for t in trades if t.get("status")=="closed"]; wins=sum((t.get("net_return_pct") or 0)>0 for t in closed)
 verified_funding=sum(t.get("funding_complete") is True for t in closed)
 summary={"closed_trades":len(closed),"open_trades":sum(t.get("status")=="open" for t in trades),"wins_net":wins,"losses_or_flat_net":len(closed)-wins,"win_rate_net_pct":round(100*wins/len(closed),2) if closed else None,"mean_net_return_pct":round(sum(t.get("net_return_pct",0) or 0 for t in closed)/len(closed),4) if closed else None,"compounded_net_return_pct":round((math.prod(1+(t.get("net_return_pct",0) or 0)/100 for t in closed)-1)*100,4) if closed else None,"trades_with_verified_realized_funding":verified_funding,"trades_without_verified_realized_funding":len(closed)-verified_funding,"data_gap_exits":sum(t.get("data_gap_exit") is True for t in closed)}
 store.update(updated_at=now,trades=trades[-2000:],summary=summary,errors=errors[-20:]);path.write_text(json.dumps(store,indent=2,allow_nan=False),encoding="utf-8")
 print(json.dumps({"updated_at":now,"summary":summary,"errors":errors},indent=2))
if __name__=="__main__":main()
