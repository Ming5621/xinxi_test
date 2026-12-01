"""教师机本地授权。

云端用私钥签发，这里只内置公钥。授权文件绑定本机设备标识，复制到别的电脑无法通过验签后的标识核对。
未打包的开发环境可设置 EXAM_LICENSE_SKIP=1 跳过检查；打包后的程序忽略该变量。
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .paths import get_data_dir, is_frozen

PRODUCT = "exam-system"
PAYLOAD_VERSION = 1
PUBLIC_KEY_B64 = "uzpAWgT5i3lVs7IiKGZ4T5bo_De612OYUCc-29fAkrs"
ACTIVATE_URL = "https://139.129.20.212/exam-license/api/v1/activate"
LICENSE_FILENAME = "license.json"
MAX_LICENSE_BYTES = 16384
_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
_NIL_IDS = {
    "00000000-0000-0000-0000-000000000000",
    "ffffffff-ffff-ffff-ffff-ffffffffffff",
}
_GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_SERIAL_RE = re.compile(r"^EXAM(?:-[0-9A-F]{4}){8}$")
_OPEN_API = {
    ("GET", "/api/health"),
    ("GET", "/api/license/status"),
    ("POST", "/api/license/activate"),
}
_LICENSE_MESSAGE = "系统未激活，请联系教师在教师机上完成激活"
_cached_device_id: str | None = None


class LicenseError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class IdentityError(LicenseError):
    def __init__(self, message: str):
        super().__init__(message, 400)


@dataclass(frozen=True)
class LicenseState:
    activated: bool
    customer: str | None = None
    reason: str | None = None


def license_path():
    return get_data_dir() / LICENSE_FILENAME


def license_bypassed() -> bool:
    if is_frozen():
        return False
    return os.environ.get("EXAM_LICENSE_SKIP") == "1"


def is_loopback(host: str) -> bool:
    return host in _LOOPBACK_HOSTS


def b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def b64decode(value: str) -> bytes:
    if not isinstance(value, str) or not value or any(ch.isspace() for ch in value):
        raise LicenseError("授权文件无效")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except Exception as exc:
        raise LicenseError("授权文件无效") from exc


def normalize_machine_guid(value: str) -> str:
    text = value.strip().strip("{}").lower()
    if not _GUID_RE.fullmatch(text) or text in _NIL_IDS:
        raise IdentityError("无法读取系统标识，请联系技术支持")
    return text


def format_smbios_uuid(raw: bytes) -> str:
    """SMBIOS Type 1 UUID。前三个字段按规范从小端还原，结果与网卡、IP 无关。"""
    if len(raw) != 16:
        raise IdentityError("无法读取主板标识，请联系技术支持")
    ordered = raw[0:4][::-1] + raw[4:6][::-1] + raw[6:8][::-1] + raw[8:]
    text = ordered.hex()
    uuid = f"{text[0:8]}-{text[8:12]}-{text[12:16]}-{text[16:20]}-{text[20:32]}"
    if uuid in _NIL_IDS:
        raise IdentityError("主板标识无效，无法绑定这台电脑，请联系技术支持")
    return uuid


def smbios_system_uuid(raw: bytes) -> str:
    if len(raw) < 8:
        raise IdentityError("无法读取主板标识，请联系技术支持")
    table_len = int.from_bytes(raw[4:8], "little")
    table = raw[8:8 + table_len]
    index = 0
    while index + 4 <= len(table):
        entry_type = table[index]
        entry_len = table[index + 1]
        if entry_len < 4 or index + entry_len > len(table):
            break
        if entry_type == 1 and entry_len >= 24:
            return format_smbios_uuid(table[index + 8:index + 24])
        cursor = index + entry_len
        while cursor + 1 < len(table) and not (table[cursor] == 0 and table[cursor + 1] == 0):
            cursor += 1
        if cursor + 1 >= len(table):
            break
        index = cursor + 2
        if entry_type == 127:
            break
    raise IdentityError("无法读取主板标识，请联系技术支持")


def make_device_id(machine_guid: str, smbios_uuid: str) -> str:
    guid = normalize_machine_guid(machine_guid)
    uuid = normalize_machine_guid(smbios_uuid)
    material = f"v1|machineguid|{guid}|smbios|{uuid}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def clear_device_id_cache() -> None:
    global _cached_device_id
    _cached_device_id = None


def read_machine_guid() -> str:
    if sys.platform != "win32":
        raise IdentityError("无法读取系统标识，请联系技术支持")
    import winreg

    access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, access) as key:
            value, _ = winreg.QueryValueEx(key, "MachineGuid")
    except OSError as exc:
        raise IdentityError("无法读取系统标识，请联系技术支持") from exc
    return normalize_machine_guid(str(value))


def read_smbios_uuid() -> str:
    if sys.platform != "win32":
        raise IdentityError("无法读取主板标识，请联系技术支持")
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_table = kernel.GetSystemFirmwareTable
    get_table.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD]
    get_table.restype = wintypes.DWORD
    provider = 0x52534D42  # 'RSMB'
    size = get_table(provider, 0, None, 0)
    if not size:
        raise IdentityError("无法读取主板标识，请联系技术支持")
    buffer = ctypes.create_string_buffer(size)
    written = get_table(provider, 0, buffer, size)
    if not written:
        raise IdentityError("无法读取主板标识，请联系技术支持")
    return smbios_system_uuid(buffer.raw[:written])


def current_device_id() -> str:
    global _cached_device_id
    if _cached_device_id is None:
        _cached_device_id = make_device_id(read_machine_guid(), read_smbios_uuid())
    return _cached_device_id


def normalize_serial(value: str) -> str:
    compact = re.sub(r"[\s-]", "", value.strip().upper())
    body = compact[4:] if compact.startswith("EXAM") else compact
    if re.fullmatch(r"[0-9A-F]{32}", body):
        groups = "-".join(body[index:index + 4] for index in range(0, 32, 4))
        return f"EXAM-{groups}"
    return re.sub(r"\s+", "", value.strip().upper())


def clean_device_name(value: str) -> str:
    text = "".join(ch for ch in value.strip() if ch.isprintable())[:100]
    if text:
        return text
    host = "".join(ch for ch in socket.gethostname().strip() if ch.isprintable())[:100]
    return host or "教师机"


def _public_key() -> Ed25519PublicKey:
    raw = b64decode(PUBLIC_KEY_B64)
    if len(raw) != 32:
        raise LicenseError("授权文件无效")
    return Ed25519PublicKey.from_public_bytes(raw)


def verify_document(document: dict, device_id: str) -> dict:
    if not isinstance(document, dict) or document.get("algorithm") != "Ed25519":
        raise LicenseError("授权文件无效")
    payload = document.get("payload")
    signature = document.get("signature")
    if not isinstance(payload, str) or not isinstance(signature, str):
        raise LicenseError("授权文件无效")
    try:
        signed = payload.encode("ascii")
    except UnicodeEncodeError as exc:
        raise LicenseError("授权文件无效") from exc
    try:
        _public_key().verify(b64decode(signature), signed)
    except (InvalidSignature, LicenseError) as exc:
        raise LicenseError("授权文件无效") from exc
    try:
        decoded = json.loads(b64decode(payload))
    except Exception as exc:
        raise LicenseError("授权文件无效") from exc
    if not isinstance(decoded, dict):
        raise LicenseError("授权文件无效")
    if decoded.get("product") != PRODUCT or decoded.get("version") != PAYLOAD_VERSION:
        raise LicenseError("授权文件无效")
    if "expires_at" not in decoded:
        raise LicenseError("授权文件无效")
    expires_at = decoded.get("expires_at")
    if expires_at is not None and (not isinstance(expires_at, int) or expires_at < _now()):
        raise LicenseError("授权已过期")
    if decoded.get("device_id") != device_id:
        raise LicenseError("授权与这台电脑不匹配")
    return decoded


def _now() -> int:
    import time
    return int(time.time())


def _display_customer(payload: dict) -> str | None:
    customer = payload.get("customer")
    if not isinstance(customer, str):
        return None
    text = "".join(ch for ch in customer if ch.isprintable()).strip()[:100]
    return text or None


def evaluate() -> LicenseState:
    path = license_path()
    if not path.is_file():
        return LicenseState(False, reason="系统尚未激活")
    try:
        raw = path.read_bytes()
        if not raw or len(raw) > MAX_LICENSE_BYTES:
            return LicenseState(False, reason="授权文件无效")
        document = json.loads(raw.decode("utf-8"))
        payload = verify_document(document, current_device_id())
    except IdentityError as exc:
        return LicenseState(False, reason=exc.message)
    except LicenseError as exc:
        return LicenseState(False, reason=exc.message)
    except Exception:
        return LicenseState(False, reason="授权文件无效")
    return LicenseState(True, customer=_display_customer(payload))


def is_activated() -> bool:
    if license_bypassed():
        return True
    return evaluate().activated


def status_for(local: bool) -> dict:
    if license_bypassed():
        return {"activated": True, "local": local, "customer": None}
    state = evaluate()
    body = {
        "activated": state.activated,
        "local": local,
        "customer": state.customer if state.activated else None,
    }
    if local and not state.activated and state.reason:
        body["reason"] = state.reason
    return body


def save_license(document: dict) -> None:
    path = license_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps({
        "algorithm": document["algorithm"],
        "payload": document["payload"],
        "signature": document["signature"],
    }, ensure_ascii=False, separators=(",", ":"))
    # Separate temporary files let concurrent activations finish independently.
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix="license-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class _RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise LicenseError("授权服务器响应异常", 502)


def _cloud_message(status: int, raw: bytes) -> str:
    detail = ""
    try:
        parsed = json.loads(raw.decode("utf-8"))
        if isinstance(parsed, dict) and isinstance(parsed.get("detail"), str):
            detail = parsed["detail"].strip()
    except Exception:
        detail = ""
    if detail and len(detail) <= 200 and "<" not in detail:
        return detail
    return {
        403: "序列码无效或已停用",
        409: "该序列码的设备名额已满，请联系授权管理员",
        429: "请求过于频繁，请稍后再试",
        503: "授权服务暂时不可用，请稍后重试",
    }.get(status, "激活失败，请稍后重试")


def _client_status(status: int) -> int:
    if status in {403, 409, 429, 503}:
        return status
    return 502


def fetch_signed_license(serial: str, device_id: str, device_name: str) -> dict:
    body = json.dumps(
        {"serial": serial, "device_id": device_id, "device_name": device_name},
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        ACTIVATE_URL,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectRedirect())
    try:
        with opener.open(request, timeout=15) as response:
            raw = response.read(MAX_LICENSE_BYTES + 1)
    except LicenseError:
        raise
    except urllib.error.HTTPError as exc:
        raw = exc.read(MAX_LICENSE_BYTES + 1)
        raise LicenseError(_cloud_message(exc.code, raw[:MAX_LICENSE_BYTES]), _client_status(exc.code)) from exc
    except urllib.error.URLError as exc:
        if isinstance(getattr(exc, "reason", None), ssl.SSLError):
            raise LicenseError("无法验证授权服务器证书，激活已取消", 502) from exc
        raise LicenseError("无法连接授权服务器，请确认教师机可以访问互联网后重试", 503) from exc
    except TimeoutError as exc:
        raise LicenseError("无法连接授权服务器，请确认教师机可以访问互联网后重试", 503) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise LicenseError("与授权服务器的连接中断，请稍后重试", 503) from exc
    if len(raw) > MAX_LICENSE_BYTES:
        raise LicenseError("授权服务器响应异常", 502)
    try:
        document = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise LicenseError("授权服务器响应异常", 502) from exc
    if not isinstance(document, dict):
        raise LicenseError("授权服务器响应异常", 502)
    return document


def activate(serial: str, device_name: str = "") -> dict:
    normalized = normalize_serial(serial)
    if not _SERIAL_RE.fullmatch(normalized):
        raise LicenseError("序列码格式不正确")
    device_id = current_device_id()
    document = fetch_signed_license(normalized, device_id, clean_device_name(device_name))
    payload = verify_document(document, device_id)
    try:
        save_license(document)
    except OSError as exc:
        raise LicenseError("无法保存授权文件，请确认数据目录可写后重新激活", 500) from exc
    return {"activated": True, "customer": _display_customer(payload)}


class LicenseGate:
    """未激活时拒绝业务接口。健康检查继续放行，避免启动器把未激活当成启动失败。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET").upper()
        path = scope.get("path", "")
        if method == "OPTIONS" or not path.startswith("/api/") or (method, path) in _OPEN_API:
            await self.app(scope, receive, send)
            return
        if is_activated():
            await self.app(scope, receive, send)
            return
        from starlette.responses import JSONResponse

        response = JSONResponse(
            {"detail": {"code": "license_required", "message": _LICENSE_MESSAGE}},
            status_code=403,
        )
        await response(scope, receive, send)
