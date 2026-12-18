"""Paper-only 20 MA Halt strategy primitives and persistent runner."""
from __future__ import annotations
import asyncio, json, math, sqlite3, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from market_data import get_perpetual_ticker, get_completed_candles, MarketDataError

CANDLE_INTERVAL_MS = 5 * 60 * 1000
WAIT_RECLAIM_TIMEOUT_MS = 12 * CANDLE_INTERVAL_MS
WAIT_HALT_TIMEOUT_MS = 12 * CANDLE_INTERVAL_MS
ARMED_TIMEOUT_MS = 3 * CANDLE_INTERVAL_MS

def indicators(candles: list[dict]) -> list[dict]:
    out=[]
    trs=[]
    for i,c in enumerate(candles):
        prev=candles[i-1]["close"] if i else c["close"]
        tr=max(c["high"]-c["low"],abs(c["high"]-prev),abs(c["low"]-prev))
        trs.append(tr)
        sma20=sum(x["close"] for x in candles[max(0,i-19):i+1])/min(i+1,20)
        sma200=sum(x["close"] for x in candles[max(0,i-199):i+1])/min(i+1,200)
        atr=sum(trs[max(0,i-13):i+1])/min(i+1,14)
        out.append({**c,"sma20":sma20,"sma200":sma200,"atr":atr})
    return out

class StrategyRunner:
    """One-instrument, one-position paper strategy. All decisions use completed 5m bars."""
    def __init__(self, db_path: str|Path, paper_engine, instrument: str,
                 risk_fraction: float=.005, spread_limit: float=.001,
                 max_atr_pct: float=.025, max_notional: float=100.0):
        self.db_path=Path(db_path); self.engine=paper_engine; self.instrument=instrument
        self.risk_fraction=min(max(float(risk_fraction),.001),.0075)
        self.spread_limit=spread_limit; self.max_atr_pct=max_atr_pct; self.max_notional=max_notional
        self.lock=asyncio.Lock()
        # In-memory diagnostics: reset on process restart; trading state remains in SQLite.
        self.poll_health={"last_attempt_at":None,"last_ticker_success_at":None,
            "last_candle_fetch_at":None,"last_successful_poll_at":None,
            "last_candle_timestamp_ms":None,"poll_count":0,"success_count":0,
            "consecutive_failures":0,"last_error":None}
        with sqlite3.connect(self.db_path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS strategy_state
                (id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL, enabled TEXT NOT NULL,
                 last_candle INTEGER, updated_at TEXT NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO strategy_state VALUES(1, ?, 'false', NULL, ?)",
                       (json.dumps({"phase":"SCAN","direction":None}),datetime.now(timezone.utc).isoformat()))
            db.execute("UPDATE strategy_state SET enabled='false' WHERE id=1")
            db.execute("""CREATE TABLE IF NOT EXISTS strategy_signals
                (id INTEGER PRIMARY KEY AUTOINCREMENT, candle_ts INTEGER NOT NULL, direction TEXT NOT NULL,
                 event TEXT NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL,
                 UNIQUE(candle_ts,direction,event))""")
            row=db.execute("SELECT state FROM strategy_state WHERE id=1").fetchone()
            recovered=json.loads(row[0])
            if recovered.get("phase") not in ("IN_POSITION","MANAGE"):
                recovered={"phase":"SCAN","direction":None}
                db.execute("UPDATE strategy_state SET state=? WHERE id=1",(json.dumps(recovered),))
    def _load(self):
        with sqlite3.connect(self.db_path) as db:
            r=db.execute("SELECT state,enabled,last_candle FROM strategy_state WHERE id=1").fetchone()
        return json.loads(r[0]),r[1]=="true",r[2]
    def _save(self,state,enabled=None,last=None):
        with sqlite3.connect(self.db_path) as db:
            old=db.execute("SELECT enabled,last_candle FROM strategy_state WHERE id=1").fetchone()
            db.execute("UPDATE strategy_state SET state=?,enabled=?,last_candle=?,updated_at=? WHERE id=1",
                (json.dumps(state,sort_keys=True),old[0] if enabled is None else ("true" if enabled else "false"),
                 old[1] if last is None else last,datetime.now(timezone.utc).isoformat()))
    def _event(self,ts,direction,event,details):
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT OR IGNORE INTO strategy_signals(candle_ts,direction,event,details,created_at) VALUES(?,?,?,?,?)",
                (int(ts),direction or "NONE",event,json.dumps(details,sort_keys=True),datetime.now(timezone.utc).isoformat()))
    def set_enabled(self,enabled:bool):
        state,_,_=self._load()
        self._save(state,enabled=enabled)
        self._event(int(time.time()*1000),"NONE","AUTOMATION_ENABLED" if enabled else "AUTOMATION_DISABLED",{})
        return self.status()
    def _health_time(self):
        return datetime.now(timezone.utc).isoformat()
    def _record_poll_failure(self,exc):
        self.poll_health["consecutive_failures"]+=1
        self.poll_health["last_error"]={"at":self._health_time(),"type":type(exc).__name__,"message":str(exc)[:500]}
    def status(self):
        state,enabled,last=self._load()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row
            rows=db.execute("SELECT * FROM strategy_signals ORDER BY id DESC LIMIT 30").fetchall()
        return {"enabled":enabled,"state":state,"last_completed_candle_ms":last,
                "recent_signals":[dict(r) for r in rows],"mode":"PAPER",
                "poll_health":dict(self.poll_health)}
    def _reset(self):
        return {"phase":"SCAN","direction":None}
    def process_candle(self,candles:list[dict]):
        if len(candles)<205: return
        data=indicators(candles)
        c=data[-1]; prev=data[-2]
        state,enabled,last=self._load()
        if not enabled or (last is not None and c["ts"]<=last): return
        # Consume each completed candle exactly once, even when no setup exists.
        self._save(state,last=c["ts"])
        if c["atr"]<=0 or c["close"]<=0 or c["atr"]/c["close"]>self.max_atr_pct:
            return
        phase=state.get("phase","SCAN"); direction=state.get("direction")
        if phase=="SCAN":
            look=data[-16:-1]
            if len(look)<15:return
            move=c["close"]-look[0]["close"]
            lower_structure=all(data[j]["high"]<data[j-1]["high"] and data[j]["low"]<data[j-1]["low"] for j in range(len(data)-9,len(data)))
            higher_structure=all(data[j]["high"]>data[j-1]["high"] and data[j]["low"]>data[j-1]["low"] for j in range(len(data)-9,len(data)))
            separated=abs(c["sma20"]-c["sma200"])>=.25*c["atr"]
            if (move<=-1.5*c["atr"] or lower_structure) and separated and c["close"]<c["sma20"] and c["sma20"]-c["close"]>=.75*c["atr"]:
                state={"phase":"WAIT_RECLAIM","direction":"LONG","swing":min(x["low"] for x in data[-16:]),"setup_ts":c["ts"]}
                self._event(c["ts"],"LONG","DECLINE_SETUP",{"atr":c["atr"]})
            elif (move>=1.5*c["atr"] or higher_structure) and separated and c["close"]>c["sma20"] and c["close"]-c["sma20"]>=.75*c["atr"]:
                state={"phase":"WAIT_RECLAIM","direction":"SHORT","swing":max(x["high"] for x in data[-16:]),"setup_ts":c["ts"]}
                self._event(c["ts"],"SHORT","RALLY_SETUP",{"atr":c["atr"]})
        elif phase=="WAIT_RECLAIM":
            if c["ts"] - state.get("setup_ts", c["ts"]) > WAIT_RECLAIM_TIMEOUT_MS:
                self._event(c["ts"],direction,"RECLAIM_SETUP_EXPIRED",{})
                state=self._reset()
            elif direction=="LONG" and c["close"]>=c["sma20"]+.30*c["atr"]:
                state.update(phase="WAIT_HALT",reclaim_ts=c["ts"],reclaim_low=c["low"],halt_low=c["low"],halt_high=c["high"])
                self._event(c["ts"],direction,"SMA20_RECLAIM",{})
            elif direction=="SHORT" and c["close"]<=c["sma20"]-.30*c["atr"]:
                state.update(phase="WAIT_HALT",reclaim_ts=c["ts"],reclaim_high=c["high"],halt_low=c["low"],halt_high=c["high"])
                self._event(c["ts"],direction,"SMA20_BREAKDOWN",{})
            elif (direction=="LONG" and c["close"]>c["sma20"]) or (direction=="SHORT" and c["close"]<c["sma20"]):
                pass
            else: state=self._reset()
        elif phase=="WAIT_HALT" and c["ts"]>state.get("reclaim_ts",0):
            if direction=="LONG":
                state["halt_low"]=min(state.get("halt_low",c["low"]),c["low"])
                near=abs(c["low"]-c["sma20"])<=.15*c["atr"] and c["close"]>=c["sma20"]-.15*c["atr"]
                higher=c["low"]>state.get("reclaim_low",c["low"])*.999
                refs=[x for x in data[-4:-1] if x["close"]<x["open"] and x["open"]-x["close"]>=.5*x["atr"] and x["high"]-x["low"]>=.7*x["atr"]]
                cluster=[x for x in data[-4:-1] if x["close"]<x["open"] and x["open"]-x["close"]<.5*x["atr"] and x["high"]-x["low"]<.7*x["atr"]]
                if near and higher and (refs or len(cluster)>=2):
                    trigger=max(refs[-1]["high"] if refs else x["high"] for x in (refs[-1:] if refs else cluster[-3:]))+.5
                    state.update(phase="ARMED",trigger=trigger,stop=state["halt_low"]-.1*c["atr"],atr=c["atr"],armed_ts=c["ts"])
                    self._event(c["ts"],direction,"ENTRY_ARMED",{"trigger":state["trigger"],"stop":state["stop"]})
            else:
                state["halt_high"]=max(state.get("halt_high",c["high"]),c["high"])
                near=abs(c["high"]-c["sma20"])<=.15*c["atr"] and c["close"]<=c["sma20"]+.15*c["atr"]
                lower=c["high"]<state.get("reclaim_high",c["high"])*1.001
                refs=[x for x in data[-4:-1] if x["close"]>x["open"] and x["close"]-x["open"]>=.5*x["atr"] and x["high"]-x["low"]>=.7*x["atr"]]
                cluster=[x for x in data[-4:-1] if x["close"]>x["open"] and x["close"]-x["open"]<.5*x["atr"] and x["high"]-x["low"]<.7*x["atr"]]
                if near and lower and (refs or len(cluster)>=2):
                    trigger=min(refs[-1]["low"] if refs else x["low"] for x in (refs[-1:] if refs else cluster[-3:]))-.5
                    state.update(phase="ARMED",trigger=trigger,stop=state["halt_high"]+.1*c["atr"],atr=c["atr"],armed_ts=c["ts"])
                    self._event(c["ts"],direction,"ENTRY_ARMED",{"trigger":state["trigger"],"stop":state["stop"]})
            if phase=="WAIT_HALT" and c["ts"]-state.get("reclaim_ts",c["ts"])>WAIT_HALT_TIMEOUT_MS:
                self._event(c["ts"],direction,"HALT_SETUP_EXPIRED",{})
                state=self._reset()
        elif phase=="ARMED":
            if c["ts"] - state.get("armed_ts", c["ts"]) > ARMED_TIMEOUT_MS:
                self._event(c["ts"],direction,"ARMED_SIGNAL_EXPIRED",{})
                state=self._reset()
        elif phase in ("IN_POSITION","MANAGE"):
            pass
        self._save(state)
    def on_quote(self,tick:dict,candles:list[dict]):
        state,enabled,_=self._load()
        if not enabled or not state: return
        quote_ts=tick.get("timestamp_ms")
        if not isinstance(quote_ts,(int,float)) or abs(time.time()*1000-quote_ts)>30_000: return
        bid=tick.get("best_bid"); ask=tick.get("best_ask")
        if not isinstance(bid,(int,float)) or not isinstance(ask,(int,float)) or bid<=0 or ask<bid:return
        mid=(bid+ask)/2
        if (ask-bid)/mid>self.spread_limit:return
        pos=self.engine.status(mid).get("position")
        if pos:
            direction=pos["side"]; mark=bid if direction=="LONG" else ask
            stop=state.get("stop"); target=state.get("target"); partial=state.get("partial",False)
            if stop and ((direction=="LONG" and mark<=stop) or (direction=="SHORT" and mark>=stop)):
                self.engine.submit_paper_order("SELL" if direction=="LONG" else "BUY",1,mark,"20MAHARDSTOP")
                self._event(int(tick.get("timestamp_ms") or time.time()*1000),direction,"STOP_EXIT",{"price":mark})
                self._save(self._reset()); return
            if target and not partial and ((direction=="LONG" and mark>=target) or (direction=="SHORT" and mark<=target)):
                self.engine.close_paper_fraction(.5,mark,"20MA_PARTIAL_2R")
                state["partial"]=True
                self._event(int(tick.get("timestamp_ms") or time.time()*1000),direction,"PARTIAL_TARGET",{"price":mark})
                self._save(state)
            if partial and candles:
                latest=indicators(candles)[-1]
                trail=(min(x["low"] for x in candles[-2:]) if direction=="LONG" else max(x["high"] for x in candles[-2:]))
                state["stop"]=max(state["stop"],trail) if direction=="LONG" else min(state["stop"],trail)
                self._save(state)
            return
        if state.get("phase")!="ARMED": return
        armed_ts=state.get("armed_ts")
        if isinstance(armed_ts,(int,float)) and quote_ts-armed_ts>ARMED_TIMEOUT_MS:
            self._event(int(quote_ts),state.get("direction"),"ARMED_SIGNAL_EXPIRED",{})
            self._save(self._reset())
            return
        direction=state["direction"]; trigger=state["trigger"]
        px=ask if direction=="LONG" else bid
        crossed=(px>=trigger if direction=="LONG" else px<=trigger)
        if not crossed:return
        stop=state["stop"]; distance=abs(px-stop)
        if distance<=0 or distance/px>.03:
            self._event(int(tick.get("timestamp_ms") or time.time()*1000),direction,"ENTRY_BLOCKED_STOP_DISTANCE",{"distance":distance})
            self._save(self._reset());return
        with sqlite3.connect(self.db_path) as db:
            closes=db.execute("SELECT realized_pnl-fee FROM trades WHERE realized_pnl != 0 ORDER BY created_at DESC LIMIT 2").fetchall()
        if len(closes)==2 and all(float(x[0])<0 for x in closes):
            self._event(int(tick.get("timestamp_ms") or time.time()*1000),direction,"ENTRY_BLOCKED_TWO_LOSSES",{})
            self._save(self._reset()); return
        status=self.engine.status(mid); equity=status["equity_usd"]
        risk_usd=max(0,equity*self.risk_fraction)
        notional=min(risk_usd*px/distance,self.max_notional,self.engine.config.max_position_notional_usd)
        if notional<5:
            self._event(int(tick.get("timestamp_ms") or time.time()*1000),direction,"ENTRY_BLOCKED_SIZE",{"notional":notional})
            self._save(self._reset());return
        try:
            self.engine.submit_paper_order("BUY" if direction=="LONG" else "SELL",notional,px,"20MA_HALT_"+direction)
        except (RuntimeError,ValueError) as exc:
            self._event(int(tick.get("timestamp_ms") or time.time()*1000),direction,"ENTRY_REJECTED",{"reason":str(exc)})
            return
        r=abs(px-stop); sma200=indicators(candles)[-1]["sma200"] if candles else None
        two_r=px+2*r if direction=="LONG" else px-2*r
        target=min(two_r,sma200) if direction=="LONG" and sma200 and sma200>px else (max(two_r,sma200) if direction=="SHORT" and sma200 and sma200<px else two_r)
        state.update(phase="IN_POSITION",entry=px,target=target,partial=False,initial_stop=stop)
        self._save(state)
        self._event(int(tick.get("timestamp_ms") or time.time()*1000),direction,"PAPER_ENTRY",{"price":px,"notional":notional,"stop":stop,"target":target})
    async def poll_once(self):
        async with self.lock:
            health=self.poll_health
            health["poll_count"]+=1
            health["last_attempt_at"]=self._health_time()
            try:
                tick=await get_perpetual_ticker(self.instrument)
                health["last_ticker_success_at"]=self._health_time()
                candles=await get_completed_candles(self.instrument)
                health["last_candle_fetch_at"]=self._health_time()
                health["last_candle_timestamp_ms"]=candles[-1]["ts"] if candles else None
                self.process_candle(candles)
                self.on_quote(tick,candles)
            except Exception as exc:
                self._record_poll_failure(exc)
                raise
            health["success_count"]+=1
            health["consecutive_failures"]=0
            health["last_successful_poll_at"]=self._health_time()
            health["last_error"]=None
    async def run(self):
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                # Failure details are exposed through status(). The next poll retries safely.
                pass
            await asyncio.sleep(15)
