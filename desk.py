"""Local evidence, market checks and conditional alerts for the investment agent."""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parent
DATA_HOME = Path(
    os.environ.get("AOYING_INVESTOR_HOME") or Path.home() / ".local/share/aoying-investor"
).expanduser().resolve()
DB_PATH = DATA_HOME / "state" / "investment.sqlite3"
ASIA = ZoneInfo("Asia/Shanghai")
NEW_YORK = ZoneInfo("America/New_York")
X_USER = "705564530936418304"
BINANCE = "https://fapi.binance.com"
EQN = "https://api.eqn.news/public/v1/news"
PERIOD = timedelta(minutes=15)
NETWORK_ERRORS = (URLError, TimeoutError, ValueError, KeyError, TypeError)
DATA_KEYS = ("X_BEARER_TOKEN", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY", "ALPACA_ACCOUNT")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_json(url, params=None, headers=None):
    url = url + "?" + urlencode(params) if params else url
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "Personal research desk", **(headers or {})})
    with build_opener(NoRedirect()).open(request, timeout=12) as response:
        return json.load(response)


def now():
    return datetime.now(timezone.utc)


def parse_time(value):
    value = re.sub(r"(\.\d{6})\d+(?=Z|[+-])", r"\1", value)
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("Timestamp requires its time zone")
    return stamp.astimezone(timezone.utc)


def iso(stamp):
    return stamp.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def millis(value):
    return datetime.fromtimestamp(int(value) / 1000, timezone.utc)


def profile():
    return json.loads((DATA_HOME / "profile.json").read_text(encoding="utf-8"))


def data_credentials():
    values = {}
    path = DATA_HOME / ".env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            key = key.strip()
            if separator and key in DATA_KEYS:
                values[key] = value.strip()
    return {key: os.environ.get(key, values.get(key)) for key in DATA_KEYS}


def connect(write=False):
    if not write:
        connection = sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True, timeout=15)
    else:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = sqlite3.connect(DB_PATH, timeout=15)
        DB_PATH.chmod(0o600)
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS evidence (
                id TEXT NOT NULL, version TEXT NOT NULL, kind TEXT NOT NULL,
                source TEXT NOT NULL, url TEXT NOT NULL, published_at TEXT,
                seen_at TEXT NOT NULL, time_basis TEXT NOT NULL, title TEXT, body TEXT NOT NULL,
                PRIMARY KEY(id, version)
            );
            CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS alerts (
                id TEXT PRIMARY KEY, claimed_at TEXT NOT NULL, card TEXT NOT NULL
            );
        """)
    connection.row_factory = sqlite3.Row
    return connection


def initialize():
    DATA_HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    for example, name in (("profile.example.json", "profile.json"), (".env.example", ".env")):
        contents = (ROOT / example).read_bytes()
        try:
            fd = os.open(DATA_HOME / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as output:
            output.write(contents)
    with closing(connect(write=True)) as db:
        check = db.execute("PRAGMA quick_check").fetchone()[0]
    if check != "ok":
        raise sqlite3.DatabaseError(check)
    return {"data_home": str(DATA_HOME), "database": check}


def put(db, record, seen):
    fields = ("id", "kind", "source", "url", "published_at", "time_basis", "title", "body")
    item = {field: record.get(field) for field in fields}
    if not item["id"] or not item["body"] or not (item["url"] or "").startswith("https://"):
        raise ValueError("Evidence requires an id, text and HTTPS source")
    if item["published_at"]:
        item["published_at"] = iso(parse_time(item["published_at"]))
    # A different source or corrected text remains a distinct observed version.
    version = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
    return db.execute("""
        INSERT OR IGNORE INTO evidence
        (id, kind, source, url, published_at, time_basis, title, body, version, seen_at)
        VALUES (:id, :kind, :source, :url, :published_at, :time_basis, :title, :body, :version, :seen_at)
    """, {**item, "version": version, "seen_at": seen}).rowcount


def state(db, name, value=None):
    if value is not None:
        db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (name, json.dumps(value, ensure_ascii=False)))
    row = db.execute("SELECT value FROM state WHERE name=?", (name,)).fetchone()
    return json.loads(row[0]) if row else None


def latest(db, key):
    return db.execute("SELECT * FROM evidence WHERE id=? ORDER BY rowid DESC LIMIT 1", (key,)).fetchone()


def sync_x(db):
    token = data_credentials()["X_BEARER_TOKEN"]
    if not token:
        return {"status": "待配置 X_BEARER_TOKEN"}
    cursor = state(db, "x_cursor")
    query = {"max_results": 100, "post.fields": "created_at,note_post"}
    if cursor:
        query["since_id"] = cursor
    else:
        query["start_time"] = (now() - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    received = []
    visited = set()
    while True:
        page = get_json(f"https://api.x.com/2/users/{X_USER}/tweets", query, {"Authorization": f"Bearer {token}"})
        seen = iso(now())
        if page.get("errors") or not isinstance(page.get("meta"), dict):
            raise ValueError("X returned partial or invalid results; cursor preserved")
        received.extend((row, seen) for row in page.get("data", []))
        next_token = page["meta"].get("next_token")
        if not next_token:
            break
        if next_token in visited:
            raise ValueError("X pagination repeated; cursor preserved")
        visited.add(next_token)
        query["pagination_token"] = next_token
    with db:
        count = 0
        for row, seen in received:
            key = str(int(row["id"]))
            if row.get("author_id", X_USER) != X_USER:
                raise ValueError("Unexpected X author; cursor preserved")
            note = row.get("note_post") or row.get("note_tweet") or {}
            body = note.get("text") or row["text"]
            references = row.get("referenced_posts") or row.get("referenced_tweets") or []
            title = "@thankUcrypto"
            for reference in references:
                title += f" · {reference['type']} https://x.com/i/status/{int(reference['id'])}"
            if not references and body.startswith("RT @"):
                title += " · 转帖"
            count += put(db, {"id": "x:" + key, "kind": "x", "source": "X API",
                             "url": "https://x.com/thankUcrypto/status/" + key,
                             "published_at": row["created_at"], "time_basis": "X API",
                             "title": title, "body": body}, seen)
        if received:
            high = max(int(row["id"]) for row, _ in received)
            state(db, "x_cursor", str(max(high, int(state(db, "x_cursor") or "0"))))
    return {"status": "ok", "new_versions": count, "cursor": state(db, "x_cursor")}


def sync_news(db, channel):
    page = get_json(EQN, {"channel": channel, "limit": 20})
    seen = iso(now())
    rows = page["items"]
    with db:
        count = sum(put(db, {"id": f"eqn:{row['no']}", "kind": "news",
                            "source": row.get("source") or "Equation News",
                            "url": row.get("source_url") or row["url"],
                            "published_at": row["time"], "time_basis": "方程式快讯发布时间",
                            "title": (row.get("zh") or row.get("en")).splitlines()[0],
                            "body": row.get("zh") or row.get("en")}, seen) for row in rows)
    return {"status": "ok", "new_versions": count, "sample_size": len(rows)}


def source_error(error):
    return "HTTP " + str(error.code) if isinstance(error, HTTPError) else type(error).__name__


def sync(db):
    reports = {}
    for name in ("eqn_main", "eqn_binance", "eqn_tradfi", "x"):
        try:
            result = sync_x(db) if name == "x" else sync_news(db, name[4:])
        except NETWORK_ERRORS as error:
            result = {"status": "暂不可用", "error": source_error(error)}
        reports[name] = {**result, "checked_at": iso(now())}
        with db:
            state(db, "sync_" + name, reports[name])
    return reports


def quote_record(price, as_of, bars, market_open, source):
    stamp = now()
    if not math.isfinite(price) or price <= 0:
        raise ValueError("Invalid quote price")
    recent = [bar for bar in bars if bar[0] <= stamp]
    age = (stamp - as_of).total_seconds()
    status = "fresh" if market_open and -10 <= age <= 120 else "inactive"
    result = {"status": status, "price": price, "as_of": iso(as_of), "source": source,
              "market_open": market_open, "bars": [[iso(time), close] for time, close in recent[-5:]]}
    if len(recent) >= 2:
        result.update(previous_close=recent[-2][1], close=recent[-1][1], bar_time=iso(recent[-1][0]))
    return result


def crypto_market(symbol):
    tick = get_json(BINANCE + "/fapi/v2/ticker/price", {"symbol": symbol})
    candles = get_json(BINANCE + "/fapi/v1/klines", {"symbol": symbol, "interval": "15m", "limit": 98 if symbol == "ETHUSDT" else 8})
    bars = [(millis(candle[6] + 1), float(candle[4])) for candle in candles]
    result = quote_record(float(tick["price"]), millis(tick["time"]), bars, True,
                          "币安 USDⓈ-M 永续最近成交与 15 分钟 K 线")
    if symbol == "ETHUSDT" and "bar_time" in result:
        closed = [row for row in candles if millis(row[6] + 1) <= parse_time(result["bar_time"])]
        result["eth_short_setup"] = eth_short_setup(closed)
    return result


def eth_short_setup(candles):
    history = candles[-97:-1]
    if len(history) != 96 or any(b[0] - a[0] != 900_000 for a, b in zip(candles[-97:], candles[-96:])):
        return {"matched": False, "reason": "缺少连续的已完成 K 线"}
    trough = min(range(len(history)), key=lambda index: float(history[index][3]))
    if trough == len(history) - 1:
        return {"matched": False, "reason": "低点后尚无确认高点"}
    high = max(float(candle[2]) for candle in history[trough + 1:])
    rebound = high / float(history[trough][3]) - 1
    pullback = 1 - float(candles[-1][4]) / high
    support = min(float(candle[3]) for candle in history[-4:])
    return {"matched": rebound >= 0.05 and 0.01 <= pullback <= 0.03 and float(candles[-1][4]) < support,
            "rebound": rebound, "pullback": pullback, "trigger_support": support,
            "protective_stop": high * 1.002}


def equity_market(symbols):
    credentials = data_credentials()
    key, secret = credentials["APCA_API_KEY_ID"], credentials["APCA_API_SECRET_KEY"]
    if not (key and secret):
        return {symbol: {"status": "待配置美股行情凭据"} for symbol in symbols}
    headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
    host = "https://api.alpaca.markets" if credentials["ALPACA_ACCOUNT"] == "live" else "https://paper-api.alpaca.markets"
    is_open = get_json(host + "/v2/clock", headers=headers)["is_open"]
    param = {"symbols": ",".join(symbols), "feed": "iex"}
    root = "https://data.alpaca.markets/v2/stocks/"
    quotes = get_json(root + "quotes/latest", param, headers)["quotes"]
    start = (now() - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    history = get_json(root + "bars", {**param, "timeframe": "15Min", "start": start, "limit": 1000}, headers)["bars"]
    records = {}
    for symbol in symbols:
        tick = quotes.get(symbol)
        if not tick or not 0 < float(tick["bp"]) <= float(tick["ap"]):
            records[symbol] = {"status": "无有效报价"}
            continue
        bars = []
        for bar in history.get(symbol, []):
            start_time = parse_time(bar["t"])
            local = start_time.astimezone(NEW_YORK)
            if (9, 30) <= (local.hour, local.minute) < (16, 0):
                bars.append((start_time + PERIOD, float(bar["c"])))
        records[symbol] = quote_record((float(tick["bp"]) + float(tick["ap"])) / 2, parse_time(tick["t"]),
                                       bars, is_open, "Alpaca IEX 正股报价中点与 15 分钟 K 线")
    return records


def market(settings):
    symbols = settings["research_defaults"]
    futures = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        quotes = {symbol: pool.submit(crypto_market, symbol) for symbol in symbols["crypto_futures"]}
        equities = pool.submit(equity_market, symbols["us_equities"])
        for symbol, job in quotes.items():
            try:
                futures[symbol] = job.result()
            except NETWORK_ERRORS as error:
                futures[symbol] = {"status": "暂不可用", "error": source_error(error)}
        try:
            stocks = equities.result()
        except NETWORK_ERRORS as error:
            stocks = {symbol: {"status": "暂不可用", "error": source_error(error)} for symbol in symbols["us_equities"]}
    return {"checked_at": iso(now()), "crypto_futures": futures, "us_equities": stocks}


def check_plan(plan, evidence, quote, settings, stamp):
    side, group = plan["side"], plan["market"]
    low, high = map(float, plan["entry"])
    stop, trigger = float(plan["stop"]), float(plan["trigger"])
    targets = list(map(float, plan["targets"]))
    if side not in ("long", "short") or not targets or not all(
            math.isfinite(v) and v > 0 for v in [low, high, stop, trigger, *targets]):
        raise ValueError("Invalid direction or prices")
    levels = stop < low <= high < min(targets) if side == "long" else max(targets) < low <= high < stop
    if not levels or not plan["thesis"].strip() or not plan["invalidation"].strip():
        raise ValueError("The entry, stop, targets, thesis and invalidation must agree")
    if evidence is None or evidence["kind"] not in ("x", "news") or not evidence["published_at"]:
        return {"status": "观察", "reason": "缺少可定位的近期事件来源"}
    published = parse_time(evidence["published_at"])
    available = max(published, parse_time(evidence["seen_at"]))
    if not (stamp - timedelta(hours=24) <= published <= available <= stamp < parse_time(plan["expires_at"])):
        return {"status": "观察", "reason": "事件或交易计划超出有效期"}
    if quote["status"] != "fresh" or "bar_time" not in quote:
        return {"status": "观察", "reason": "报价或盘中 K 线不可用"}
    bar_time = parse_time(quote["bar_time"])
    if not available <= bar_time <= stamp or stamp - bar_time > PERIOD + timedelta(minutes=2):
        return {"status": "观察", "reason": "尚无事件收到后的新收盘信号"}
    previous, close = quote["previous_close"], quote["close"]
    crossed = previous <= trigger < close if side == "long" else previous >= trigger > close
    if not crossed or not low <= quote["price"] <= high:
        return {"status": "观察", "reason": "收盘未穿越触发价，或当前价已离开入场区间"}
    worst_entry = high if side == "long" else low
    currency = "USDT" if group == "crypto_futures" else "USD"
    risk = settings["risk_per_trade"][currency]
    cap = settings["max_position_notional"][currency]
    cost_per_unit = (worst_entry + stop) * 0.0007
    loss_per_unit = abs(worst_entry - stop) + cost_per_unit
    size = min(risk / loss_per_unit, cap / high) if (
        risk and cap and risk > 0 and cap > 0 and side in settings["approved_directions"][group]) else None
    return {"status": "下单建议" if size else "触发观察", "plan": plan, "source": evidence["url"],
            "event_available_at": iso(available), "quote": quote, "risk_currency": currency,
            "risk_per_unit_model": loss_per_unit, "quantity_upper_bound": size}


def claim(db, plan):
    settings = profile()
    group, symbol = plan["market"], plan["symbol"]
    if group not in ("crypto_futures", "us_equities") or symbol not in settings["research_defaults"][group]:
        raise ValueError("Instrument must be in the local watchlist")
    evidence = latest(db, plan["evidence_id"])
    try:
        quote = crypto_market(symbol) if group == "crypto_futures" else equity_market([symbol])[symbol]
    except NETWORK_ERRORS as error:
        quote = {"status": "暂不可用", "error": source_error(error)}
    result = check_plan(plan, evidence, quote, settings, now())
    if result["status"] != "下单建议":
        return result
    key = json.dumps([group, symbol, plan["side"], plan["evidence_id"], float(plan["trigger"])], separators=(",", ":"))
    notice_id = hashlib.sha256(key.encode()).hexdigest()[:20]
    result["notice_id"] = notice_id
    with db:
        inserted = db.execute("INSERT OR IGNORE INTO alerts VALUES (?, ?, ?)",
                              (notice_id, iso(now()), json.dumps(result, ensure_ascii=False))).rowcount
    return result if inserted else {"status": "重复", "notice_id": notice_id}


def doctor(db):
    codex = shutil.which("codex")
    login = "待安装"
    if codex:
        try:
            result = subprocess.run([codex, "login", "status"], capture_output=True, timeout=8, check=False)
            login = "已登录" if result.returncode == 0 else "本地登录未就绪"
        except (OSError, subprocess.TimeoutExpired):
            login = "登录状态暂不可用"
    credentials = data_credentials()
    settings = profile()
    return {
        "workspace": str(ROOT),
        "data_home": str(DATA_HOME),
        "python": sys.version.split()[0],
        "codex_login": login,
        "opencode_installed": shutil.which("opencode") is not None,
        "agent_file_exists": (ROOT / ".codex" / "agents" / "aoying-investor.toml").is_file(),
        "database": db.execute("PRAGMA quick_check").fetchone()[0],
        "archive_items": db.execute("SELECT COUNT(DISTINCT id) FROM evidence").fetchone()[0],
        "api_credentials_present": {
            "x": bool(credentials["X_BEARER_TOKEN"]),
            "alpaca": bool(credentials["APCA_API_KEY_ID"] and credentials["APCA_API_SECRET_KEY"]),
        },
        "risk_settings_present": {
            market: bool(settings["risk_per_trade"][currency] and settings["max_position_notional"][currency]
                         and settings["approved_directions"][market])
            for market, currency in (("crypto_futures", "USDT"), ("us_equities", "USD"))
        },
    }


def read_command(db, args):
    if args.command == "doctor":
        return doctor(db)
    if args.command == "show":
        return dict(row) if (row := latest(db, args.id)) else {"status": "没有这条记录"}
    if args.command == "status":
        groups = db.execute("""
            SELECT kind, COUNT(DISTINCT id) AS items, MIN(published_at) AS first_publication,
                   MAX(published_at) AS last_publication FROM evidence GROUP BY kind
        """)
        return {"archive": [dict(row) for row in groups], "profiles": str(DATA_HOME / "profile.json"),
                "sync": {row[0]: json.loads(row[1]) for row in db.execute("SELECT name,value FROM state")}}
    if args.command == "alerts":
        return [json.loads(row[0]) for row in db.execute("SELECT card FROM alerts ORDER BY claimed_at DESC LIMIT 15")]
    search = args.query.casefold()
    queries = tuple(part for part in search.split() if part)
    rows = db.execute("""
        SELECT id, kind, source, url, published_at, seen_at, time_basis, title, body FROM evidence AS e
        WHERE (kind=? OR ?='') AND rowid=(SELECT MAX(rowid) FROM evidence WHERE id=e.id)
        ORDER BY published_at DESC
    """, (args.kind, args.kind))
    matches = []
    for row in rows:
        item = dict(row)
        body = item.pop("body")
        context = ((item.get("title") or "") + " " + body).casefold()
        if all(part in context for part in queries):
            at = body.casefold().find(queries[0]) if queries else 0
            item["excerpt"] = body[max(0, at - 45):max(0, at - 45) + 290]
            matches.append(item)
        if len(matches) == args.limit:
            break
    return matches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "doctor", "profile", "status", "sync", "market", "alerts"):
        commands.add_parser(name)
    search_parser = commands.add_parser("search")
    search_parser.add_argument("query")
    search_parser.add_argument("--kind", default="")
    search_parser.add_argument("--limit", type=int, choices=range(1, 31), default=8)
    commands.add_parser("show").add_argument("id")
    commands.add_parser("import").add_argument("path", type=Path)
    commands.add_parser("claim").add_argument("path", type=Path)
    args = parser.parse_args()
    if args.command == "init":
        output = initialize()
    elif not DB_PATH.is_file() or not (DATA_HOME / "profile.json").is_file():
        parser.error("请先运行 ./investor.sh init")
    elif args.command == "profile":
        output = profile()
    elif args.command == "market":
        output = market(profile())
    else:
        db = connect(write=args.command in ("import", "sync", "claim"))
        try:
            if args.command == "import":
                with args.path.open(encoding="utf-8") as records, db:
                    seen = iso(now())
                    output = {"new_versions": sum(put(db, json.loads(line), seen) for line in records if line.strip())}
            elif args.command == "sync":
                output = sync(db)
            elif args.command == "claim":
                output = claim(db, json.loads(args.path.read_text(encoding="utf-8")))
            else:
                output = read_command(db, args)
        finally:
            db.close()
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (sqlite3.Error, OSError, KeyError, TypeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
