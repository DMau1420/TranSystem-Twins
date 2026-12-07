import csv
import io
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import paho.mqtt.client as mqtt
from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

# Permite ejecutar `python services/gemelo_service.py` desde backend/
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.database import Base, engine, session_local  # noqa: E402
from models.md_gemelo import DatosGemeloDigital  # noqa: E402
from schemas.sc_gemelo import CreateDatoGemelo  # noqa: E402

BROKER_HOST = os.getenv("MQTT_BROKER_HOST", "localhost")
BROKER_PORT = int(os.getenv("MQTT_BROKER_PORT", "1883"))
TOPIC = os.getenv("MQTT_TOPIC", "transystem/datos_gemelo_digital")
CLIENT_ID = f"gemelo_digital_subscriber_{os.getpid()}"

logger = logging.getLogger("uvicorn.error")


class GemeloService:
    @staticmethod
    def guardar_dato(db: Session, payload: dict) -> DatosGemeloDigital | None:
        dato_in = CreateDatoGemelo(**payload)
        registro = DatosGemeloDigital(**dato_in.model_dump())
        db.add(registro)
        try:
            db.commit()
            db.refresh(registro)
            return registro
        except IntegrityError:
            db.rollback()
            logger.warning("[GEMELO] Registro duplicado ignorado: %s", dato_in.id_registro)
            return None

    @staticmethod
    def obtener_datos(
        db: Session,
        id_sensor: str | None = None,
        id_geocerca: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[DatosGemeloDigital]:
        query = db.query(DatosGemeloDigital)
        if id_sensor:
            query = query.filter(DatosGemeloDigital.id_sensor == id_sensor)
        if id_geocerca:
            query = query.filter(DatosGemeloDigital.id_geocerca == id_geocerca)
        return (
            query.order_by(DatosGemeloDigital.fecha_hora_inicio.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

    @staticmethod
    def exportar_csv(
        db: Session,
        id_sensor: str | None = None,
        id_geocerca: str | None = None,
    ) -> str:
        query = db.query(DatosGemeloDigital)
        if id_sensor:
            query = query.filter(DatosGemeloDigital.id_sensor == id_sensor)
        if id_geocerca:
            query = query.filter(DatosGemeloDigital.id_geocerca == id_geocerca)
        registros = query.order_by(DatosGemeloDigital.fecha_hora_inicio.desc()).all()

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "id_registro",
            "id_sensor",
            "id_geocerca",
            "tipo_geocerca",
            "clasificacion_sict",
            "fecha_hora_inicio",
            "fecha_hora_fin",
            "frontera_entrada",
            "frontera_salida",
            "duracion_segundos",
        ])
        for r in registros:
            writer.writerow([
                r.id_registro,
                r.id_sensor,
                r.id_geocerca,
                r.tipo_geocerca,
                r.clasificacion_sict,
                r.fecha_hora_inicio.strftime("%Y-%m-%d %H:%M:%S") if r.fecha_hora_inicio else "",
                r.fecha_hora_fin.strftime("%Y-%m-%d %H:%M:%S") if r.fecha_hora_fin else "",
                r.frontera_entrada,
                r.frontera_salida,
                r.duracion_segundos,
            ])
        return output.getvalue()

    @staticmethod
    def importar_csv(db: Session, contenido: bytes) -> dict:
        try:
            texto = contenido.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="El archivo CSV debe estar codificado en UTF-8.",
            )

        reader = csv.DictReader(io.StringIO(texto))
        columnas_requeridas = {
            "id_registro",
            "id_sensor",
            "id_geocerca",
            "tipo_geocerca",
            "clasificacion_sict",
            "fecha_hora_inicio",
            "fecha_hora_fin",
            "frontera_entrada",
            "frontera_salida",
            "duracion_segundos",
        }
        if not reader.fieldnames:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="El archivo CSV está vacío o no tiene encabezados.",
            )

        encabezados = {col.strip() for col in reader.fieldnames if col}
        faltantes = sorted(columnas_requeridas - encabezados)
        if faltantes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Faltan columnas requeridas en el CSV: {', '.join(faltantes)}",
            )

        total_filas = 0
        validos: list[CreateDatoGemelo] = []
        errores: list[dict] = []
        vistos_en_csv: set[str] = set()
        duplicados = 0

        for idx, raw_row in enumerate(reader, start=2):
            total_filas += 1
            limpia = {
                k.strip(): (v.strip() if isinstance(v, str) else v)
                for k, v in raw_row.items()
                if k is not None
            }
            try:
                dato = CreateDatoGemelo(**limpia)
            except (ValidationError, ValueError, TypeError) as exc:
                errores.append({"fila": idx, "error": str(exc)})
                continue

            if dato.id_registro in vistos_en_csv:
                duplicados += 1
                continue
            vistos_en_csv.add(dato.id_registro)
            validos.append(dato)

        insertados = 0
        if validos:
            ids_candidatos = [d.id_registro for d in validos]
            existentes = {
                r[0]
                for r in db.query(DatosGemeloDigital.id_registro)
                .filter(DatosGemeloDigital.id_registro.in_(ids_candidatos))
                .all()
            }
            nuevos = []
            for d in validos:
                if d.id_registro in existentes:
                    duplicados += 1
                else:
                    nuevos.append(DatosGemeloDigital(**d.model_dump()))

            if nuevos:
                db.add_all(nuevos)
                db.commit()
                insertados = len(nuevos)

        return {
            "total_filas": total_filas,
            "insertados": insertados,
            "duplicados": duplicados,
            "errores": errores,
        }


def _broker_disponible(host: str, port: int, timeout: float = 0.3) -> bool:
    check_host = "127.0.0.1" if host in ("localhost", "0.0.0.0") else host
    try:
        with socket.create_connection((check_host, port), timeout=timeout):
            return True
    except OSError:
        return False


def asegurar_broker_local() -> subprocess.Popen | None:
    """
    Verifica si ya hay un broker MQTT escuchando en BROKER_HOST:BROKER_PORT.
    Si no lo hay y BROKER_HOST es local, intenta levantar `mosquitto` automáticamente.
    """
    if _broker_disponible(BROKER_HOST, BROKER_PORT):
        logger.info("[MQTT] Broker MQTT activo detectado en %s:%d", BROKER_HOST, BROKER_PORT)
        return None

    if BROKER_HOST not in ("localhost", "127.0.0.1", "0.0.0.0"):
        logger.warning(
            "[MQTT] Broker remoto %s:%d aún no disponible; el cliente reintentará en background.",
            BROKER_HOST,
            BROKER_PORT,
        )
        return None

    mosquitto_bin = shutil.which("mosquitto")
    if not mosquitto_bin:
        logger.warning(
            "[MQTT] No hay broker en %s:%d ni binario 'mosquitto' local. "
            "Levántalo con: docker compose up -d mosquitto",
            BROKER_HOST,
            BROKER_PORT,
        )
        return None

    conf_path = Path(tempfile.gettempdir()) / f"transystem_mosquitto_{BROKER_PORT}.conf"
    conf_path.write_text(f"listener {BROKER_PORT}\nallow_anonymous true\n", encoding="utf-8")

    proc = subprocess.Popen(
        [mosquitto_bin, "-c", str(conf_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    for _ in range(20):
        if _broker_disponible(BROKER_HOST, BROKER_PORT, timeout=0.2):
            logger.info(
                "[MQTT] Broker Mosquitto iniciado automáticamente en %s:%d (PID %d)",
                BROKER_HOST,
                BROKER_PORT,
                proc.pid,
            )
            return proc
        if proc.poll() is not None:
            break
        time.sleep(0.1)

    logger.warning("[MQTT] No se pudo iniciar Mosquitto local automáticamente en %s:%d", BROKER_HOST, BROKER_PORT)
    return None


def detener_broker_local(proc: subprocess.Popen | None) -> None:
    """Detiene el proceso Mosquitto hijo si fue iniciado por la API."""
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        logger.info("[MQTT] Broker Mosquitto local detenido.")


def on_connect(client: mqtt.Client, userdata, flags, reason_code, properties=None):
    """Callback al establecer conexión con el broker."""
    if reason_code == 0:
        logger.info("[GEMELO] Conectado a MQTT %s:%d | Suscrito a '%s'", BROKER_HOST, BROKER_PORT, TOPIC)
        client.subscribe(TOPIC, qos=1)
    else:
        logger.error("[GEMELO] Falló la conexión al broker MQTT. Código: %s", reason_code)


def on_message(client: mqtt.Client, userdata, msg: mqtt.MQTTMessage):
    """Callback al recibir un evento vehicular: valida y persiste en PostgreSQL."""
    db = session_local()
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
        if not isinstance(payload, dict):
            raise TypeError("El payload debe ser un objeto JSON")

        registro = GemeloService.guardar_dato(db, payload)
        if registro:
            logger.info(
                "[GEMELO] Guardado en BD: %s | %s | %s | %s | %ds",
                registro.id_registro,
                registro.id_sensor,
                registro.id_geocerca,
                registro.clasificacion_sict,
                registro.duracion_segundos,
            )
    except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as exc:
        logger.warning("[GEMELO] Mensaje inválido recibido: %s — Error: %s", msg.payload, exc)
    except Exception as exc:
        db.rollback()
        logger.error("[GEMELO] Error guardando mensaje MQTT en BD: %s", exc)
    finally:
        db.close()


def on_disconnect(client: mqtt.Client, userdata, flags, reason_code, properties=None):
    """Callback al desconectarse del broker."""
    if reason_code != 0:
        logger.warning("[GEMELO] Desconectado inesperadamente de MQTT (código: %s)", reason_code)


def _crear_cliente(client_id: str) -> mqtt.Client:
    client = mqtt.Client(
        client_id=client_id,
        protocol=mqtt.MQTTv5,
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
    )
    client.on_connect = on_connect
    client.on_message = on_message
    client.on_disconnect = on_disconnect
    return client


def iniciar_gemelo_background() -> mqtt.Client:
    """Arranca el suscriptor MQTT en un hilo de fondo sin bloquear FastAPI."""
    client = _crear_cliente(f"{CLIENT_ID}_bg")
    client.connect_async(BROKER_HOST, BROKER_PORT, keepalive=60)
    client.loop_start()
    return client


def detener_gemelo_background(client: mqtt.Client | None) -> None:
    """Detiene limpiamente el hilo del suscriptor MQTT."""
    if client is not None:
        client.loop_stop()
        client.disconnect()


def iniciar_gemelo():
    """Ejecución standalone bloqueante."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    Base.metadata.create_all(bind=engine)
    broker_proc = asegurar_broker_local()
    client = _crear_cliente(CLIENT_ID)
    logger.info("[GEMELO] Conectando al broker MQTT en %s:%d ...", BROKER_HOST, BROKER_PORT)
    client.connect(BROKER_HOST, BROKER_PORT, keepalive=60)

    try:
        client.loop_forever()
    except KeyboardInterrupt:
        logger.info("[GEMELO] Gemelo detenido manualmente.")
    finally:
        client.disconnect()
        detener_broker_local(broker_proc)


if __name__ == "__main__":
    iniciar_gemelo()
