import os
import re
from dataclasses import dataclass, field
from decimal import Decimal as D, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def environment():
    data = {}
    path = ROOT / ".env"
    if path.exists():
        for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            key, eq, value = line.partition("=")
            if not eq or not re.fullmatch(r"[A-Z_0-9]+", key.strip()):
                raise ValueError(f"Ошибка формата .env в строке {n}")
            data[key.strip()] = value.strip().strip('"').strip("'")
    return {**data, **os.environ}


@dataclass(frozen=True)
class Config:
    mode: str = "demo"
    pairs: tuple = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
    capital: D = D("1000")
    risk: D = D("0.0025")
    loss: D = D("0.01")
    trades: int = 4
    fee: D = D("0.0006")
    port: int = 8765
    owner: int = 0
    token: str = field(default="", repr=False)
    password: str = field(default="", repr=False)
    key: str = field(default="", repr=False)
    secret: str = field(default="", repr=False)
    ai: str = field(default="", repr=False)
    model: str = "openai/gpt-4.1-mini"


def config(env):
    def required(name):
        if not env.get(name):
            raise ValueError(f"Заполните {name} в .env")
        return env[name]

    def number(name, default, low, high, whole=False):
        try:
            v = D(env.get(name, default))
            if v.is_finite() and low <= v <= high and (not whole or int(v) == v):
                return int(v) if whole else v
        except (InvalidOperation, ValueError):
            pass
        raise ValueError(f"Проверьте {name}. Допустимый диапазон {low}–{high}")

    mode = env.get("MODE", "demo")
    if mode not in {"demo", "live"}:
        raise ValueError("MODE должен быть demo или live")
    if mode == "live" and env.get("LIVE_CONFIRM") != "I_ACCEPT_REAL_MONEY_RISK":
        raise ValueError("Реальный счёт заблокирован. Прочитайте раздел LIVE в README.")
    prefix = f"BYBIT_{mode.upper()}_"
    key = required(prefix + "KEY")
    if mode == "live" and key == env.get("BYBIT_DEMO_KEY"):
        raise ValueError("Нужен отдельный ключ LIVE")
    pairs = tuple(dict.fromkeys(s.strip().upper() for s in env.get(
        "SYMBOLS", ",".join(Config.pairs)).split(",")))
    if not 1 <= len(pairs) <= 8 or not all(re.fullmatch(r"[A-Z0-9]{2,18}USDT", p) for p in pairs):
        raise ValueError("SYMBOLS должен содержать от 1 до 8 пар к USDT")
    pw = required("WEB_PASSWORD")
    if not pw.isascii() or not pw.isprintable() or len(pw) < 16:
        raise ValueError("WEB_PASSWORD должен содержать минимум 16 печатных ASCII-символов")
    token = required("TELEGRAM_TOKEN")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token):
        raise ValueError("Неверный формат TELEGRAM_TOKEN")
    risk = number("RISK_PERCENT", "0.25", D(".01"), 1) / 100
    loss = number("DAILY_LOSS_PERCENT", "1", D(".01"), 3) / 100
    if risk > loss:
        raise ValueError("Риск сделки превышает дневной лимит")
    return Config(mode, pairs, number("CAPITAL_USDT", "1000", 1, 10000000), risk, loss,
                  number("MAX_TRADES", "4", 1, 12, True),
                  number("FEE_PERCENT", "0.06", D(".01"), 1) / 100,
                  number("WEB_PORT", "8765", 1024, 65535, True),
                  number("TELEGRAM_OWNER_ID", "0", 1, 2**52, True), token, pw, key,
                  required(prefix + "SECRET"), env.get("POLZA_API_KEY", ""),
                  env.get("POLZA_MODEL") or Config.model)
