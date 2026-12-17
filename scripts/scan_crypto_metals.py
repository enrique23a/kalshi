import os
import json
import asyncio
import httpx
from pathlib import Path
import csv
from datetime import datetime, timezone
BASE = "https://external-api.kalshi.com/trade-api/v2"
STATE_FILE = Path("alerts_state.json")
HISTORY_FILE = Path("signals_history.csv")
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
PRICE_API = "https://data-api.binance.vision/api/v3"

PRICE_SYMBOLS = {
    "BTC": "BTCUSDT",
    "ETH": "ETHUSDT",
    "SOL": "SOLUSDT",
    "XRP": "XRPUSDT",
    "DOGE": "DOGEUSDT",
    "BNB": "BNBUSDT",
}
ASSETS = {
    "BTC": ["bitcoin", "btc"],
    "ETH": ["ethereum", "ether", "eth"],
    "SOL": ["solana", "sol"],
    "XRP": ["xrp", "ripple"],
    "DOGE": ["dogecoin", "doge"],
    "BNB": ["bnb", "binance coin"],
    "HYPE": ["hyperliquid", "hype"],
    "NEAR": ["near protocol", "near"],
    "ZEC": ["zcash", "zec"],
    "GOLD": ["gold", "oro"],
    "SILVER": ["silver", "plata"],
}

async def api_get(client, url, params=None):
    for attempt in range(5):
        try:
            response = await client.get(url, params=params)

            if response.status_code == 429 or response.status_code >= 500:
                retry = response.headers.get("Retry-After")
                delay = float(retry) if retry else min(3 * (2 ** attempt), 45)
                print(f"Kalshi respondió {response.status_code}. Esperando {delay}s.")
                await asyncio.sleep(delay)
                continue

            response.raise_for_status()
            await asyncio.sleep(0.4)
            return response.json()

        except httpx.HTTPStatusError:
            raise
        except (httpx.TimeoutException, httpx.TransportError) as error:
            if attempt == 4:
                raise
            delay = min(3 * (2 ** attempt), 45)
            print(f"Error de conexión: {error}. Reintentando en {delay}s.")
            await asyncio.sleep(delay)

    raise RuntimeError("Kalshi no respondió después de varios intentos.")

def save_signal(asset, ticker, title, direction, ratio, yes_bid, total, price_data=None):
    columns = [
        "timestamp", "asset", "ticker", "market",
        "direction", "yes_pressure", "yes_bid", "depth",
        "price", "change_1m", "change_5m", "change_15m",
        "trend", "result", "evaluated_at"
    ]

    rows = []

    if HISTORY_FILE.exists():
        with HISTORY_FILE.open("r", newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            old_columns = reader.fieldnames or []
            rows = list(reader)

        # Conservar cualquier columna adicional del historial.
        for column in old_columns:
            if column not in columns:
                columns.append(column)

        # Migrar las filas antiguas sin borrar resultados.
        temp_file = HISTORY_FILE.with_suffix(".tmp")

        with temp_file.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)

        temp_file.replace(HISTORY_FILE)

    else:
        with HISTORY_FILE.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=columns)
            writer.writeheader()

    new_row = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "asset": asset,
        "ticker": ticker,
        "market": title,
        "direction": direction,
        "yes_pressure": round(ratio * 100, 2),
        "yes_bid": yes_bid,
        "depth": total,
        "price": price_data["price"] if price_data else "",
        "change_1m": price_data["change_1m"] if price_data else "",
        "change_5m": price_data["change_5m"] if price_data else "",
        "change_15m": price_data["change_15m"] if price_data else "",
        "trend": price_data["trend"] if price_data else "",
        "result": "PENDING",
        "evaluated_at": ""
    }

    with HISTORY_FILE.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writerow(new_row)

def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

async def telegram(client, message):
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Faltan los secretos de Telegram.")

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    response = await client.post(
        url,
        json={"chat_id": CHAT_ID, "text": message},
        timeout=20
    )
    response.raise_for_status()

def identify_asset(text):
    text = text.lower()
    for asset, keywords in ASSETS.items():
        if any(word in text for word in keywords):
            return asset
    return None

def is_15_minute(series):
    text = (
        str(series.get("ticker", "")) + " " +
        str(series.get("title", "")) + " " +
        str(series.get("frequency", ""))
    ).lower()

    markers = ("15m", "15-min", "15 min", "15 minute")
    return any(marker in text for marker in markers)

def get_depth(levels):
    return sum(float(level[1]) for level in levels[-5:])
async def get_price_analysis(client, asset):
    symbol = PRICE_SYMBOLS.get(asset)

    if not symbol:
        return None

    response = await client.get(
        f"{PRICE_API}/klines",
        params={
            "symbol": symbol,
            "interval": "1m",
            "limit": 16
        }
    )
    response.raise_for_status()
    candles = response.json()

    if len(candles) < 16:
        return None

    closes = [float(candle[4]) for candle in candles]
    current = closes[-1]
    previous = closes[-2]
    five_min_ago = closes[-6]
    fifteen_min_ago = closes[-1] if len(closes) < 16 else closes[0]

    change_1m = (current / previous - 1) * 100
    change_5m = (current / five_min_ago - 1) * 100
    change_15m = (current / fifteen_min_ago - 1) * 100

    if change_1m > 0 and change_5m > 0:
        trend = "ALCISTA"
    elif change_1m < 0 and change_5m < 0:
        trend = "BAJISTA"
    else:
        trend = "MIXTA"

    return {
        "symbol": symbol,
        "price": current,
        "change_1m": change_1m,
        "change_5m": change_5m,
        "change_15m": change_15m,
        "trend": trend
    }

async def get_metal_price_analysis(client, asset):
    symbol = "xau" if asset == "GOLD" else "silver"

    try:
        response = await client.get(
            "https://xaus.com/api/v1/chart",
            params={
                "symbol": symbol,
                "range": "1d",
                "interval": "1m"
            }
        )
        response.raise_for_status()

        data = response.json()
        points = data.get("points", [])

        if data.get("data_state", {}).get("status") != "fresh":
            return None

        if len(points) < 16:
            return None

        closes = [float(point["c"]) for point in points]

        current = closes[-1]
        previous = closes[-2]
        five_min_ago = closes[-6]
        fifteen_min_ago = closes[-16]

        change_1m = (current / previous - 1) * 100
        change_5m = (current / five_min_ago - 1) * 100
        change_15m = (current / fifteen_min_ago - 1) * 100

        if change_1m > 0 and change_5m > 0:
            trend = "ALCISTA"
        elif change_1m < 0 and change_5m < 0:
            trend = "BAJISTA"
        else:
            trend = "MIXTA"

        return {
            "symbol": symbol,
            "price": current,
            "change_1m": change_1m,
            "change_5m": change_5m,
            "change_15m": change_15m,
            "trend": trend
        }

    except Exception as error:
        print(f"Error consultando {asset}: {error}")
        return None


async def scan():
    state = load_state()
    new_state = {}
    errors = 0
    checked = 0
    alerts = 0

    async with httpx.AsyncClient(timeout=30) as client:
        data = await api_get(client, f"{BASE}/series")
        series_list = data.get("series", [])

        targets = []
        for series in series_list:
            if not is_15_minute(series):
                continue

            text = str(series.get("ticker", "")) + " " + str(series.get("title", ""))
            asset = identify_asset(text)

            if asset:
                targets.append((series["ticker"], asset))

        print(f"Series de 15 minutos encontradas: {len(targets)}")

        for series_ticker, asset in targets:
            try:
                data = await api_get(
                    client,
                    f"{BASE}/markets",
                    params={
                        "series_ticker": series_ticker,
                        "status": "open",
                        "limit": 100
                    }
                )

                markets = data.get("markets", [])

                for market in markets:
                    ticker = market.get("ticker")
                    title = market.get("title", ticker)

                    if not ticker:
                        continue

                    try:
                        book_data = await api_get(
                            client,
                            f"{BASE}/markets/{ticker}/orderbook",
                            params={"depth": 10}
                        )

                        book = book_data.get("orderbook_fp", {})
                        yes = book.get("yes_dollars", [])
                        no = book.get("no_dollars", [])

                        if not yes or not no:
                            continue

                        yes_depth = get_depth(yes)
                        no_depth = get_depth(no)
                        total = yes_depth + no_depth

                        if total < 25:
                            continue

                        ratio = yes_depth / total

                        if ratio >= 0.68:
                            direction = "YES"
                        elif ratio <= 0.32:
                            direction = "NO"
                        else:
                            continue

                        key = f"{ticker}:{direction}"
                        new_state[key] = True
                        checked += 1

                        if state.get(key):
                            continue

                        yes_bid = float(yes[-1][0])
                        no_bid = float(no[-1][0])
                        yes_ask = 1.0 - no_bid
                        no_ask = 1.0 - yes_bid
                        spread = yes_ask - yes_bid
                        if asset in ("GOLD", "SILVER"):
                            price_data = await get_metal_price_analysis(client, asset)
                        else:
                            price_data = await get_price_analysis(client, asset)
                        if not price_data:
                            new_state.pop(key, None)
                            checked -= 1
                            continue
                        if price_data:
                            price_text = (
                                f"Precio actual: ${price_data['price']:,.4f}\n"
                                f"Último minuto: {price_data['change_1m']:+.3f}%\n"
                                f"Últimos 5 min: {price_data['change_5m']:+.3f}%\n"
                                f"Últimos 15 min: {price_data['change_15m']:+.3f}%\n"
                                f"Tendencia: {price_data['trend']}\n"
                            )
                        else:
                            price_text = "Precio externo: no disponible\n"

                        message = (
                            f"📊 ANÁLISIS KALSHI: {direction}\n\n"
                            f"Activo: {asset}\n"
                            f"Mercado: {title}\n"
                            f"Ticker: {ticker}\n\n"
                            f"📈 PRECIO DEL ACTIVO\n"
                            f"{price_text}\n"
                            f"📚 LIBRO DE ÓRDENES\n"
                            f"Presión YES: {ratio * 100:.1f}%\n"
                            f"Presión NO: {(1-ratio) * 100:.1f}%\n"
                            f"YES bid: ${yes_bid:.3f}\n"
                            f"YES ask: ${yes_ask:.3f}\n"
                            f"Spread: {spread * 100:.1f}¢\n"
                            f"Profundidad: {total:.0f}\n\n"
                            f"⚠️ DECISIÓN: OBSERVAR\n"
                            f"Esta señal aún no confirma una entrada.\n"
                            f"Sin operaciones automáticas."
                        )

                        await telegram(client, message)
                        save_signal(asset, ticker, title, direction, ratio, yes_bid, total, price_data)
                        alerts += 1
                        print(f"Alerta enviada: {ticker} {direction}")
                    except Exception as error:
                        errors += 1
                        print(f"Error en mercado {ticker}: {error}")

            except Exception as error:
                errors += 1
                print(f"Error en serie {series_ticker}: {error}")

        STATE_FILE.write_text(json.dumps(new_state, indent=2))

    print(f"Escaneo terminado. Mercados con señal: {checked}. Alertas nuevas: {alerts}. Errores: {errors}.")

    if errors and checked == 0 and alerts == 0:
        raise RuntimeError("El escaneo tuvo errores y no pudo validar señales.")

if __name__ == "__main__":
    asyncio.run(scan())
