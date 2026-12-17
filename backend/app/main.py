import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from app.core.config import settings
from app.db.database import init_db
from app.api.routes_chat import router as chat_router
from app.api.routes_ingest import router as ingest_router
from app.api.routes_config import router as config_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize DB, pgvector extension, and vector/FTS indexes on startup
    print("[INIT] Initializing PostgreSQL connection, pgvector & HNSW/FTS indexes...")
    try:
        await init_db()
        print("[OK] Database & indexes initialized successfully.")
    except Exception as e:
        print(f"[WARN] Warning during database init: {e}")
    yield


app = FastAPI(
    title="CodeRAG Studio API",
    version="2.5.0",
    description="Codebase & Documentation RAG System with PostgreSQL + pgvector HNSW & GIN FTS",
    lifespan=lifespan
)

# CORS (explicit origins instead of wildcard + credentials)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include Routers
app.include_router(chat_router)
app.include_router(ingest_router)
app.include_router(config_router)

# Mount built Vite frontend bundle
frontend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend"))
dist_dir = os.path.join(frontend_dir, "dist")

if os.path.exists(os.path.join(dist_dir, "assets")):
    app.mount("/assets", StaticFiles(directory=os.path.join(dist_dir, "assets")), name="assets")


@app.get("/")
async def serve_index():
    dist_index = os.path.join(dist_dir, "index.html")
    target_index = dist_index if os.path.exists(dist_index) else os.path.join(frontend_dir, "index.html")
    return FileResponse(target_index)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.APP_HOST, port=settings.APP_PORT, reload=settings.DEBUG)
