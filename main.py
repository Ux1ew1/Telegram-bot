import argparse
import copy
import os
import queue
import re
import sys
import threading
import time

from pulse.config import ROOT, environment, config
from pulse.engine import Engine
from pulse.exchange import Bybit, Fault, now_ms
from pulse.server import serve, page
from pulse.store import Store
from pulse.telegram import Chat, telegram


def identify():
    token = environment().get("TELEGRAM_TOKEN", "")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token):
        raise ValueError("Сначала укажите TELEGRAM_TOKEN в .env")
    print("Отправьте /id своему боту в личном чате в течение минуты.", flush=True)
    start, offset = time.time(), 0
    while time.time()-start < 65:
        for u in telegram(token, "getUpdates", dict(offset=offset, timeout=8, allowed_updates=["message"])):
            offset = u["update_id"] + 1
            m = u.get("message", {})
            if (m.get("chat", {}).get("type") == "private" and m.get("text") == "/id"
                    and m["date"] >= int(start)):
                print("TELEGRAM_OWNER_ID=" + str(m["from"]["id"]))
                return
    print("Команда не получена.")


def run(cfg):
    enabled, commands = threading.Event(), queue.Queue()
    data = ROOT / "data"
    data.mkdir(mode=0o700, exist_ok=True)
    # A SQLite exclusive lock on a dedicated local file excludes a second process.
    import sqlite3
    lock = sqlite3.connect(data / "instance.lock", timeout=0)
    try:
        lock.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        raise Fault("Другой экземпляр уже работает") from None
    db = Store(data / (cfg.mode + ".sqlite3"))
    snapshot = {}
    chat = Chat(cfg, lambda: snapshot, enabled, commands)
    engine = Engine(cfg, db, Bybit(cfg), chat.notify, enabled)
    snapshot = engine.snapshot()
    server = serve(cfg.port, cfg.password, lambda: snapshot)
    for worker in (chat.poll, chat.send):
        threading.Thread(target=worker, daemon=True).start()
    print(f"Pulse {cfg.mode.upper()} · http://127.0.0.1:{cfg.port} · /start в Telegram", flush=True)
    chat.notify(f"{cfg.mode.upper()} · Бот запущен на паузе. /start — панель, /run — новые входы.")
    try:
        while True:
            while not commands.empty():
                kind, key, value = commands.get()
                if kind == "ai":
                    engine.ai_result(key, value)
                elif kind == "close" and engine.trade and key == engine.trade["id"]:
                    if now_ms() - value <= 60000:
                        engine.close_id = key
                    else:
                        chat.notify("Подтверждение устарело, проверьте /status.")
            if enabled.is_set() and time.monotonic() - chat.connected > 35:
                engine.pause("Нет связи с Telegram")
            try:
                engine.tick()
            except Exception as ex:
                reason = str(ex) if isinstance(ex, Fault) else "Ошибка данных " + type(ex).__name__
                if reason != engine.last_error:
                    print(reason, flush=True)
                engine.pause(reason)
            snapshot = copy.deepcopy(engine.snapshot())
            fast = engine.trade and (engine.trade["state"] != "open" or not engine.trade.get("protected"))
            delay = 2 if fast else 5 if engine.trade or engine.last_error else 12
            for _ in range(delay * 4):
                time.sleep(.25)
                if not commands.empty() or enabled.is_set() != snapshot["running"]:
                    break
    finally:
        server.shutdown()
        db.db.close()
        lock.close()


def main():
    parser = argparse.ArgumentParser(description="Pulse · Bybit M15")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--preview", action="store_true", help="Сохранить автономную панель с примерами")
    group.add_argument("--id", action="store_true", help="Получить ID через /id")
    group.add_argument("--check", action="store_true", help="Только чтение Bybit и Telegram")
    args = parser.parse_args()
    if args.preview:
        from pulse.preview import sample
        out = ROOT / "preview.html"
        out.write_bytes(page(sample()))
        print(out)
    elif args.id:
        identify()
    else:
        cfg = config(environment())
        if args.check:
            api = Bybit(cfg)
            print("Telegram @" + telegram(cfg.token, "getMe", {})["username"])
            print(cfg.mode.upper(), api.wallet()["balance"], "USDT")
            for pair in cfg.pairs:
                print(pair, api.scan(pair, now_ms())["reason"],
                      "Плечо", [p.get("leverage") for p in api.positions(pair)])
        else:
            run(cfg)


if __name__ == "__main__":
    if os.name == "posix":
        os.umask(0o077)
    try:
        main()
    except (ValueError, Fault, OSError) as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        print("Остановлено. Проверьте открытые позиции на Bybit.")
