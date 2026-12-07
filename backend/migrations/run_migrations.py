"""
Ejecutor ligero de migraciones SQL para PostgreSQL/PostGIS.
Aplica en orden alfabético todos los archivos `.sql` de `backend/migrations/`
registrando cada versión aplicada en la tabla `schema_migrations`.

Uso manual:
    cd backend && uv run python migrations/run_migrations.py
"""

import logging
import sys
from pathlib import Path

from sqlalchemy import text

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core.database import engine  # noqa: E402

logger = logging.getLogger(__name__)
MIGRATIONS_DIR = Path(__file__).resolve().parent


def run_migrations() -> list[str]:
    applied_now: list[str] = []
    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version VARCHAR(255) PRIMARY KEY,
                    applied_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
        )
        rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
        already_applied = {r[0] for r in rows}

        raw_conn = conn.connection
        for sql_file in sql_files:
            version = sql_file.name
            if version in already_applied:
                continue

            sql_script = sql_file.read_text(encoding="utf-8").strip()
            if sql_script:
                with raw_conn.cursor() as cur:
                    cur.execute(sql_script)

            conn.execute(
                text("INSERT INTO schema_migrations (version) VALUES (:version)"),
                {"version": version},
            )
            applied_now.append(version)
            logger.info("Migración aplicada: %s", version)

    return applied_now


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [MIGRATIONS] %(levelname)s - %(message)s")
    nuevas = run_migrations()
    if nuevas:
        print(f"Migraciones aplicadas ({len(nuevas)}): {', '.join(nuevas)}")
    else:
        print("Base de datos al día; no hay migraciones pendientes.")
