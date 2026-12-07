from fastapi import APIRouter, Depends, Query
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
