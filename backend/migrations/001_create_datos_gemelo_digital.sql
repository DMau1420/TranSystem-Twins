-- Migración 001: Creación de la tabla datos_gemelo_digital
CREATE TABLE IF NOT EXISTS datos_gemelo_digital (
    id_registro VARCHAR(100) PRIMARY KEY,
    id_sensor VARCHAR(50) NOT NULL,
    id_geocerca VARCHAR(50) NOT NULL,
    tipo_geocerca VARCHAR(50) NOT NULL,
    clasificacion_sict VARCHAR(20) NOT NULL,
    fecha_hora_inicio TIMESTAMP WITH TIME ZONE NOT NULL,
    fecha_hora_fin TIMESTAMP WITH TIME ZONE NOT NULL,
    frontera_entrada VARCHAR(20) NOT NULL,
    frontera_salida VARCHAR(20) NOT NULL,
    duracion_segundos INT NOT NULL
);

COMMENT ON TABLE datos_gemelo_digital IS 'Registros vehiculares capturados por sensores e ingeridos vía MQTT por el gemelo digital';
CREATE INDEX IF NOT EXISTS idx_datos_gemelo_sensor ON datos_gemelo_digital(id_sensor);
CREATE INDEX IF NOT EXISTS idx_datos_gemelo_geocerca ON datos_gemelo_digital(id_geocerca);
CREATE INDEX IF NOT EXISTS idx_datos_gemelo_inicio ON datos_gemelo_digital(fecha_hora_inicio);
