"""Persistent, paper-only execution engine. No exchange order methods exist here."""
from __future__ import annotations
import json, sqlite3, threading, uuid
from dataclasses import dataclass
from datetime import datetime, timezone, date
from pathlib import Path
from typing import Any

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()

@dataclass(frozen=True)
class PaperConfig:
    starting_equity_usd: float = 1000.0
    max_position_notional_usd: float = 100.0
    max_daily_loss_usd: float = 25.0
    max_leverage: float = 1.0
    taker_fee_rate: float = 0.0005
    slippage_bps: float = 2.0

class PaperEngine:
    """Single-instrument isolated paper simulator with durable audit trail."""
    def __init__(self, db_path: str | Path, config: PaperConfig | None = None):
        self.db_path=Path(db_path); self.db_path.parent.mkdir(parents=True,exist_ok=True)
        self.config=config or PaperConfig(); self._lock=threading.RLock(); self._init_db()

    def _connect(self):
        conn=sqlite3.connect(self.db_path,timeout=10); conn.row_factory=sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL"); conn.execute("PRAGMA foreign_keys=ON"); return conn

    def _init_db(self):
        with self._connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS trades(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,side TEXT NOT NULL,
              qty REAL NOT NULL,price REAL NOT NULL,fee REAL NOT NULL,realized_pnl REAL NOT NULL,reason TEXT NOT NULL,mode TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS position(id INTEGER PRIMARY KEY CHECK(id=1),side TEXT NOT NULL,qty REAL NOT NULL,
              entry_price REAL NOT NULL,opened_at TEXT NOT NULL,entry_fee REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT NOT NULL,event TEXT NOT NULL,details TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            """)
            db.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('paused','true')")
            db.execute("UPDATE settings SET value='true' WHERE key='paused'")
            self._audit(db,"ENGINE_INITIALIZED",{"paper_mode":True,"live_trading_enabled":False})

    def _audit(self,db,event,details):
        db.execute("INSERT INTO audit(created_at,event,details) VALUES(?,?,?)",(utc_now(),event,json.dumps(details,sort_keys=True)))
    def _position(self,db):
        row=db.execute("SELECT * FROM position WHERE id=1").fetchone()
        return dict(row) if row else None

    def status(self,mark_price:float|None=None):
        with self._connect() as db:
            pos=self._position(db); trades=db.execute("SELECT * FROM trades ORDER BY created_at DESC LIMIT 100").fetchall()
            today=date.today().isoformat()
            today_pnl=db.execute("SELECT COALESCE(SUM(realized_pnl-fee),0) pnl FROM trades WHERE substr(created_at,1,10)=?",(today,)).fetchone()["pnl"]
            total=db.execute("SELECT COALESCE(SUM(realized_pnl-fee),0) pnl FROM trades").fetchone()["pnl"]
            unrealized=0.0
            if pos and mark_price and mark_price>0:
                unrealized=(1 if pos["side"]=="LONG" else -1)*(mark_price-pos["entry_price"])*pos["qty"]
            paused=db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()["value"]=="true"
            return {"mode":"PAPER","paper_mode":True,"live_trading_enabled":False,"paused":paused,
              "equity_usd":round(self.config.starting_equity_usd+total+unrealized,4),
              "realized_pnl_today_usd":round(today_pnl,4),"realized_pnl_total_usd":round(total,4),
              "unrealized_pnl_usd":round(unrealized,4),"position":pos,"recent_trades":[dict(t) for t in trades],
              "risk":{"max_position_notional_usd":self.config.max_position_notional_usd,
                      "max_daily_loss_usd":self.config.max_daily_loss_usd,"max_leverage":self.config.max_leverage}}

    def set_paused(self,paused:bool):
        with self._connect() as db:
            db.execute("INSERT INTO settings(key,value) VALUES('paused',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",("true" if paused else "false",))
            self._audit(db,"ENGINE_PAUSED" if paused else "ENGINE_RESUMED",{})
        return self.status()

    def _assert_active(self,db):
        if db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()["value"]=="true":
            raise RuntimeError("paper engine is paused")

    def submit_paper_order(self,side:str,notional_usd:float,price:float,reason:str="manual paper order"):
        side=side.upper()
        if side not in {"BUY","SELL"}: raise ValueError("side must be BUY or SELL")
        if price<=0 or notional_usd<=0: raise ValueError("price and notional_usd must be positive")
        with self._lock,self._connect() as db:
            self._assert_active(db); pos=self._position(db)
            fill=price*(1+self.config.slippage_bps/10000 if side=="BUY" else 1-self.config.slippage_bps/10000)
            if pos:
                expected="LONG" if side=="BUY" else "SHORT"
                if pos["side"]==expected: raise RuntimeError("position already exists in this direction; duplicate add blocked")
                return self._close_qty(db,pos,pos["qty"],fill,side,reason)
            if notional_usd>self.config.max_position_notional_usd: raise ValueError("order exceeds paper max position notional")
            today=db.execute("SELECT COALESCE(SUM(realized_pnl-fee),0) pnl FROM trades WHERE substr(created_at,1,10)=?",(date.today().isoformat(),)).fetchone()["pnl"]
            if today<=-self.config.max_daily_loss_usd:
                self._audit(db,"ORDER_BLOCKED_DAILY_LOSS",{"today_pnl":today}); raise RuntimeError("daily paper loss limit reached")
            qty=notional_usd/fill; fee=abs(qty*fill)*self.config.taker_fee_rate
            if notional_usd*self.config.max_leverage>self.config.max_position_notional_usd+1e-9: raise RuntimeError("paper notional/leverage risk limit exceeded")
            open_side="LONG" if side=="BUY" else "SHORT"
            db.execute("INSERT INTO position VALUES(1,?,?,?,?,?)",(open_side,qty,fill,utc_now(),fee))
            db.execute("INSERT INTO trades VALUES(?,?,?,?,?,?,?,?,?)",(str(uuid.uuid4()),utc_now(),side,qty,fill,fee,0.0,reason,"PAPER"))
            self._audit(db,"PAPER_ORDER_FILLED",{"side":side,"qty":qty,"price":fill,"fee":fee})
            return {"status":"filled","mode":"PAPER","side":side,"qty":qty,"fill_price":fill,"fee_usd":fee,"position_side":open_side}

    def _close_qty(self,db,pos,qty,fill,side,reason):
        qty=min(float(qty),float(pos["qty"]))
        fee=abs(qty*fill)*self.config.taker_fee_rate
        direction=1 if pos["side"]=="LONG" else -1
        realized=direction*(fill-pos["entry_price"])*qty
        db.execute("INSERT INTO trades VALUES(?,?,?,?,?,?,?,?,?)",(str(uuid.uuid4()),utc_now(),side,qty,fill,fee,realized,reason,"PAPER"))
        remaining=pos["qty"]-qty
        if remaining<=1e-12: db.execute("DELETE FROM position WHERE id=1")
        else: db.execute("UPDATE position SET qty=?,entry_fee=? WHERE id=1",(remaining,pos["entry_fee"]*(remaining/pos["qty"])))
        self._audit(db,"POSITION_PARTIALLY_CLOSED" if remaining>1e-12 else "POSITION_CLOSED",
                    {"side":side,"qty":qty,"remaining_qty":max(0,remaining),"realized_pnl":realized,"fee":fee,"reason":reason})
        return {"status":"filled","mode":"PAPER","side":side,"qty":qty,"fill_price":fill,
                "remaining_qty":max(0,remaining),"realized_pnl_usd":realized,"fee_usd":fee}

    def close_paper_fraction(self,fraction:float,price:float,reason:str):
        if not 0<fraction<=1 or price<=0: raise ValueError("fraction must be in (0,1] and price positive")
        with self._lock,self._connect() as db:
            self._assert_active(db); pos=self._position(db)
            if not pos: raise RuntimeError("no open paper position")
            side="SELL" if pos["side"]=="LONG" else "BUY"
            fill=price*(1-self.config.slippage_bps/10000 if side=="SELL" else 1+self.config.slippage_bps/10000)
            return self._close_qty(db,pos,pos["qty"]*fraction,fill,side,reason)

    def audit_log(self,limit:int=100):
        with self._connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?",(max(1,min(limit,500)),)).fetchall()]
