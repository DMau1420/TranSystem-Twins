"""
server_verdadero.py: servidor WebSocket del motor SUMO.

El contrato (mensajes, formatos, horas, entrega del PDF y de las trayectorias) está en CONTRATO_WEBSOCKET.md.
Cada solicitud es un JSON {"action": "...", ...} y recibe UN JSON de respuesta (o un error).

Flujo típico:
    nuevo_escenario -> patch_infraestructura / patch_semaforo / patch_demanda -> simular
                    -> get_resultado / get_trayectorias / get_reporte_pdf
"""
import asyncio
import base64
import copy
import json
import traceback
from pathlib import Path

import websockets

from escenario_normalizar import normalizar_escenario
from gestion_reportes import ARCHIVO, cargar_resultado, generar_reporte
from main import obtener_red_base, simular_escenario
from sumo_tools import cargar_herramientas_sumo
from utils import DATA_DIR

PROYECTO = {
    "id": 3,
    "nombre": "Interseccion Av. Insurgentes",
    "geometria": {
        "id": "b3e33657-6c14-4c60-aeca-0fee5b22ca4a",
        "geoJson": {
            "type": "Feature",
            "properties": {},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[
                    [-99.182682, 19.448788],
                    [-99.18045, 19.456395],
                    [-99.175816, 19.471448],
                    [-99.188347, 19.469505],
                    [-99.190407, 19.460442],
                    [-99.182682, 19.448788],
                ]]
            },
        },
    },
    "netxml_base_url": None,
    "geojson_url": None,
    "osm_file_url": None,
}

# Demanda de un escenario nuevo (modo aleatorio) hasta que el cliente mande patch_demanda
DEMANDA_POR_OMISION = {"demanda_vehicular": 100, "porcentaje_pesados": 0, "duracion_segundos": 3600}

# Los únicos campos que patch_demanda puede escribir (ver escenario_normalizar.py)
CAMPOS_DEMANDA = ("demanda_vehicular", "porcentaje_pesados", "duracion_segundos", "reloj_inicio_s", "flujos")

MAX_ESCENARIOS_REPORTE = 5      # el PDF comparativo se aprieta con más columnas


def _escenario_nuevo(escenario_id, nombre):
    return {"id": escenario_id, "proyecto_id": PROYECTO["id"], "nombre": nombre,
            "modificaciones_edges": [], "modificaciones_semaforos": [], **DEMANDA_POR_OMISION}


ESCENARIO = _escenario_nuevo(12, "Situacion actual")      # el escenario que se está armando (borrador)
RED_BASE = None
HERRAMIENTAS = None
ULTIMO_ID = None                                          # id del último escenario simulado
SIMULACION = asyncio.Lock()                               # una simulación a la vez


class ErrorDeSolicitud(Exception):
    """Error que se responde al cliente con su código (400 formato, 404 no existe, 409 estado, 422 validación)."""

    def __init__(self, status, mensaje):
        super().__init__(mensaje)
        self.status = status
        self.mensaje = mensaje


# ---------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------
def _entero(valor, nombre):
    """Entero de la solicitud (acepta '21' como 21). Rechaza booleanos, decimales y texto."""
    if isinstance(valor, bool):
        raise ErrorDeSolicitud(400, f"{nombre} debe ser un entero")
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str) and valor.strip().isdigit():
        return int(valor)
    raise ErrorDeSolicitud(400, f"{nombre} debe ser un entero (llegó {valor!r})")


def _carpeta(escenario_id):
    """Carpeta del escenario SIN crearla (utils.carpeta_escenario la crea, y no queremos carpetas de ids inventados)."""
    return DATA_DIR / "proyectos" / str(PROYECTO["id"]) / "escenarios" / str(escenario_id)


def _exigir_simulados(ids):
    faltan = [i for i in ids if not (_carpeta(i) / ARCHIVO).exists()]
    if faltan:
        raise ErrorDeSolicitud(404, f"Estos escenarios no tienen resultados guardados: {faltan}. Simúlalos primero.")


def _leer_json(ruta):
    return json.loads(Path(ruta).read_text(encoding="utf-8"))


def _rechazar_constante(constante):
    raise ValueError(f"contiene {constante}, que no es JSON válido")


def _leer_trayectorias(ruta):
    """Lee trayectorias.json con un lector estricto: Infinity/NaN no son JSON y el JSON.parse del navegador falla."""
    try:
        return json.loads(Path(ruta).read_text(encoding="utf-8"), parse_constant=_rechazar_constante)
    except ValueError as e:
        raise ErrorDeSolicitud(500, f"trayectorias.json está dañado ({e}). Vuelve a simular el escenario.") from e


def _pdf_en_base64(ruta):
    return base64.b64encode(Path(ruta).read_bytes()).decode("ascii")


def _respuesta_resultado(accion, escenario_id, guardado):
    return {"action": accion, "escenario_id": escenario_id,
            "data": guardado["indicadores"],            # lo que se guarda en la base de datos
            "escenario": guardado["escenario"],         # el escenario NORMALIZADO (trae reloj_inicio_s, fin_demanda_s...)
            "semilla": guardado["semilla"], "generado": guardado["generado"]}


# ---------------------------------------------------------------------
# Acciones: cada una recibe la solicitud y regresa la respuesta (o lanza ErrorDeSolicitud)
# ---------------------------------------------------------------------
async def _get_red(req):
    if PROYECTO["geojson_url"] is None:
        raise ErrorDeSolicitud(409, "La zona todavía no está lista")
    red = await asyncio.to_thread(_leer_json, PROYECTO["geojson_url"])
    return {"action": "red_response", "data": red}


async def _nuevo_escenario(req):
    """Descarta el borrador (modificaciones y demanda) y empieza uno con otro id."""
    escenario_id = _entero(req.get("escenario_id"), "escenario_id")
    nombre = req.get("nombre") or f"Escenario {escenario_id}"
    ESCENARIO.clear()
    ESCENARIO.update(_escenario_nuevo(escenario_id, str(nombre)))
    return {"action": "nuevo_escenario_response", "ok": True, "escenario_id": escenario_id}


async def _patch_infraestructura(req):
    edge_id = req.get("edge_id")
    if not edge_id:
        raise ErrorDeSolicitud(400, "Falta edge_id")
    datos = req.get("datos", {})
    modificaciones = ESCENARIO["modificaciones_edges"]
    modificaciones[:] = [m for m in modificaciones if m["edge_id"] != edge_id]
    modificaciones.append({
        "edge_id": edge_id,
        "carriles": datos.get("carriles"),
        "velocidad_max": datos.get("velocidad_max"),
    })
    return {"action": "infra_response", "ok": True, "edge_id": edge_id}


async def _patch_semaforo(req):
    tls_id = req.get("tls_id")
    if not tls_id:
        raise ErrorDeSolicitud(400, "Falta tls_id")
    fases_normalizadas = []
    for fase in req.get("datos", {}).get("fases", []):
        if "indice" not in fase:
            raise ErrorDeSolicitud(422, "Cada fase necesita 'indice'")
        fases_normalizadas.append({
            "indice": fase["indice"],
            "duracion": fase.get("duracion"),
            "estado": fase.get("estado"),
        })
    modificaciones = ESCENARIO["modificaciones_semaforos"]
    modificaciones[:] = [m for m in modificaciones if m["tls_id"] != tls_id]
    modificaciones.append({"tls_id": tls_id, "fases": fases_normalizadas})
    return {"action": "semaforo_response", "ok": True, "tls_id": tls_id}


async def _patch_demanda(req):
    """
    REEMPLAZA la demanda del borrador. Los dos modos no se mezclan: lo que el cliente no manda se borra.
    Se valida con normalizar_escenario ahora, para que el error llegue de inmediato y no hasta 'simular'.
    """
    datos = req.get("datos")
    if not isinstance(datos, dict):
        raise ErrorDeSolicitud(400, "Falta 'datos' (un objeto)")
    sobran = [k for k in datos if k not in CAMPOS_DEMANDA]
    if sobran:
        raise ErrorDeSolicitud(422, f"Campos de demanda desconocidos: {sobran}. Válidos: {list(CAMPOS_DEMANDA)}")

    candidato = {k: v for k, v in ESCENARIO.items() if k not in CAMPOS_DEMANDA}
    candidato.update(datos)
    normalizado = normalizar_escenario(candidato)           # ValueError -> 422, y no se aplica nada

    ESCENARIO.clear()
    ESCENARIO.update(candidato)
    resumen = {k: normalizado.get(k) for k in ("modo", "reloj_inicio_s", "fin_demanda_s", "tope_s")}
    return {"action": "demanda_response", "ok": True, "escenario_id": ESCENARIO["id"], "resumen": resumen}


async def _simular(req):
    global ULTIMO_ID
    if RED_BASE is None:
        raise ErrorDeSolicitud(409, "La zona todavía no está lista")
    semilla = req.get("semilla")
    if semilla is not None:
        semilla = _entero(semilla, "semilla")
    if SIMULACION.locked():
        raise ErrorDeSolicitud(409, "Ya hay una simulación en curso")

    async with SIMULACION:
        escenario = copy.deepcopy(ESCENARIO)       # el borrador puede cambiar mientras simula
        indicadores = await asyncio.to_thread(simular_escenario, escenario, RED_BASE, HERRAMIENTAS, semilla)
        if indicadores is None:
            raise ErrorDeSolicitud(500, "La simulación no produjo resultados")
        guardado = await asyncio.to_thread(cargar_resultado, PROYECTO["id"], escenario["id"])

    ULTIMO_ID = escenario["id"]
    return _respuesta_resultado("simular_response", escenario["id"], guardado)


async def _get_resultado(req):
    escenario_id = req.get("escenario_id", ULTIMO_ID)
    if escenario_id is None:
        raise ErrorDeSolicitud(404, "Todavía no se ha corrido ninguna simulación")
    escenario_id = _entero(escenario_id, "escenario_id")
    _exigir_simulados([escenario_id])
    guardado = await asyncio.to_thread(cargar_resultado, PROYECTO["id"], escenario_id)
    return _respuesta_resultado("resultado_response", escenario_id, guardado)


async def _get_trayectorias(req):
    escenario_id = _entero(req.get("escenario_id"), "escenario_id")
    _exigir_simulados([escenario_id])
    ruta = _carpeta(escenario_id) / "trayectorias.json"
    if not ruta.exists():
        raise ErrorDeSolicitud(404, "Este escenario no generó trayectorias (¿no entró ningún vehículo?)")
    trayectorias = await asyncio.to_thread(_leer_trayectorias, ruta)
    guardado = await asyncio.to_thread(cargar_resultado, PROYECTO["id"], escenario_id)
    return {"action": "trayectorias_response", "escenario_id": escenario_id,
            "reloj_inicio_s": guardado["escenario"].get("reloj_inicio_s"),   # hora real del segundo 0 (None si no hay)
            "data": trayectorias}


async def _get_reporte_pdf(req):
    ids = req.get("escenario_ids")
    if not isinstance(ids, list) or not ids:
        raise ErrorDeSolicitud(400, "Falta escenario_ids (una lista con al menos un id)")
    ids = list(dict.fromkeys(_entero(i, "escenario_ids") for i in ids))
    if len(ids) > MAX_ESCENARIOS_REPORTE:
        raise ErrorDeSolicitud(422, f"Un reporte admite como máximo {MAX_ESCENARIOS_REPORTE} escenarios")
    id_base = _entero(req["id_base"], "id_base") if req.get("id_base") is not None else ids[0]
    if id_base not in ids:
        raise ErrorDeSolicitud(422, f"id_base ({id_base}) no está en escenario_ids")
    _exigir_simulados(ids)

    ruta = await asyncio.to_thread(generar_reporte, PROYECTO["id"], ids, zona=PROYECTO["nombre"], id_base=id_base)
    contenido = await asyncio.to_thread(_pdf_en_base64, ruta)
    return {"action": "reporte_pdf_response", "escenario_ids": ids, "id_base": id_base,
            "nombre_archivo": Path(ruta).name, "contenido_base64": contenido}


ACCIONES = {
    "get_red": _get_red,
    "nuevo_escenario": _nuevo_escenario,
    "patch_infraestructura": _patch_infraestructura,
    "patch_semaforo": _patch_semaforo,
    "patch_demanda": _patch_demanda,
    "simular": _simular,
    "get_resultado": _get_resultado,
    "get_trayectorias": _get_trayectorias,
    "get_reporte_pdf": _get_reporte_pdf,
}


# ---------------------------------------------------------------------
# Servidor
# ---------------------------------------------------------------------
def _error(accion, status, mensaje):
    return {"error": mensaje, "status": status, "accion": accion}


async def _atender(message):
    """Una solicitud -> una respuesta (dict). Nunca lanza: todo error se convierte en {"error", "status", "accion"}."""
    accion = None
    try:
        req = json.loads(message)
        if not isinstance(req, dict):
            raise ErrorDeSolicitud(400, "El mensaje debe ser un objeto JSON")
        accion = req.get("action")
        funcion = ACCIONES.get(accion)
        if funcion is None:
            raise ErrorDeSolicitud(400, f"Acción desconocida: {accion!r}")
        return await funcion(req)
    except ErrorDeSolicitud as e:
        return _error(accion, e.status, e.mensaje)
    except json.JSONDecodeError as e:                 # va antes que ValueError: es una subclase
        return _error(accion, 400, f"JSON inválido: {e}")
    except ValueError as e:                           # validaciones de normalizar_escenario, de los flujos, etc.
        return _error(accion, 422, str(e))
    except Exception as e:
        traceback.print_exc()
        return _error(accion, 500, str(e))


async def handler(websocket):
    async for message in websocket:
        respuesta = await _atender(message)
        try:
            texto = json.dumps(respuesta, allow_nan=False)    # NaN/Infinity no son JSON: mejor un error claro
        except ValueError:
            texto = json.dumps(_error(respuesta.get("action"), 500, "La respuesta contiene NaN o Infinity"))
        await websocket.send(texto)


async def main():
    global HERRAMIENTAS, RED_BASE
    print("Cargando herramientas de SUMO...")
    HERRAMIENTAS = cargar_herramientas_sumo()

    print("Preparando la red base del proyecto (se reutiliza si ya existe)...")
    RED_BASE = await asyncio.to_thread(obtener_red_base, PROYECTO, HERRAMIENTAS)
    PROYECTO["netxml_base_url"] = RED_BASE["netxml_base_url"]
    PROYECTO["geojson_url"] = RED_BASE["geojson_url"]
    PROYECTO["osm_file_url"] = RED_BASE["osm_file_url"]

    print("Servidor WebSocket iniciado en ws://0.0.0.0:8000")
    async with websockets.serve(handler, "0.0.0.0", 8000):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())