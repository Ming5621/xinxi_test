"""Isolated licensing API. Does not import or modify the exam application."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


def b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode()


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class NewLicense(BaseModel):
    customer: str = Field(min_length=1, max_length=100)
    note: str = Field(default='', max_length=500)
    count: int = Field(default=1, ge=1, le=100)
    max_devices: int = Field(default=1, ge=1, le=100)


class LicenseState(BaseModel):
    enabled: bool


class Activation(BaseModel):
    serial: str = Field(min_length=1, max_length=100)
    device_id: str = Field(pattern=r'^[a-fA-F0-9]{64}$')
    device_name: str = Field(default='', max_length=100)


def create_app(data_dir=None, secure_cookie=None):
    root = Path(data_dir or os.getenv('LICENSE_DATA_DIR', Path(__file__).parent / 'data'))
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    secure_cookie = secure_cookie if secure_cookie is not None else os.getenv('LICENSE_SECURE_COOKIE', '1') == '1'
    cookie_path = os.getenv('LICENSE_COOKIE_PATH', '/')

    @contextmanager
    def db():
        connection = sqlite3.connect(root / 'licenses.db', timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    with db() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''
        CREATE TABLE IF NOT EXISTS admins(username TEXT PRIMARY KEY, salt TEXT NOT NULL, hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, csrf TEXT NOT NULL, username TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS licenses(id TEXT PRIMARY KEY, code_hash TEXT UNIQUE NOT NULL, hint TEXT NOT NULL, customer TEXT NOT NULL, note TEXT NOT NULL, max_devices INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY, license_id TEXT NOT NULL REFERENCES licenses(id), fingerprint TEXT NOT NULL, name TEXT NOT NULL, created INTEGER NOT NULL, last_seen INTEGER NOT NULL, UNIQUE(license_id,fingerprint));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, action TEXT NOT NULL, license_id TEXT, detail TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS limits(bucket TEXT PRIMARY KEY, count INTEGER NOT NULL, until INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS devices_license ON devices(license_id);
        ''')

    # Key provisioning is explicit: accidental deletion must never silently rotate the signing key.
    private_path = root / 'signing-key.pem'
    key = serialization.load_pem_private_key(private_path.read_bytes(), password=None) if private_path.exists() else None
    if key is not None and not isinstance(key, Ed25519PrivateKey):
        raise RuntimeError('Expected an Ed25519 signing key')

    app = FastAPI(title='考试系统授权中心', docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db = db

    @app.middleware('http')
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    def audit(c, action, license_id=None, detail=''):
        c.execute('INSERT INTO events(at,action,license_id,detail) VALUES(?,?,?,?)', (int(time.time()), action, license_id, detail))

    def limit(bucket, maximum, seconds):
        now = int(time.time())
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('DELETE FROM limits WHERE until <= ?', (now,))
            c.execute('INSERT INTO limits VALUES(?,1,?) ON CONFLICT(bucket) DO UPDATE SET count=count+1', (bucket, now + seconds))
            row = c.execute('SELECT count,until FROM limits WHERE bucket=?', (bucket,)).fetchone()
        if row['count'] > maximum:
            raise HTTPException(429, '请求过于频繁，请稍后再试', headers={'Retry-After': str(max(1, row['until'] - now))})

    def peer(request):
        return request.client.host if request.client else 'unknown'

    def admin(request: Request):
        token = request.cookies.get('exam_license_session', '')
        with db() as c:
            row = c.execute('SELECT * FROM sessions WHERE token=? AND expires>?', (digest(token), int(time.time()))).fetchone()
        if not row:
            raise HTTPException(401, '请先登录管理后台')
        if request.method not in ('GET', 'HEAD'):
            if not hmac.compare_digest(request.headers.get('X-CSRF-Token', ''), row['csrf']):
                raise HTTPException(403, '页面验证已失效，请刷新后重试')
        return dict(row)

    @app.get('/api/health')
    def health():
        with db() as c:
            ready = bool(c.execute('SELECT 1 FROM admins LIMIT 1').fetchone()) and key is not None
        return {'status': 'ok' if ready else 'setup_required'}

    @app.post('/api/admin/login')
    def login(body: Login, request: Request, response: Response):
        if request.headers.get('X-Requested-With') != 'ExamLicenseAdmin':
            raise HTTPException(403, '请使用管理页面登录')
        limit('login:' + peer(request), 10, 300)
        with db() as c:
            row = c.execute('SELECT * FROM admins WHERE username=?', (body.username,)).fetchone()
            salt = row['salt'] if row else '0' * 32
            calculated = password_hash(body.password, salt)
            if not row or not hmac.compare_digest(calculated, row['hash']):
                audit(c, 'login_failed', detail='管理员登录失败')
                failure = True
            else:
                failure = False
                token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                now = int(time.time())
                c.execute('DELETE FROM sessions WHERE expires<=?', (now,))
                c.execute('INSERT INTO sessions VALUES(?,?,?,?)', (digest(token), csrf, row['username'], now + 8 * 3600))
                audit(c, 'login', detail=row['username'])
        if failure:
            raise HTTPException(401, '用户名或密码错误')
        response.set_cookie('exam_license_session', token, max_age=8 * 3600, httponly=True, secure=secure_cookie, samesite='strict', path=cookie_path)
        return {'username': body.username, 'csrf': csrf}

    @app.get('/api/admin/session')
    def session(user=Depends(admin)):
        return {'username': user['username'], 'csrf': user['csrf']}

    @app.post('/api/admin/logout')
    def logout(response: Response, user=Depends(admin)):
        with db() as c:
            c.execute('DELETE FROM sessions WHERE token=?', (user['token'],))
        response.delete_cookie('exam_license_session', path=cookie_path)
        return {'ok': True}

    @app.get('/api/admin/overview')
    def overview(user=Depends(admin)):
        with db() as c:
            total, enabled = c.execute('SELECT count(*),coalesce(sum(enabled),0) FROM licenses').fetchone()
            devices = c.execute('SELECT count(*) FROM devices').fetchone()[0]
            activated = c.execute('SELECT count(DISTINCT license_id) FROM devices').fetchone()[0]
            return {'total': total, 'enabled': enabled, 'devices': devices, 'unused': total - activated}

    @app.get('/api/admin/licenses')
    def licenses(q: str = '', page: int = 1, user=Depends(admin)):
        page = max(1, page)
        q = '%' + q[:100] + '%'
        with db() as c:
            where = 'WHERE customer LIKE ? OR hint LIKE ? OR note LIKE ?'
            total = c.execute('SELECT count(*) FROM licenses ' + where, (q, q, q)).fetchone()[0]
            rows = c.execute('SELECT id,hint,customer,note,max_devices,enabled,created,(SELECT count(*) FROM devices WHERE license_id=licenses.id) AS used FROM licenses ' + where + ' ORDER BY created DESC,rowid DESC LIMIT 20 OFFSET ?', (q, q, q, (page - 1) * 20)).fetchall()
        return {'items': [dict(row) for row in rows], 'total': total, 'page': page}

    @app.post('/api/admin/licenses')
    def create_license(body: NewLicense, user=Depends(admin)):
        customer = body.customer.strip()
        if not customer:
            raise HTTPException(422, '请填写授权单位')
        issued = []
        with db() as c:
            for _ in range(body.count):
                raw = secrets.token_hex(16).upper()
                code = 'EXAM-' + '-'.join(raw[i:i+4] for i in range(0, 32, 4))
                license_id = secrets.token_hex(12)
                c.execute('INSERT INTO licenses VALUES(?,?,?,?,?,?,1,?)', (license_id, digest(code), 'EXAM-••••-' + raw[-8:], customer, body.note.strip(), body.max_devices, int(time.time())))
                audit(c, 'license_created', license_id, customer)
                issued.append({'id': license_id, 'serial': code})
        return {'items': issued}

    @app.patch('/api/admin/licenses/{license_id}')
    def change_state(license_id: str, body: LicenseState, user=Depends(admin)):
        with db() as c:
            if not c.execute('UPDATE licenses SET enabled=? WHERE id=?', (int(body.enabled), license_id)).rowcount:
                raise HTTPException(404, '授权不存在')
            audit(c, 'license_enabled' if body.enabled else 'license_disabled', license_id, user['username'])
        return {'ok': True}

    @app.get('/api/admin/licenses/{license_id}/devices')
    def list_devices(license_id: str, user=Depends(admin)):
        with db() as c:
            rows = c.execute('SELECT id,name,created,last_seen,substr(fingerprint,1,12) AS fingerprint FROM devices WHERE license_id=? ORDER BY created DESC', (license_id,)).fetchall()
        return {'items': [dict(row) for row in rows]}

    @app.delete('/api/admin/devices/{device_id}')
    def unbind(device_id: str, user=Depends(admin)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute('SELECT * FROM devices WHERE id=?', (device_id,)).fetchone()
            if not row:
                raise HTTPException(404, '设备不存在')
            c.execute('DELETE FROM devices WHERE id=?', (device_id,))
            audit(c, 'device_unbound', row['license_id'], row['name'] or row['fingerprint'][:12])
        return {'ok': True}

    @app.get('/api/admin/events')
    def events(page: int = 1, user=Depends(admin)):
        page = max(1, page)
        with db() as c:
            total = c.execute('SELECT count(*) FROM events').fetchone()[0]
            rows = c.execute('SELECT e.*,l.customer,l.hint FROM events e LEFT JOIN licenses l ON l.id=e.license_id ORDER BY e.id DESC LIMIT 30 OFFSET ?', ((page-1)*30,)).fetchall()
        return {'items': [dict(row) for row in rows], 'total': total, 'page': page}

    @app.get('/api/v1/public-key')
    def public_key():
        if key is None:
            raise HTTPException(503, '授权服务尚未初始化')
        return {'algorithm': 'Ed25519', 'public_key': b64(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))}

    @app.post('/api/v1/activate')
    def activate(body: Activation, request: Request):
        if key is None:
            raise HTTPException(503, '授权服务尚未初始化')
        limit('activate:' + peer(request), 30, 300)
        serial = body.serial.strip().upper()
        fingerprint = body.device_id.lower()
        now = int(time.time())
        error = None
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            license_row = c.execute('SELECT * FROM licenses WHERE code_hash=?', (digest(serial),)).fetchone()
            if not license_row or not license_row['enabled']:
                audit(c, 'activation_failed', license_row['id'] if license_row else None, '序列码无效或已停用')
                error = (403, '序列码无效或已停用')
            else:
                license_id = license_row['id']
                device = c.execute('SELECT * FROM devices WHERE license_id=? AND fingerprint=?', (license_id, fingerprint)).fetchone()
                used = c.execute('SELECT count(*) FROM devices WHERE license_id=?', (license_id,)).fetchone()[0]
                if not device and used >= license_row['max_devices']:
                    audit(c, 'activation_failed', license_id, '设备名额已满')
                    error = (409, '该序列码的设备名额已满，请联系授权管理员')
                else:
                    if device:
                        device_id, issued_at = device['id'], device['created']
                        c.execute('UPDATE devices SET last_seen=?,name=? WHERE id=?', (now, body.device_name, device_id))
                    else:
                        device_id, issued_at = secrets.token_hex(12), now
                        c.execute('INSERT INTO devices VALUES(?,?,?,?,?,?)', (device_id, license_id, fingerprint, body.device_name, now, now))
                    payload = {'version': 1, 'product': 'exam-system', 'license_id': license_id, 'activation_id': device_id, 'customer': license_row['customer'], 'device_id': fingerprint, 'issued_at': issued_at, 'expires_at': None}
                    encoded = b64(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode())
                    signature = b64(key.sign(encoded.encode('ascii')))
                    audit(c, 'activation_restored' if device else 'activation_success', license_id, body.device_name or fingerprint[:12])
        if error:
            raise HTTPException(*error)
        return {'algorithm': 'Ed25519', 'payload': encoded, 'signature': signature}

    static = Path(__file__).parent / 'static'
    app.mount('/static', StaticFiles(directory=static), name='static')

    @app.get('/')
    def index():
        return FileResponse(static / 'index.html')

    return app
