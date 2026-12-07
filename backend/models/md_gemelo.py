from sqlalchemy import Column, DateTime, Integer, String

from core.database import Base


class DatosGemeloDigital(Base):
    __tablename__ = "datos_gemelo_digital"

    id_registro = Column(String(100), primary_key=True)
    id_sensor = Column(String(50), nullable=False, index=True)
    id_geocerca = Column(String(50), nullable=False, index=True)
    tipo_geocerca = Column(String(50), nullable=False)
    clasificacion_sict = Column(String(20), nullable=False)
    fecha_hora_inicio = Column(DateTime(timezone=True), nullable=False, index=True)
    fecha_hora_fin = Column(DateTime(timezone=True), nullable=False)
    frontera_entrada = Column(String(20), nullable=False)
    frontera_salida = Column(String(20), nullable=False)
    duracion_segundos = Column(Integer, nullable=False)
