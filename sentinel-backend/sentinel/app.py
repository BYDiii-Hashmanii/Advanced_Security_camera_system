import os
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from .api import accounts, alerts, cameras, intercom, operations, passkeys, people, surveillance
from .database import Base, SessionLocal, engine
from .monitor import monitors
from .security import current_account, require_admin
from .shared import AVATAR_DIR


@asynccontextmanager
async def lifespan(app: FastAPI):
    AVATAR_DIR.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(engine)
    monitors.start_registered()
    try:
        yield
    finally:
        monitors.stop_all()
        engine.dispose()


app = FastAPI(title='Intelligent Sentinel', lifespan=lifespan, docs_url=None, redoc_url=None)
logger = logging.getLogger(__name__)


@app.exception_handler(RequestValidationError)
async def request_validation_error(request: Request, error: RequestValidationError):
    details = [
        {'loc': issue['loc'], 'type': issue['type'], 'msg': issue['msg']}
        for issue in error.errors()
    ]
    return JSONResponse({'detail': details}, status_code=422)


@app.exception_handler(OperationalError)
async def database_unavailable(request: Request, error: OperationalError):
    logger.warning('PostgreSQL operation failed for %s %s (%s)', request.method, request.url.path, type(error.orig).__name__)
    return JSONResponse({'detail': 'The local database is unavailable. Try again when PostgreSQL is running.'}, status_code=503)


@app.middleware('http')
async def verify_request_origin(request: Request, call_next):
    origin = request.headers.get('origin')
    expected = str(request.base_url).rstrip('/')
    dev_origins = {'http://localhost:4200', 'http://127.0.0.1:4200'}
    if request.method not in {'GET', 'HEAD', 'OPTIONS'} and origin and origin not in {expected, *dev_origins}:
        return JSONResponse({'detail': 'Request origin is not allowed.'}, status_code=403)
    return await call_next(request)


@app.get('/api/health')
def health():
    with SessionLocal() as db:
        db.execute(text('SELECT 1'))
    return {'status': 'ok', 'database': 'postgresql'}


app.include_router(accounts.router)
app.include_router(passkeys.router)
app.include_router(people.router, dependencies=[Depends(require_admin)])
app.include_router(cameras.router, dependencies=[Depends(require_admin)])
app.include_router(alerts.router)
app.include_router(operations.router)
app.include_router(surveillance.router)
app.include_router(intercom.router)
AVATAR_DIR.mkdir(parents=True, exist_ok=True)


@app.get('/avatars/{filename}')
def avatar(filename: str, account=Depends(current_account)):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    import re

    if not re.fullmatch(r'(?:account-)?[a-f0-9]{32}\.jpg', filename):
        raise HTTPException(404)
    if account.role != 'admin' and filename != f'account-{account.id}.jpg':
        raise HTTPException(404)
    path = AVATAR_DIR / filename
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type='image/jpeg', headers={'Cache-Control': 'private, no-store'})


default_ui = Path(__file__).resolve().parents[2] / 'intelligent-sentinel' / 'dist' / 'intelligent-sentinel' / 'browser'
ui = Path(os.getenv('SENTINEL_FRONTEND_DIR', str(default_ui)))
if (ui / 'index.html').is_file():
    app.mount('/', StaticFiles(directory=ui, html=True), name='console')
