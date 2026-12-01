"""
gestion_reportes.py: guarda el resultado de cada escenario simulado y genera el reporte PDF a partir de ellos.

    guardar_escenario(...)   se llama al terminar una simulación: deja indicadores.json en la carpeta del escenario
    generar_reporte(...)     lee esos archivos y arma el PDF (1 escenario = ficha, 2 o más = comparación),
                            sin volver a correr SUMO

indicadores.json guarda cada dato UNA sola vez:
    semilla, generado   metadatos de la corrida
    escenario           el escenario tal como se simuló (id, nombre, duración, flujos, modificaciones...)
    indicadores         KPIs, flujos y semáforos
La configuración en texto para el PDF se genera al armar el reporte, a partir de "escenario".
"""

import json
from datetime import datetime
from pathlib import Path

from reporte import generar_reporte_pdf
from utils import carpeta_escenario, carpeta_proyecto

ARCHIVO = "indicadores.json"

# Poner la hora en los reportes
def _hora(segundos):
    """Segundos desde la medianoche -> 'HH:MM'."""
    s = int(segundos)
    return f"{s // 3600 % 24:02d}:{s % 3600 // 60:02d}"


def describir_configuracion(escenario, rechazados=None):

    "Líneas de texto con la configuración del escenario (para el reporte). Omite lo rechazado."""

    no_aplicados = {str(r.get("id")) for r in (rechazados or [])}

    lineas = []

    flujos = escenario.get("flujos")

    reloj = escenario.get("reloj_inicio_s") or 0     # hora real que corresponde al segundo 0

    if flujos:
        for f in flujos:

            if str(f.get("id")) in no_aplicados:
                continue

            porcentaje = f.get("porcentaje_pesados", escenario.get("porcentaje_pesados", 0))
            horario = ""
            if f.get("desde_s") is not None and f.get("hasta_s") is not None:
                horario = f", de {_hora(f['desde_s'] + reloj)} a {_hora(f['hasta_s'] + reloj)}"
            lineas.append(f"Flujo '{f.get('id', '?')}': de {f.get('origen')} a {f.get('destino')}, "
                        f"{f.get('vehiculos_por_hora', 0):g} veh/h ({porcentaje:g} % pesados){horario}.")

    elif escenario.get("demanda_vehicular") is not None:
        lineas.append(f"Demanda aleatoria de {escenario['demanda_vehicular']} veh/h ({escenario.get('porcentaje_pesados', 0):g} % pesados).")

    duracion = escenario.get("fin_demanda_s") or escenario.get("duracion_segundos")

    if duracion:
        lineas.append(f"Duración simulada: {duracion / 60:.0f} min.")

    for m in escenario.get("modificaciones_edges") or []:

        if str(m.get("edge_id")) in no_aplicados:
            continue

        donde = f"tramos {', '.join(m['tramos'])}" if m.get("tramos") else f"vía {m.get('edge_id')} (todos sus tramos)"

        cambios = []

        if m.get("carriles_extra"):
            cambios.append(f"{m['carriles_extra']:+d} carril(es)")

        elif m.get("carriles") is not None:
            cambios.append(f"{m['carriles']} carriles")

        if m.get("velocidad_max") is not None:
            cambios.append(f"velocidad máxima {m['velocidad_max']:g} km/h")

        lineas.append(f"Calle: {donde}: {', '.join(cambios) or 'sin cambios'}.")


    for m in escenario.get("modificaciones_semaforos") or []:

        if str(m.get("tls_id")) in no_aplicados:
            continue


        for fase in m.get("fases", []):

            cambio = []

            if fase.get("duracion") is not None:
                cambio.append(f"duración {fase['duracion']} s")

            if fase.get("estado") is not None:
                cambio.append(f"estado {fase['estado']}")

            lineas.append(f"Semáforo {m.get('tls_id')}: fase {fase.get('indice')}: {', '.join(cambio)}.")

    if not (escenario.get("modificaciones_edges") or escenario.get("modificaciones_semaforos")):

        lineas.append("Sin modificaciones: red base.")

    return lineas



def guardar_escenario(escenario, indicadores, semilla, carpeta):
    """Guarda escenario + indicadores en <carpeta>/indicadores.json. Regresa la ruta."""

    ruta = Path(carpeta) / ARCHIVO

    contenido = {
        "semilla": semilla,
        "generado": datetime.now().isoformat(timespec="seconds"),
        "escenario": escenario,
        "indicadores": indicadores,
    }

    ruta.write_text(json.dumps(contenido, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return ruta


def cargar_resultado(proyecto_id, escenario_id):
    ruta = Path(carpeta_escenario(proyecto_id, escenario_id)) / ARCHIVO
    if not ruta.exists():
        raise FileNotFoundError(f"El escenario {escenario_id} no tiene resultados guardados ({ruta}). Simúlalo primero.")
    return json.loads(ruta.read_text(encoding="utf-8"))


def generar_reporte(proyecto_id, ids, ruta_pdf=None, titulo=None, zona=None, id_base=None):
    """
    ids: lista de ids de escenario YA simulados.
    id_base: escenario contra el que se compara. Si no se da, es el primero de la lista.
    Regresa la ruta del PDF. Con un solo id genera la ficha del escenario.
    """
    ids = list(dict.fromkeys(int(i) for i in ids))

    if not ids:
        raise ValueError("Falta al menos un escenario para el reporte")

    if id_base is not None:
        id_base = int(id_base)
        if id_base not in ids:
            raise ValueError(f"El escenario base {id_base} no está entre los escenarios del reporte")
        ids = [id_base] + [i for i in ids if i != id_base]   # el base queda primero

    guardados = [cargar_resultado(proyecto_id, i) for i in ids]

    resultados, configuraciones = {}, {}

    for g in guardados:

        esc = g["escenario"]
        nombre = esc.get("nombre") or f"Escenario {esc.get('id')}"

        if nombre in resultados:                      # los nombres son las llaves: deben ser únicos
            nombre = f"{nombre} ({esc.get('id')})"

        resultados[nombre] = g["indicadores"]
        configuraciones[nombre] = describir_configuracion(esc, g["indicadores"].get("rechazados"))

    nombres = list(resultados)

    if ruta_pdf is None:

        if len(ids) == 1:
            ruta_pdf = Path(carpeta_escenario(proyecto_id, ids[0])) / "reporte.pdf"

        else:
            carpeta = Path(carpeta_proyecto(proyecto_id)) / "reportes"
            carpeta.mkdir(parents=True, exist_ok=True)
            ruta_pdf = carpeta / f"comparacion_{'_'.join(str(i) for i in ids)}.pdf"

    semillas = {g["semilla"] for g in guardados}

    return generar_reporte_pdf(
        resultados, nombres[0], ruta_pdf, titulo=titulo, configuraciones=configuraciones, zona=zona,
        semilla=semillas.pop() if len(semillas) == 1 else None,
        duracion_s=(guardados[0]["escenario"].get("fin_demanda_s") or guardados[0]["escenario"].get("duracion_segundos")))