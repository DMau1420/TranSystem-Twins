import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.database import Base, engine
from migrations.run_migrations import run_migrations
from routers import r_auth, r_escenarios, r_gemelo, r_proyectos, r_resultados, r_simulacion
from services.gemelo_service import (
    asegurar_broker_local,
    detener_broker_local,
    detener_gemelo_background,
    iniciar_gemelo_background,
)
from simulador_vehiculos import iniciar_simulador_async

Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Ciclo de vida de la API:
    - Startup:
      1. Aplica migraciones SQL pendientes (`backend/migrations/`).
      2. Levanta un broker Mosquitto local si `localhost:1883` no está activo.
      3. Inicia el suscriptor MQTT (`gemelo_service`) en background.
      4. Opcionalmente inicia el simulador MQTT si `ENABLE_MQTT_SIMULATOR=true`.
    - Shutdown: detiene el simulador, el suscriptor MQTT y el broker hijo local.
    """
    run_migrations()
    broker_proc = asegurar_broker_local()
    gemelo_client = iniciar_gemelo_background()

    simulador_task = None
    if os.getenv("ENABLE_MQTT_SIMULATOR", "false").lower() in ("1", "true", "yes"):
        simulador_task = asyncio.create_task(iniciar_simulador_async())

    yield

    if simulador_task is not None:
        simulador_task.cancel()
        try:
            await simulador_task
        except asyncio.CancelledError:
            pass

    detener_gemelo_background(gemelo_client)
    detener_broker_local(broker_proc)


app = FastAPI(title="TranSystem Twins API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(r_auth.router)
app.include_router(r_proyectos.router)
app.include_router(r_escenarios.router)
app.include_router(r_resultados.router)
app.include_router(r_simulacion.router)
app.include_router(r_gemelo.router)


@app.get("/")
def app_status():
    return {"status": "Ok"}
