from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from core.database import get_db
from schemas.sc_gemelo import DatoGemeloResponse
from services.gemelo_service import GemeloService

router = APIRouter(prefix="/gemelo-digital", tags=["Gemelo Digital"])


@router.get(
    "/",
    response_model=list[DatoGemeloResponse],
    summary="Visualizar registros recibidos por el gemelo digital",
)
def listar_datos_gemelo(
    id_sensor: str | None = Query(None, description="Filtrar por ID de sensor"),
    id_geocerca: str | None = Query(None, description="Filtrar por ID de geocerca"),
    limit: int = Query(100, ge=1, le=1000, description="Máximo de registros a devolver"),
    offset: int = Query(0, ge=0, description="Desplazamiento para paginación"),
    db: Session = Depends(get_db),
):
    return GemeloService.obtener_datos(
        db=db,
        id_sensor=id_sensor,
        id_geocerca=id_geocerca,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/exportar-csv",
    summary="Descargar histórico del gemelo digital en formato CSV",
)
def exportar_datos_gemelo_csv(
    id_sensor: str | None = Query(None, description="Filtrar por ID de sensor"),
    id_geocerca: str | None = Query(None, description="Filtrar por ID de geocerca"),
    db: Session = Depends(get_db),
):
    csv_data = GemeloService.exportar_csv(
        db=db,
        id_sensor=id_sensor,
        id_geocerca=id_geocerca,
    )
    return StreamingResponse(
        iter([csv_data]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=datos_gemelo_digital.csv"},
    )


@router.post(
    "/importar-csv",
    summary="Importar histórico del gemelo digital desde un archivo CSV",
)
async def importar_datos_gemelo_csv(
    file: UploadFile = File(..., description="Archivo CSV con registros de datos_gemelo_digital"),
    db: Session = Depends(get_db),
):
    contenido = await file.read()
    return GemeloService.importar_csv(db=db, contenido=contenido)
