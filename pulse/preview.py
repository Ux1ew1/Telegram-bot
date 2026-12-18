"""Fictional data for offline UI review only. No credentials or network."""
import random
from datetime import datetime
from decimal import Decimal as D

from .strategy import MSK, BAR, analyze, explain, plan
from .config import Config


def sample_bars(end, price, seed, side=""):
    rng = random.Random(seed)
    bars = []
    x = price * (0.984 if side == "Buy" else 1.016 if side == "Sell" else 1)
    for i in range(120):
        drift = (0.00032 if side == "Buy" else -.00032 if side else 0)
        if i >= 99:
            drift = 0.0001 if side == "Buy" else -.0001 if side else 0
        y = x * (1 + drift + rng.gauss(0, .00165))
        vol = rng.uniform(40, 128)
        if i == 119 and side:
            y = max(b[2] for b in bars[-50:]) * 1.0015 if side == "Buy" else min(b[3] for b in bars[-50:]) * .9985
            vol = 205
        bars.append([end - BAR*(120-i), x, max(x, y)*(1+rng.random()*.0012),
                     min(x, y)*(1-rng.random()*.0012), y, vol])
        x = y
    for b in bars:
        b[1:5] = [round(v*price/x, 2) for v in b[1:5]]
    return bars


def sample():
    end = int(datetime(2026, 12, 18, 14, 30, tzinfo=MSK).timestamp()*1000)
    pairs = Config.pairs
    prices = [94518.4, 3284.72, 186.42]
    scans = [analyze(sym, sample_bars(end, prices[i], (37, 12, 16)[i], "Buy" if not i else ""))
             for i, sym in enumerate(pairs)]

    def trade(scan, i):
        price, sym = scan["price"], scan["symbol"]
        entry = str(price)
        tick, step = {"BTCUSDT": ("0.1", "0.001"), "ETHUSDT": ("0.01", "0.01"),
                      "SOLUSDT": ("0.01", "0.1")}[sym]
        info = dict(status="Trading", contractType="LinearPerpetual", priceFilter=dict(tickSize=tick),
                    lotSizeFilter=dict(qtyStep=step, maxOrderQty="1000", minOrderQty=step, minNotionalValue="5"))
        size = plan(scan, info, dict(bid1Price=entry, ask1Price=entry), Config(), D("5000"), D("45"))
        return dict(id=str(i), symbol=sym, state="open", side=scan["side"], signal=scan,
                    created=scan["at"]+12000, entry=entry, filled=size["qty"], protected=True,
                    why=explain(scan, scans if i == 0 else [scan]), **size)

    active = trade(scans[0], 0)
    active.update(unreal=3.56, mark=round(prices[0]+3.56/float(active["filled"]), 2))
    hist = []
    for i, value in enumerate([8.18, 10.22, -5.85, 7.12, -4.25, 8.82, 6.93, -3.58, -4.5, 6.97, 8.25, -5.21, 9.55, -4.4, 8.24, 7.12, 9.68, -4.18], 1):
        p = i % 3
        ts = end - ((i-1)//2*96 + (i-1)%2*16 + 14)*BAR
        side = "Sell" if i % 3 == 1 else "Buy"
        scan = analyze(pairs[p], sample_bars(ts, round(prices[p]*(1-.0017*i), 2), i+70, side))
        t = trade(scan, i)
        exit_price = scan["price"] + ((value/float(t["filled"]) + scan["price"]*.0012) * (1 if side=="Buy" else -1))
        t.update(state="closed", pnl=value, closed=ts+6*BAR, exit=round(exit_price, 2))
        hist.append(t)
    return dict(mode="preview", running=False, note="Вымышленные данные · сделки не отправляются",
                at=end+84200, current=active, history=hist, scans=scans, ai=False, decision="",
                wallet=dict(balance=5069.31, equity=5072.87, available=3935.09),
                limits=dict(capital=5000, realized=18.40, count=3, max=4, used=0, limit=50,
                            left=50, risk=.25, loss=1))
