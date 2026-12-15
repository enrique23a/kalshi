import csv
import asyncio
from pathlib import Path
from datetime import datetime, timezone

import httpx

BASE = "https://external-api.kalshi.com/trade-api/v2"
HISTORY_FILE = Path("signals_history.csv")


async def get_market(client, ticker):
    response = await client.get(f"{BASE}/markets/{ticker}")
    response.raise_for_status()
    data = response.json()
    return data.get("market", data)


async def evaluate():
    if not HISTORY_FILE.exists():
        print("No existe el historial de señales.")
        return

    with HISTORY_FILE.open("r", newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file, restkey="_extra")
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)
        rows = [
            {key: value for key, value in row.items() if key in fieldnames}
            for row in rows
        ]
    if not rows:
        print("El historial está vacío.")
        return

    if "evaluated_at" not in fieldnames:
        fieldnames.append("evaluated_at")

    pending = [
        row for row in rows
        if row.get("result", "").upper() == "PENDING"
    ]

    updated = 0
    errors = 0

    async with httpx.AsyncClient(timeout=25) as client:
        for row in pending:
            ticker = row.get("ticker", "").strip()
            direction = row.get("direction", "").strip().lower()

            if not ticker or direction not in ("yes", "no"):
                errors += 1
                continue

            try:
                market = await get_market(client, ticker)

                status = str(market.get("status", "")).lower()
                outcome = str(market.get("result", "")).lower()

                if outcome in ("yes", "no"):
                    row["result"] = (
                        "WIN" if direction == outcome else "LOSS"
                    )
                    row["evaluated_at"] = datetime.now(
                        timezone.utc
                    ).isoformat()

                    updated += 1
                    print(f"{ticker}: {row['result']}")
                else:
                    print(f"{ticker}: todavía pendiente")

            except Exception as error:
                errors += 1
                print(f"Error en {ticker}: {error}")

            await asyncio.sleep(0.25)

    with HISTORY_FILE.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    wins = sum(row.get("result") == "WIN" for row in rows)
    losses = sum(row.get("result") == "LOSS" for row in rows)
    total = wins + losses

    accuracy = wins / total * 100 if total else 0

    print("----- RESULTADOS DEL BOT -----")
    print(f"WIN: {wins}")
    print(f"LOSS: {losses}")
    print(f"PENDIENTES: {len(pending) - updated}")
    print(f"PRECISIÓN: {accuracy:.2f}%")
    print(f"Actualizadas: {updated}")
    print(f"Errores: {errors}")
    print("\n----- RENDIMIENTO POR ACTIVO -----")

    by_asset = {}

    for row in rows:
        asset = row.get("asset", "UNKNOWN")
        result = row.get("result", "").upper()

        if asset not in by_asset:
            by_asset[asset] = {"WIN": 0, "LOSS": 0}

        if result in ("WIN", "LOSS"):
            by_asset[asset][result] += 1

    for asset, stats in sorted(by_asset.items()):
        wins_asset = stats["WIN"]
        losses_asset = stats["LOSS"]
        total_asset = wins_asset + losses_asset

        accuracy_asset = (
            wins_asset / total_asset * 100
            if total_asset else 0
        )

        print(
            f"{asset}: {wins_asset} WIN | "
            f"{losses_asset} LOSS | "
            f"{accuracy_asset:.1f}% "
            f"({total_asset} evaluadas)"
        )

        if total_asset < 20:
            print("  Muestra insuficiente para evaluar ventaja.")

if __name__ == "__main__":
    asyncio.run(evaluate())
