"""
Servidor WebSocket del motor de SUMO

Flujo típico:
    patch_infraestructura / patch_semaforo (opcionales, acumulan en un borrador por escenario_id)
    -> simular  (con "escenario" completo, o con "escenario_id" de un borrador)
    -> get_resultado (por escenario_id)
"""
import asyncio
import copy
import json
from pathlib import Path

import websockets

from sumo_tools import cargar_herramientas_sumo
from gestion_reportes import cargar_resultado
from main import obtener_red_base, simular_escenario
from data_generators import conversor_net_to_geojson
from scenario_builder import EscenarioSinCambios
from utils import carpeta_proyecto

DEMANDA_GENERICA = {"demanda_vehicular": 100, "porcentaje_pesados": 0, "duracion_segundos": 3600}

PROYECTO = {
    "id": 3,
    "nombre": "Interseccion Av. Insurgentes",
    "geometria": {
        "id": "b3e33657-6c14-4c60-aeca-0fee5b22ca4a",
        "geoJson": {
            "type": "Feature", "properties": {},
            "geometry": {"type": "Polygon", "coordinates": [[
                [-99.182682, 19.448788], [-99.18045, 19.456395], [-99.175816, 19.471448],
                [-99.188347, 19.469505], [-99.190407, 19.460442], [-99.182682, 19.448788]]]},
        },
    },
    "netxml_base_url": None,
    "geojson_url": None,
    "osm_file_url": None,
}

RED_BASE = None
HERRAMIENTAS = None
BORRADORES = {}                 # escenario_id -> {"modificaciones_edges": [...], "modificaciones_semaforos": [...]}
LOCK_SIM = asyncio.Lock()       # traci es global por proceso: una simulación a la vez


# =====================================================================
# Utilidades
# =====================================================================
def _enviar(ws, obj):
    return ws.send(json.dumps(obj, default=str))


def _borrador(req):
    """Borrador del escenario al que apunta el request. Sin escenario_id usa uno por omisión."""
    clave = str(req.get("escenario_id", "borrador"))
    return BORRADORES.setdefault(clave, {"modificaciones_edges": [], "modificaciones_semaforos": []})


def _buscar_geojson(carpeta):
    for patron in ("*.geojson", "*.json"):
        for ruta in sorted(Path(carpeta).glob(patron)):
            return ruta
    return None


def _preparar_red_base():
    """Bloqueante (se llama con to_thread). Reutiliza la red base y asegura que exista su GeoJSON."""
    red = obtener_red_base(PROYECTO, HERRAMIENTAS)
    carpeta = carpeta_proyecto(PROYECTO["id"])
    if not red.get("geojson_url"):
        existente = _buscar_geojson(carpeta)
        red["geojson_url"] = existente or conversor_net_to_geojson(red["netxml_base_url"], carpeta)
    PROYECTO["netxml_base_url"] = red["netxml_base_url"]
    PROYECTO["geojson_url"] = red["geojson_url"]
    PROYECTO["osm_file_url"] = red.get("osm_file_url")
    return red


async def _asegurar_red():
    global RED_BASE
    if RED_BASE is None:
        RED_BASE = await asyncio.to_thread(_preparar_red_base)
    return RED_BASE


def _armar_escenario(req):
    """Escenario completo del request, o el borrador + demanda genérica. Siempre una copia."""
    if isinstance(req.get("escenario"), dict):
        esc = copy.deepcopy(req["escenario"])
    else:
        b = copy.deepcopy(_borrador(req))
        esc = {**DEMANDA_GENERICA, **b,
               "id": req.get("escenario_id"), "nombre": req.get("nombre") or f"Escenario {req.get('escenario_id')}"}
    if esc.get("id") is None:
        raise ValueError("El escenario necesita un 'id' propio (o manda 'escenario_id')")
    try:
        esc["id"] = int(esc["id"])
    except (TypeError, ValueError):
        raise ValueError(f"El id del escenario debe ser numérico: {esc['id']!r}")
    esc["proyecto_id"] = PROYECTO["id"]
    esc.setdefault("modificaciones_edges", [])
    esc.setdefault("modificaciones_semaforos", [])
    return esc


# =====================================================================
# Acciones
# =====================================================================
async def _get_red(ws, req):
    await _asegurar_red()
    with open(PROYECTO["geojson_url"], "r", encoding="utf-8") as f:
        await _enviar(ws, {"action": "red_response", "data": json.load(f)})


async def _patch_infraestructura(ws, req):
    edge_id = req.get("edge_id")
    if not edge_id:
        raise ValueError("Falta 'edge_id'")
    datos = req.get("datos", {})
    mods = _borrador(req)["modificaciones_edges"]
    mods[:] = [m for m in mods if m["edge_id"] != edge_id]
    mods.append({"edge_id": edge_id, "carriles": datos.get("carriles"),
                 "velocidad_max": datos.get("velocidad_max")})
    await _enviar(ws, {"action": "infra_response", "ok": True, "edge_id": edge_id})


async def _patch_semaforo(ws, req):
    tls_id = req.get("tls_id")
    if not tls_id:
        raise ValueError("Falta 'tls_id'")
    fases = []
    for i, fase in enumerate(req.get("datos", {}).get("fases", [])):
        if not isinstance(fase, dict) or "indice" not in fase:
            raise ValueError(f"La fase #{i} no trae 'indice'")
        fases.append({"indice": fase["indice"], "duracion": fase.get("duracion"), "estado": fase.get("estado")})
    mods = _borrador(req)["modificaciones_semaforos"]
    mods[:] = [m for m in mods if m["tls_id"] != tls_id]
    mods.append({"tls_id": tls_id, "fases": fases})
    await _enviar(ws, {"action": "semaforo_response", "ok": True, "tls_id": tls_id})


async def _simular(ws, req):
    escenario = _armar_escenario(req)
    red = await _asegurar_red()
    semilla = req.get("semilla")           # None = usa la semilla por omisión de main.py

    try:
        async with LOCK_SIM:
            indicadores = await asyncio.to_thread(simular_escenario, escenario, red, HERRAMIENTAS, semilla)
    except EscenarioSinCambios as e:
        await _enviar(ws, {"error": str(e), "status": 422, "rechazados": e.reporte["rechazados"]})
        return

    if indicadores is None:
        await _enviar(ws, {"error": "La simulación no produjo resultados", "status": 500})
        return
    await _enviar(ws, {"action": "simular_response", "escenario_id": escenario["id"], "data": indicadores})


async def _get_resultado(ws, req):
    eid = req.get("escenario_id")
    if eid is None:
        raise ValueError("Falta 'escenario_id'")
    try:
        guardado = cargar_resultado(PROYECTO["id"], int(eid))
    except FileNotFoundError as e:
        await _enviar(ws, {"error": str(e), "status": 404})
        return
    await _enviar(ws, {"action": "resultado_response", "escenario_id": int(eid),
                       "data": guardado["indicadores"]})


ACCIONES = {
    "get_red": _get_red,
    "patch_infraestructura": _patch_infraestructura,
    "patch_semaforo": _patch_semaforo,
    "simular": _simular,
    "get_resultado": _get_resultado,
}


async def handler(websocket):
    async for message in websocket:
        try:
            req = json.loads(message)
            accion = ACCIONES.get(req.get("action"))
            if accion is None:
                await _enviar(websocket, {"error": "Unknown action"})
                continue
            await accion(websocket, req)
        except Exception as e:
            print(f"Error en '{message[:80]}': {e!r}")
            await _enviar(websocket, {"error": str(e)})


async def main():
    global HERRAMIENTAS, RED_BASE
    print("Cargando herramientas de SUMO...")
    HERRAMIENTAS = cargar_herramientas_sumo()
    try:
        RED_BASE = await asyncio.to_thread(_preparar_red_base)   # que get_red responda desde el inicio
    except Exception as e:
        print(f"No se pudo preparar la red base al inicio ({e}); se reintentará al primer uso.")

    print("Servidor WebSocket iniciado en ws://0.0.0.0:8000")
    async with websockets.serve(handler, "0.0.0.0", 8000):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())