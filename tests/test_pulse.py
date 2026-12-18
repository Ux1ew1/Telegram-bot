import base64
import hashlib
import hmac
import json
import queue
import sqlite3
import threading
import time
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from decimal import Decimal as D
from unittest.mock import patch, Mock

from pulse.analysis import describe
from pulse.chart import png
from pulse.config import config, Config
from pulse.engine import Engine
from pulse.exchange import Bybit, DEMO, MAIN, Fault, Rejected
from pulse.preview import sample_bars
from pulse.server import serve
from pulse.store import Store
from pulse.strategy import BAR, analyze, candles, plan, rank
from pulse.telegram import Chat, telegram

END = 1797593400000 // BAR * BAR
CFG = Config(pairs=("BTCUSDT",), key="testkey", secret="testsecret", owner=127)
INFO = dict(status="Trading", contractType="LinearPerpetual", priceFilter=dict(tickSize="0.1"),
            lotSizeFilter=dict(qtyStep="0.001", minOrderQty="0.001", maxOrderQty="999", minNotionalValue="5"))
BOOK = dict(bid1Price="94518.4", ask1Price="94518.4")


def signal(ts=END, side="Buy"):
    return analyze("BTCUSDT", sample_bars(ts, 94518.4, 37, side))


class Market:
    def __init__(self):
        self.intent = None
        self.entries, self.exits = 0, 0
        self.equity = 1000
        self.result = "Filled"
        self.flat = self.unprotected = self.wrong = self.lost = False

    def scan(self, symbol, ts):
        return signal(ts // BAR * BAR)

    def market(self, symbol):
        return INFO, BOOK

    def preflight(self, symbol):
        pass

    def wallet(self):
        return dict(balance=self.equity, available=self.equity, equity=self.equity)

    def enter(self, trade):
        self.entries += 1
        self.intent = trade.copy()
        if self.lost:
            raise Fault("lost")

    def order(self, sym, key):
        if not self.result:
            return None
        self.size = {"Filled": self.intent["qty"], "Cancelled": "0", "PartiallyFilledCanceled": "0.001"}[self.result]
        return dict(side="Buy", cumExecQty=self.size, orderStatus=self.result, avgPrice="94518.4")

    def positions(self, sym):
        return [dict(size="0" if self.flat else self.size, positionIdx=0, side="Sell" if self.wrong else "Buy",
                     avgPrice="94518.4", markPrice="94520", unrealisedPnl="0.02", leverage="1",
                     stopLoss="0" if self.unprotected else self.intent["stop"], takeProfit=self.intent["take"])]

    def closed(self, trade):
        return [dict(closedSize=self.size, avgEntryPrice="94518.4", avgExitPrice="94200",
                     closedPnl="-0.836", updatedTime=str(trade["created"]+2000))]

    def reduce(self, t):
        self.exits += 1


class StrategyTests(unittest.TestCase):
    def test_partial_candle_is_dropped_and_rows_sorted(self):
        bars = signal()["bars"]
        current = [END, 2, 10000000, 1, 200000, 9000000]
        self.assertEqual(candles([current]+bars[::-1], END+2500), bars)

    def test_gaps_and_stale_fail(self):
        bars = signal()["bars"]
        for bad in (bars[:-1], bars[:30]+bars[31:], bars[:99], bars+[bars[-1]]):
            with self.assertRaises(ValueError):
                candles(bad, END)

    def test_breakouts_and_volume(self):
        long, short = signal(), signal(side="Sell")
        self.assertEqual((long["side"], short["side"]), ("Buy", "Sell"))
        bars = long["bars"]
        bars[-1][5] = 0
        self.assertFalse(analyze("BTCUSDT", bars)["side"])
        self.assertEqual(rank([long, dict(short, vol=9)])[0]["side"], "Sell")

    def test_sizing(self):
        for side in ("Buy", "Sell"):
            p = plan(signal(side=side), INFO, BOOK, CFG, D(1000), D("1.2"))
            entry, stop, take, qty = map(D, (p["limit"], p["stop"], p["take"], p["qty"]))
            self.assertLessEqual(p["risk"], 1.2)
            self.assertLessEqual(qty * entry, 250)
            self.assertEqual(qty % D(".001"), 0)
            self.assertEqual(take-entry, (entry-stop)*2)
            self.assertEqual(stop < entry, side=="Buy")

    def test_skip_minimum_and_chasing(self):
        for book, capital in [(BOOK, 10), (dict(ask1Price="96005", bid1Price="96000"), 1000)]:
            with self.assertRaises(ValueError):
                plan(signal(), INFO, book, CFG, D(capital), D("10"))


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.db = Store(":memory:")
        self.addCleanup(self.db.db.close)
        self.api = Market()
        self.ts = END + 7000
        self.event = threading.Event()
        self.event.set()
        self.notes = []
        self.e = self.engine()

    def engine(self):
        return Engine(CFG, self.db, self.api, lambda *args: self.notes.append(args), self.event, lambda:self.ts)

    def test_restart_after_lost_reply_without_duplicate(self):
        self.api.lost = True
        with self.assertRaises(Fault):
            self.e.tick()
        self.assertEqual(self.db.active()["state"], "pending")
        self.event.clear()
        e2 = self.engine()
        e2.tick()
        self.assertTrue(e2.trade["protected"])
        self.api.flat = True
        self.event.set()
        e2.tick()
        e2.tick()
        self.assertIsNone(self.db.active())
        self.assertEqual(self.api.entries, 1)
        self.assertEqual(self.db.recent()[0]["pnl"], -.836)
        self.assertEqual(e2.limits["count"], 1)

    def test_definitive_rejection_does_not_leave_phantom_position(self):
        self.api.enter = Mock(side_effect=Rejected("110094"))
        with self.assertRaises(Rejected):
            self.e.tick()
        self.assertIsNone(self.db.active())
        self.engine().tick()
        self.api.enter.assert_called_once()

    def test_unresolved_never_retried(self):
        self.api.result = None
        self.e.tick()
        self.ts += 60000
        with self.assertRaises(Fault):
            self.engine().tick()
        self.assertEqual(self.api.entries, 1)

    def test_cancelled_and_partial_ioc(self):
        self.api.result = "Cancelled"
        self.e.tick()
        self.e.tick()
        self.assertIsNone(self.e.trade)
        self.assertEqual(self.api.entries, 1)
        self.ts += BAR
        self.api.result = "PartiallyFilledCanceled"
        self.e.tick()
        self.assertEqual(self.e.trade["filled"], "0.001")

    def test_no_protection_requests_one_exit(self):
        self.api.unprotected = True
        self.e.tick()
        self.ts += 6000
        self.e.tick()
        self.e.tick()
        self.assertFalse(self.event.is_set())
        self.assertEqual(self.api.exits, 1)
        self.assertEqual(self.db.active()["state"], "closing")

    def test_changed_position_is_untouched(self):
        self.e.tick()
        self.api.wrong = True
        self.e.close_id = self.e.trade["id"]
        with self.assertRaises(Fault):
            self.e.tick()
        self.assertEqual(self.api.exits, 0)

    def test_time_exit_works_when_paused(self):
        self.e.tick()
        self.event.clear()
        self.ts += BAR*16
        self.e.tick()
        self.assertEqual(self.api.exits, 1)

    def test_no_entries_on_pause_or_stale_signal(self):
        self.event.clear()
        self.e.tick()
        self.event.set()
        self.ts += 95000
        self.e.tick()
        self.assertEqual(self.api.entries, 0)

    def test_daily_cap_survives_restart(self):
        self.event.clear()
        self.e.tick()
        self.api.equity = 989
        self.event.set()
        self.engine().tick()
        self.assertEqual(self.api.entries, 0)
        self.ts += BAR*96
        self.e.tick()
        self.assertEqual(self.api.entries, 1)

    def test_daily_loss_forces_exit(self):
        self.e.tick()
        self.api.equity = 989
        self.e.tick()
        self.assertEqual(self.api.exits, 1)
        self.assertFalse(self.event.is_set())

    def test_owner_controls_full_cycle(self):
        self.event.clear()
        q = queue.Queue()
        chat = Chat(CFG, self.e.snapshot, self.event, q)
        def command(text):
            chat.handle(dict(text=text, chat=dict(id=127, type="private"), date=int(time.time()),
                             **{"from":{"id":127}}))
        self.e.tick()
        with patch("pulse.telegram.now_ms", return_value=self.ts):
            command("/run")
            self.assertFalse(self.event.is_set())
            command("/confirm " + chat.challenge[0])
            self.assertTrue(self.event.is_set())
            self.e.tick()
            self.assertEqual(self.e.trade["state"], "open")
            command("/status")
            command("/chart")
            command("/why")
            command("/close")
            self.assertTrue(q.empty())
            command("/confirm " + chat.challenge[0])
            self.assertFalse(self.event.is_set())
            kind, key, ts = q.get_nowait()
            self.assertEqual((kind, key, ts), ("close", self.e.trade["id"], self.ts))
            self.e.close_id = key
            self.e.tick()
            self.assertEqual(self.api.exits, 1)
            self.api.flat = True
            self.e.tick()
            self.assertEqual(len(self.db.recent()), 1)
            self.assertFalse(self.db.active())

    def test_unique_active(self):
        self.e.tick()
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.save(dict(self.e.trade, id="other"))

    def test_chart_and_ai_payload_exclude_account(self):
        self.e.tick()
        img = png(self.e.trade["signal"], self.e.trade)
        self.assertTrue(img.startswith(b"\x89PNG"))
        with patch("pulse.analysis.http", return_value={"choices":[{"message":{"content":"OK"}}]}) as request:
            self.assertEqual(describe(CFG, self.e.trade, img), "OK")
            body = request.call_args.args[1]
            self.assertIn(b"data:image/png;base64,", body)
            for key in ("testsecret", "testkey", "wallet", "balance", "filled", self.e.trade["id"]):
                self.assertNotIn(key, json.dumps(json.loads(body)["messages"][0]["content"][0]))


class ReplayTests(unittest.TestCase):
    def test_strict_next_bar_and_ambiguous_stop(self):
        from backtest import simulate
        bars = signal()["bars"]
        self.assertEqual(simulate(CFG, {"BTCUSDT": (INFO,bars)})[0], [])
        both = [END, 94518.4, 98500, 91100, 95500, 1]
        trades, equity, dd = simulate(CFG, {"BTCUSDT": (INFO, bars + [both])})
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["reason"], "SL")
        self.assertLess(equity, CFG.capital)
        self.assertGreater(dd, 0)

    def test_missed_breakout_is_skipped(self):
        from backtest import simulate
        bars = signal()["bars"] + [[END, 96000, 97000, 95000, 96500, 200]]
        self.assertFalse(simulate(CFG, {"BTCUSDT": (INFO,bars)})[0])


class AdapterTests(unittest.TestCase):
    def test_config_live_guard(self):
        env = dict(BYBIT_DEMO_KEY="demo", BYBIT_DEMO_SECRET="test", TELEGRAM_OWNER_ID="1",
                   TELEGRAM_TOKEN="100:"+"a"*32, WEB_PASSWORD="b"*20)
        self.assertEqual(config(env).mode,"demo")
        for extra in [dict(MODE="prod"),dict(MODE="live",BYBIT_LIVE_KEY="live",BYBIT_LIVE_SECRET="secret"),
                      dict(RISK_PERCENT="nan"),dict(DAILY_LOSS_PERCENT=".1"),dict(TELEGRAM_OWNER_ID="0")]:
            with self.assertRaises(ValueError):
                config({**env,**extra})
        live = config(dict(env,MODE="live",LIVE_CONFIRM="I_ACCEPT_REAL_MONEY_RISK",
                           BYBIT_LIVE_KEY="live", BYBIT_LIVE_SECRET="ok"))
        self.assertEqual(Bybit(live).host,MAIN)
        self.assertNotIn(live.token,repr(live))

    @patch("pulse.exchange.now_ms",return_value=END)
    @patch("pulse.exchange.http")
    def test_signing_demo_orders_and_public_data(self, http, clock):
        api=Bybit(CFG)
        http.return_value=dict(retCode=0, time=END, result={})
        api.api("market/kline", public=True, category="linear")
        url,_,headers=http.call_args.args
        self.assertTrue(url.startswith(MAIN+"/"))
        self.assertNotIn("X-BAPI-API-KEY",headers)
        t=dict(id="p15-1",symbol="BTCUSDT",side="Buy",qty=".002",stop="12",take="15",limit="13",
               filled=".001",exit_id="exit")
        api.enter(t)
        url,body,headers=http.call_args.args
        self.assertTrue(url.startswith(DEMO+"/"))
        self.assertEqual(headers["X-BAPI-SIGN"],hmac.new(CFG.secret.encode(),
            f"{END}{CFG.key}5000".encode()+body,hashlib.sha256).hexdigest())
        o=json.loads(body)
        self.assertEqual((o["timeInForce"],o["stopLoss"],o["takeProfit"]),("IOC","12","15"))
        api.reduce(t)
        r=json.loads(http.call_args.args[1])
        self.assertTrue(r["reduceOnly"])
        self.assertEqual((r["qty"],r["side"]),(".001","Sell"))

    def test_live_leverage_and_foreign_positions(self):
        api=Bybit(replace(CFG,mode="live"))
        api.api=Mock(return_value={"list":[]})
        api.positions=Mock(side_effect=[[dict(size="1")],[],[dict(positionIdx=0,size="0",leverage="3")]])
        for _ in range(2):
            with self.assertRaises(Fault):
                api.preflight("BTCUSDT")
        self.assertFalse(any(c.kwargs.get("post") for c in api.api.call_args_list))

    def test_chat_auth_codes_and_pause(self):
        enabled=threading.Event()
        snap=dict(current=None, history=[], at=int(time.time()*1000))
        chat=Chat(CFG,lambda:snap,enabled,queue.Queue())
        def send(text,user=127,kind="private",age=0):
            chat.handle({"text":text,"from":{"id":user},"chat":{"id":user,"type":kind},
                         "date":int(time.time())-age})
        send("/run",user=128)
        send("/run",kind="group")
        send("/run",age=90)
        self.assertIsNone(chat.challenge)
        send("/run")
        code=chat.challenge[0]
        send("/confirm "+code)
        self.assertTrue(enabled.is_set())
        send("/pause")
        send("/confirm "+code)
        self.assertFalse(enabled.is_set())

    def test_photo_multipart(self):
        with patch("pulse.telegram.http",return_value=dict(ok=True,result=True)) as req:
            telegram("token","sendPhoto",dict(chat_id=1,caption="пример"),b"fakepng")
            self.assertIn(b'filename="pulse.png"',req.call_args.args[1])
            self.assertIn(b'fakepng',req.call_args.args[1])

    def test_readonly_panel(self):
        server=serve(0,"secret",lambda:{"mode":"demo"})
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        addr=f"http://127.0.0.1:{server.server_port}"
        with self.assertRaises(urllib.error.HTTPError) as resp:
            urllib.request.urlopen(addr+"/state",timeout=3)
        self.assertEqual(resp.exception.code,401)
        resp.exception.close()
        headers={"Authorization":"Basic "+base64.b64encode(b"pulse:secret").decode()}
        with urllib.request.urlopen(urllib.request.Request(addr+"/state",headers=headers),timeout=3) as r:
            self.assertEqual(json.load(r),dict(mode="demo"))
        for path in ("/.env","/run"):
            with self.assertRaises(urllib.error.HTTPError) as resp:
                urllib.request.urlopen(urllib.request.Request(addr+path,headers=headers),timeout=3)
            self.assertEqual(resp.exception.code,404)
            resp.exception.close()


if __name__ == "__main__":
    unittest.main()
