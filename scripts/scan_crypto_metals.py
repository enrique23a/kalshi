import os
import json
import asyncio
import httpx
from pathlib import Path

BASE = "https://external-api.kalshi.com/trade-api/v2"
STATE_FILE = Path("alerts_state.json")

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# Activos que queremos vigilar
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

def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

async def telegram(client, message):
    if not TOKEN or not CHAT_ID:
        print("Faltan los secretos de Telegram.")
        return

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    response = await client.post(
        url,
        json={"chat_id": CHAT_ID, "text": message}
    )
    response.raise_for_status()

def identify_asset(text):
    text = text.lower()
    for asset, keywords in ASSETS.items():
        if any(word in text for word in keywords):
            return asset
    return None

def is_15_minute(series):
    ticker = str(series.get("ticker", "")).lower()
    title = str(series.get("title", "")).lower()
    frequency = str(series.get("frequency", "")).lower()
    description = f"{ticker} {title} {frequency}"

    markers = ("15m", "15-min", "15 min", "15 minute")
    return any(marker in description for marker in markers)

def get_depth(levels):
    return sum(float(level[1]) for level in levels[-5:])

async def scan():
    state = load_state()
    new_state = {}

    async with httpx.AsyncClient(timeout=25) as client:
        # Descubrir las series disponibles en Kalshi
        response = await client.get(f"{BASE}/series")
        response.raise_for_status()
        series_list = response.json().get("series", [])

        targets = []
        for series in series_list:
            if not is_15_minute(series):
                continue

            text = (
                str(series.get("ticker", "")) + " " +
                str(series.get("title", ""))
            )
            asset = identify_asset(text)

            if asset:
                targets.append((series["ticker"], asset))

        print(f"Series de 15 minutos encontradas: {len(targets)}")

        for series_ticker, asset in targets:
            try:
                response = await client.get(
                    f"{BASE}/markets",
                    params={
                        "series_ticker": series_ticker,
                        "status": "open",
                        "limit": 1000
                    }
                )
                response.raise_for_status()
                markets = response.json().get("markets", [])

                for market in markets:
                    ticker = market.get("ticker")
                    title = market.get("title", ticker)

                    if not ticker:
                        continue

                    book_response = await client.get(
                        f"{BASE}/markets/{ticker}/orderbook",
                        params={"depth": 10}
                    )
                    book_response.raise_for_status()

                    book = book_response.json().get("orderbook_fp", {})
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

                    # Evitar repetir la misma señal para el mismo mercado
                    key = f"{ticker}:{direction}"
                    new_state[key] = True

                    if state.get(key):
                        continue

                    yes_bid = float(yes[-1][0])
                    no_bid = float(no[-1][0])
                    yes_ask = 1.0 - no_bid
                    spread = yes_ask - yes_bid

                    message = (
                        f"📊 SEÑAL KALSHI: {direction}\n\n"
                        f"Activo: {asset}\n"
                        f"Mercado: {title}\n"
                        f"Ticker: {ticker}\n\n"
                        f"Presión YES: {ratio * 100:.1f}%\n"
                        f"Presión NO: {(1-ratio) * 100:.1f}%\n"
                        f"YES bid: ${yes_bid:.3f}\n"
                        f"YES ask estimado: ${yes_ask:.3f}\n"
                        f"Spread: {spread * 100:.1f}¢\n\n"
                        f"Profundidad total: {total:.0f} contratos\n"
                        f"⚠️ Señal orientativa basada en el libro "
                        f"de órdenes. No garantiza resultados.\n"
                        f"Sin operaciones automáticas."
                    )

                    await telegram(client, message)
                    print(f"Alerta enviada: {ticker} {direction}")

            except Exception as error:
                print(f"Error en {series_ticker}: {error}")

    STATE_FILE.write_text(json.dumps(new_state, indent=2))
    print("Escaneo terminado.")

if __name__ == "__main__":
    asyncio.run(scan())
