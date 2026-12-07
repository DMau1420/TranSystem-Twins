"""
simulador_vehiculos.py
----------------------
Simulador de detecciones vehiculares por geocerca y clasificación SICT.
Publica cada evento vía MQTT al tópico configurado (por defecto 'transystem/datos_gemelo_digital').

Se inicia automáticamente en background junto con la API FastAPI (lifespan),
o puede ejecutarse de forma independiente:
    uv run python simulador_vehiculos.py
"""

import asyncio
import json
import logging
import os
from datetime import datetime
from random import choice, randint, sample
from time import sleep

import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)

BROKER_HOST = os.getenv("MQTT_BROKER_HOST", "localhost")
BROKER_PORT = int(os.getenv("MQTT_BROKER_PORT", "1883"))
TOPIC = os.getenv("MQTT_TOPIC", "transystem/datos_gemelo_digital")
CLIENT_ID = f"simulador_vehiculos_publisher_{os.getpid()}"

geocerca01 = {"id": "GEO001", "tipo": "INTERSECCION", "frontera": ["F01", "F02", "F03", "F04"]}
geocerca02 = {"id": "GEO002", "tipo": "UN_SENTIDO", "frontera": ["F05"]}
lista_sict = ["T3S3", "T3S2R4", "T3S2", "C3", "C2", "B3", "B2", "A"]


def _preparar_inicio_evento(cont: int) -> tuple[dict, int]:
    fr = choice([geocerca01, geocerca02])
    dt = datetime.now()
    id_date = dt.strftime("%Y%m%d_%H%M%S")

    id_sensor = "SEN001"
    id_registro = f"{id_sensor}_{id_date}_{cont:04d}"
    id_geocerca = fr["id"]
    tipo_geocerca = fr["tipo"]
    clasificacion_sict = choice(lista_sict)
    fecha_inicio = dt.strftime("%Y-%m-%d %H:%M:%S")

    if len(fr["frontera"]) >= 2:
        frontera_entrada, frontera_salida = sample(fr["frontera"], 2)
    else:
        frontera_entrada = fr["frontera"][0]
        frontera_salida = fr["frontera"][0]

    duracion = randint(2, 180)
    parcial = {
        "id_registro": id_registro,
        "id_sensor": id_sensor,
        "id_geocerca": id_geocerca,
        "tipo_geocerca": tipo_geocerca,
        "clasificacion_sict": clasificacion_sict,
        "fecha_hora_inicio": fecha_inicio,
        "frontera_entrada": frontera_entrada,
        "frontera_salida": frontera_salida,
        "duracion_segundos": duracion,
    }
    return parcial, duracion


def _finalizar_evento(parcial: dict) -> dict:
    return {
        **parcial,
        "fecha_hora_fin": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _formatear_evento(evento: dict) -> str:
    return (
        f"{evento['id_registro']} | {evento['id_sensor']} | {evento['id_geocerca']} | "
        f"{evento['tipo_geocerca']} | {evento['clasificacion_sict']} | {evento['fecha_hora_inicio']} | "
        f"{evento['fecha_hora_fin']} | {evento['frontera_entrada']} | {evento['frontera_salida']} | "
        f"{evento['duracion_segundos']}"
    )


async def iniciar_simulador_async() -> None:
    """Inicia el publicador MQTT en background sin bloquear el event loop de FastAPI."""
    client = mqtt.Client(
        client_id=f"{CLIENT_ID}_bg",
        protocol=mqtt.MQTTv5,
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
    )
    client.connect_async(BROKER_HOST, BROKER_PORT, keepalive=60)
    client.loop_start()
    logger.info("Simulador MQTT iniciado hacia %s:%d (tópico: %s)", BROKER_HOST, BROKER_PORT, TOPIC)

    cont = 0
    try:
        while True:
            cont += 1
            parcial, duracion = _preparar_inicio_evento(cont)
            await asyncio.sleep(duracion)
            evento = _finalizar_evento(parcial)
            client.publish(TOPIC, json.dumps(evento), qos=1)
            logger.info("Evento simulado publicado: %s", _formatear_evento(evento))
    except asyncio.CancelledError:
        logger.info("Simulador MQTT detenido.")
        raise
    finally:
        client.loop_stop()
        client.disconnect()


def ejecutar_simulador() -> None:
    """Ejecución síncrona standalone por consola."""
    client = mqtt.Client(
        client_id=CLIENT_ID,
        protocol=mqtt.MQTTv5,
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
    )
    reintento = 0
    while True:
        try:
            client.connect(BROKER_HOST, BROKER_PORT, keepalive=60)
            break
        except (ConnectionRefusedError, OSError):
            espera = min(2**reintento, 30)
            print(f"Broker MQTT no disponible en {BROKER_HOST}:{BROKER_PORT}. Reintentando en {espera}s...")
            reintento += 1
            sleep(espera)

    client.loop_start()
    print(f"Conectado a MQTT {BROKER_HOST}:{BROKER_PORT} | Publicando en '{TOPIC}'")
    cont = 0
    try:
        while True:
            cont += 1
            parcial, duracion = _preparar_inicio_evento(cont)
            sleep(duracion)
            evento = _finalizar_evento(parcial)
            info = client.publish(TOPIC, json.dumps(evento), qos=1)
            info.wait_for_publish()
            print(_formatear_evento(evento))
    except KeyboardInterrupt:
        print("Simulador detenido manualmente.")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    ejecutar_simulador()
