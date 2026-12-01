from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .auth import auth_signing_key, migrate_student_passwords
from .database import Base, engine
from .license_check import LicenseGate
from .paths import get_static_dir
from .routers import auth, classes, exams, export_data, import_data, license, presence, stats, typing, users

Base.metadata.create_all(bind=engine)
migrate_student_passwords(engine)
auth_signing_key()

app = FastAPI(title="微机教室考试系统", version="1.2.17")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(LicenseGate)

app.include_router(license.router)
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(classes.router)
app.include_router(presence.router)
app.include_router(export_data.router)
app.include_router(exams.router)
app.include_router(stats.router)
app.include_router(import_data.router)
app.include_router(typing.router)

STATIC_DIR = get_static_dir()


@app.get("/api/health")
def health():
    return {"status": "ok", "message": "考试系统运行中"}


if STATIC_DIR.exists():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        static_root = STATIC_DIR.resolve()
        file_path = (static_root / full_path).resolve()
        if not file_path.is_relative_to(static_root):
            raise HTTPException(status_code=404, detail="文件不存在")
        if file_path.is_file():
            return FileResponse(file_path)
        return FileResponse(STATIC_DIR / "index.html")
