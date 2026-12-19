
"""Kalshi V2 evaluator. Keeps legacy history and reports V2 separately."""
import asyncio
import csv
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = "https://external-api.kalshi.com/trade-api/v2"
FILE = Path("signals_history.csv")


async def main():
    if not FILE.exists():
        print("No existe historial")
        return

    with FILE.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = list(reader.fieldnames or [])
        rows = list(reader)

    if not rows:
        print("Historial vacío")
        return

    for column in ("result", "evaluated_at", "version"):
        if column not in fields:
            fields.append(column)

    updated = errors = 0

    async with httpx.AsyncClient(timeout=20) as client:
        for row in rows:
            if row.get("result", "").upper() != "PENDING":
                continue

            ticker = row.get("ticker", "").strip()
            direction = row.get("direction", "").strip().lower()

            if not ticker or direction not in ("yes", "no"):
                errors += 1
                continue

            try:
                response = await client.get(f"{BASE}/markets/{ticker}")
                response.raise_for_status()
                payload = response.json()
                market = payload.get("market", payload)
                outcome = str(market.get("result", "")).lower()

                if outcome in ("yes", "no"):
                    row["result"] = (
                        "WIN" if direction == outcome else "LOSS"
                    )
                    row["evaluated_at"] = datetime.now(
                        timezone.utc
                    ).isoformat()
                    updated += 1

            except Exception as exc:
                errors += 1
                print(f"{ticker}: {exc}")

            await asyncio.sleep(0.2)

    with FILE.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f, fieldnames=fields, extrasaction="ignore"
        )
        writer.writeheader()
        writer.writerows(rows)

    def report(label, selected):
        wins = sum(r.get("result", "").upper() == "WIN" for r in selected)
        losses = sum(r.get("result", "").upper() == "LOSS" for r in selected)
        pending = sum(r.get("result", "").upper() == "PENDING" for r in selected)
        settled = wins + losses

        print(f"\n{label}")
        print(f"WIN={wins} LOSS={losses} PENDING={pending}")
        print(
            f"Hit rate={wins / settled * 100:.1f}%"
            if settled else "Sin resultados resueltos"
        )

    report("HISTORIAL COMPLETO", rows)

    v2_rows = [
        r for r in rows
        if r.get("version", "").strip().upper() == "V2"
    ]
    report("SOLO KALSHI V2", v2_rows)

    print(f"\nActualizadas={updated} Errores={errors}")
    print(
        "El hit rate no equivale a rentabilidad: "
        "no incluye precio de entrada, comisiones ni slippage."
    )


if __name__ == "__main__":
    asyncio.run(main())

