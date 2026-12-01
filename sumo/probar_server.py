import asyncio
import json
import websockets

async def probar():
    async with websockets.connect("ws://localhost:8000", ping_interval=None) as ws:
        with open("prueba_rechazos.json", encoding="utf-8") as f:
            esc = json.load(f)

        esc["id"] = 100
        esc["modificaciones_edges"] = [
            {"edge_id": "8640976#10", "carriles_extra": 1},
            {"edge_id": "NO_EXISTE_123", "carriles_extra": 1}
        ]
        esc["flujos"] = [
            {
                "id": "bueno",
                "origen": "8640976#9",
                "destino": "126678383#0",
                "vehiculos_por_hora": 800,
                "porcentaje_pesados": 10,
                "desde_s": 0,
                "hasta_s": 3600
            },
            {
                "id": "malo",
                "origen": "FALSO_1",
                "destino": "FALSO_2",
                "vehiculos_por_hora": 500,
                "porcentaje_pesados": 0,
                "desde_s": 0,
                "hasta_s": 3600
            }
        ]

        await ws.send(json.dumps({"action": "simular", "escenario": esc, "semilla": 41}))
        r = json.loads(await ws.recv())
        print(r.get("action"), r.get("error"), (r.get("data") or {}).get("rechazados"))

        await ws.send(json.dumps({"action": "get_resultado", "escenario_id": esc["id"]}))
        print(json.loads(await ws.recv()).get("action"))

asyncio.run(probar())
