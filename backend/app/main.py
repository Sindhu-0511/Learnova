import asyncio
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.ai.supervisor import get_ai_status_snapshot
from app.config import settings
from app.database import Base, SessionLocal, engine, ensure_postgres_migrations, ensure_sqlite_migrations
from app.routers import admin, auth, mock_tests, practice, resources, students, textbooks, uploads
from app.routers.admin import run_scheduled_resource_check
from app.services.auth import ensure_default_admin
from app.services.resource_importer import recover_stale_import_jobs

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

# Create all database tables on startup and apply safe SQLite/PostgreSQL migrations
Base.metadata.create_all(bind=engine)
ensure_sqlite_migrations()
ensure_postgres_migrations()


async def _periodic_resource_updater():
    first_run = True
    while True:
        if first_run and not settings.AUTO_FETCH_ON_STARTUP:
            first_run = False
            await asyncio.sleep(settings.AUTO_FETCH_INTERVAL_SECONDS)
            continue
        trigger = "startup" if first_run else "scheduled"
        first_run = False
        try:
            await run_scheduled_resource_check(trigger)
        except Exception as exc:
            logger.exception("Periodic resource updater (%s) failed: %s", trigger, exc)
        await asyncio.sleep(settings.AUTO_FETCH_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = SessionLocal()
    try:
        ensure_default_admin(db)
        recover_stale_import_jobs(db)
    finally:
        db.close()

    task = asyncio.create_task(_periodic_resource_updater())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(
    title=settings.APP_NAME,
    version="4.0.0",
    description="Learnova AI — Learn Smarter. Shine Brighter. Exclusive Tamil Nadu State Board (Samacheer Kalvi) learning & mock examination platform for 10th, 11th, and 12th standard students (English & Tamil mediums).",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(resources.router)
app.include_router(textbooks.router)
app.include_router(admin.router)
app.include_router(students.router)
app.include_router(practice.router)
app.include_router(mock_tests.router)
app.include_router(uploads.router)


@app.get("/api/health")
def health_check():
    return {
        "status": "ok",
        "allowed_standards": list(settings.ALLOWED_STANDARDS),
        "allowed_boards": list(settings.ALLOWED_BOARDS),
        "allowed_mediums": list(settings.ALLOWED_MEDIUMS),
        "database_backend": "sqlite" if settings.effective_database_url.startswith("sqlite") else "postgresql",
    }


@app.get("/api/ai/status")
def ai_status():
    return get_ai_status_snapshot()
