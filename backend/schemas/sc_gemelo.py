from datetime import datetime

from pydantic import BaseModel, ConfigDict


class CreateDatoGemelo(BaseModel):
    id_registro: str
    id_sensor: str
    id_geocerca: str
    tipo_geocerca: str
    clasificacion_sict: str
    fecha_hora_inicio: datetime
    fecha_hora_fin: datetime
    frontera_entrada: str
    frontera_salida: str
    duracion_segundos: int


class DatoGemeloResponse(CreateDatoGemelo):
    model_config = ConfigDict(from_attributes=True)
