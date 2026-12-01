"""教师机授权：验签、设备绑定、本机激活和业务接口拦截。不访问云端。"""
import base64
import hashlib
import http.client
import io
import json
import os
import ssl
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))
_test_dir = tempfile.TemporaryDirectory(prefix="exam-license-client-")
os.environ.pop("EXAM_LICENSE_SKIP", None)
os.environ["EXAM_SYSTEM_DATA_DIR"] = _test_dir.name
os.environ["EXAM_SYSTEM_BUNDLE_DIR"] = _test_dir.name

from fastapi.testclient import TestClient
from app.license_check import IdentityError, LicenseError
from app import license_check
from app.main import app

GUID = "00112233-4455-6677-8899-aabbccddeeff"
OTHER_GUID = "11223344-5566-7788-99aa-bbccddeeff00"
SERIAL = "EXAM-0123-4567-89AB-CDEF-0123-4567-89AB-CDEF"
DEVICE = "ab" * 32


def sign_like_server(private, payload):
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).rstrip(b"=").decode()
    signature = base64.urlsafe_b64encode(private.sign(encoded.encode("ascii"))).rstrip(b"=").decode()
    return {"algorithm": "Ed25519", "payload": encoded, "signature": signature}


def payload_for(device_id, **overrides):
    body = {
        "activation_id": "act",
        "customer": "第一中学",
        "device_id": device_id,
        "expires_at": None,
        "issued_at": 1,
        "license_id": "lic",
        "product": "exam-system",
        "version": 1,
    }
    body.update(overrides)
    return body


def client_as(host):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            scope = dict(scope)
            scope["client"] = (host, 50000)
        await app(scope, receive, send)
    return TestClient(wrapped)


def firmware(uuid_bytes, prefix=b""):
    formatted = bytearray(24)
    formatted[0] = 1
    formatted[1] = 24
    formatted[8:24] = uuid_bytes
    entry = prefix + bytes(formatted) + b"\x00\x00"
    return bytes([0, 3, 6, 0]) + len(entry).to_bytes(4, "little") + entry


class LicenseClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.private = Ed25519PrivateKey.generate()
        raw = cls.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        cls.original_key = license_check.PUBLIC_KEY_B64
        license_check.PUBLIC_KEY_B64 = license_check.b64encode(raw)
        cls.remote = TestClient(app)
        cls.local = client_as("127.0.0.1")
        cls.lan = client_as("10.0.0.8")

    @classmethod
    def tearDownClass(cls):
        license_check.PUBLIC_KEY_B64 = cls.original_key
        cls.remote.close()
        cls.local.close()
        cls.lan.close()

    def setUp(self):
        os.environ.pop("EXAM_LICENSE_SKIP", None)
        license_check.clear_device_id_cache()
        path = license_check.license_path()
        if path.exists():
            path.unlink()
        temporary = path.with_suffix(".json.tmp")
        if temporary.exists():
            temporary.unlink()

    def sign(self, device_id=DEVICE, **overrides):
        return sign_like_server(self.private, payload_for(device_id, **overrides))

    def test_published_public_key_is_embedded(self):
        self.assertEqual(self.original_key, "uzpAWgT5i3lVs7IiKGZ4T5bo_De612OYUCc-29fAkrs")
        self.assertEqual(len(license_check.b64decode(self.original_key)), 32)
        published = ROOT / "license_server" / "public-key.json"
        if published.is_file():
            self.assertEqual(json.loads(published.read_text(encoding="utf-8"))["public_key"], self.original_key)

    def test_device_id_uses_only_stable_identifiers(self):
        first = license_check.make_device_id(GUID.upper(), OTHER_GUID)
        second = license_check.make_device_id("{" + GUID + "}", OTHER_GUID.upper())
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertNotEqual(first, license_check.make_device_id(OTHER_GUID, GUID))
        material = f"v1|machineguid|{GUID}|smbios|{OTHER_GUID}"
        self.assertEqual(first, hashlib.sha256(material.encode()).hexdigest())
        with self.assertRaises(IdentityError):
            license_check.make_device_id("00000000-0000-0000-0000-000000000000", OTHER_GUID)

    def test_smbios_uuid_survives_a_preceding_structure(self):
        raw = bytes.fromhex("33221100554477668899AABBCCDDEEFF")
        prefix = bytes([0, 6, 0, 0, 0, 0]) + b"Vendor\x00\x00"
        self.assertEqual(
            license_check.smbios_system_uuid(firmware(raw, prefix)),
            "00112233-4455-6677-8899-aabbccddeeff",
        )
        with self.assertRaises(IdentityError):
            license_check.format_smbios_uuid(b"\x00" * 16)
        with self.assertRaises(IdentityError):
            license_check.format_smbios_uuid(b"\xff" * 16)

    def test_serial_accepts_grouped_or_pasted_text(self):
        pasted = "exam 0123 4567 89ab cdef 0123 4567 89ab cdef"
        compact = "0123456789abcdef0123456789abcdef"
        self.assertEqual(license_check.normalize_serial(pasted), SERIAL)
        self.assertEqual(license_check.normalize_serial(compact), SERIAL)
        self.assertEqual(license_check.normalize_serial("EXAM" + compact), SERIAL)
        self.assertFalse(license_check.normalize_serial("EXAM-1234").startswith("EXAM-1234-"))

    def test_health_stays_open_and_business_api_is_closed(self):
        health = self.remote.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json(), {"status": "ok", "message": "考试系统运行中"})
        blocked = self.remote.get("/api/auth/student-classes")
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json()["detail"]["code"], "license_required")
        status = self.local.get("/api/license/status")
        self.assertEqual(status.json()["activated"], False)
        self.assertEqual(status.json()["local"], True)
        self.assertEqual(status.json()["reason"], "系统尚未激活")
        remote_status = self.lan.get("/api/license/status")
        self.assertEqual(remote_status.json()["local"], False)
        self.assertNotIn("reason", remote_status.json())

    def test_activation_is_local_only_and_ignores_forwarded_headers(self):
        with mock.patch.object(license_check, "fetch_signed_license", side_effect=AssertionError("should not call cloud")):
            remote = self.lan.post(
                "/api/license/activate",
                json={"serial": SERIAL, "device_id": DEVICE},
                headers={"X-Forwarded-For": "127.0.0.1"},
            )
        self.assertEqual(remote.status_code, 403)
        self.assertEqual(remote.json()["detail"], "请在教师机本机浏览器中完成激活")
        self.assertFalse(license_check.license_path().exists())

    def test_bad_serial_does_not_contact_cloud(self):
        with mock.patch.object(license_check, "fetch_signed_license", side_effect=AssertionError("should not call cloud")):
            response = self.local.post("/api/license/activate", json={"serial": "EXAM-1234"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], "序列码格式不正确")

    def test_activate_binds_server_device_id_and_then_works_offline(self):
        document = self.sign()
        with mock.patch.object(license_check, "current_device_id", return_value=DEVICE):
            with mock.patch.object(license_check, "fetch_signed_license", return_value=document) as fetch:
                response = self.local.post("/api/license/activate", json={
                    "serial": "exam 0123 4567 89ab cdef 0123 4567 89ab cdef",
                    "device_name": "第一教室\n教师机",
                })
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["customer"], "第一中学")
            self.assertEqual(fetch.call_args.args, (SERIAL, DEVICE, "第一教室教师机"))
            path = license_check.license_path()
            if os.name != "nt":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(set(saved), {"algorithm", "payload", "signature"})
            self.assertEqual(self.local.get("/api/license/status").json()["customer"], "第一中学")
            self.assertEqual(self.remote.get("/api/auth/student-classes").status_code, 200)

            with mock.patch.object(license_check, "fetch_signed_license", side_effect=AssertionError("offline")):
                self.assertTrue(license_check.is_activated())
                self.assertEqual(self.remote.get("/api/auth/student-classes").status_code, 200)

    def test_failed_reactivation_keeps_the_existing_license(self):
        document = self.sign()
        with mock.patch.object(license_check, "current_device_id", return_value=DEVICE), \
             mock.patch.object(license_check, "fetch_signed_license", return_value=document):
            self.assertEqual(self.local.post("/api/license/activate", json={"serial": SERIAL}).status_code, 200)
        original = license_check.license_path().read_bytes()
        with mock.patch.object(license_check, "current_device_id", return_value=DEVICE), \
             mock.patch.object(license_check, "fetch_signed_license", side_effect=LicenseError("序列码无效或已停用", 403)):
            response = self.local.post("/api/license/activate", json={"serial": SERIAL})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "序列码无效或已停用")
        self.assertEqual(license_check.license_path().read_bytes(), original)
        with mock.patch.object(license_check, "current_device_id", return_value=DEVICE):
            self.assertTrue(license_check.is_activated())

    def test_concurrent_saves_do_not_share_a_temporary_file(self):
        barrier = threading.Barrier(2)
        replace = os.replace

        def synchronized_replace(source, target):
            barrier.wait(timeout=5)
            replace(source, target)

        document = self.sign()
        with mock.patch.object(license_check.os, "replace", side_effect=synchronized_replace):
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(license_check.save_license, [document, document]))
        self.assertEqual(json.loads(license_check.license_path().read_text()), document)
        self.assertFalse(list(license_check.license_path().parent.glob("license-*.tmp")))

    def test_save_failure_keeps_old_license_and_returns_actionable_error(self):
        document = self.sign()
        license_check.save_license(document)
        original = license_check.license_path().read_bytes()
        with mock.patch.object(license_check, "current_device_id", return_value=DEVICE), \
             mock.patch.object(license_check, "fetch_signed_license", return_value=document), \
             mock.patch.object(license_check.os, "replace", side_effect=PermissionError("read-only")):
            response = self.local.post("/api/license/activate", json={"serial": SERIAL})
        self.assertEqual(response.status_code, 500)
        self.assertIn("数据目录可写", response.json()["detail"])
        self.assertEqual(license_check.license_path().read_bytes(), original)
        self.assertFalse(list(license_check.license_path().parent.glob("license-*.tmp")))

    def test_cloud_disconnect_returns_retryable_error(self):
        for error in (ConnectionResetError("reset"), http.client.IncompleteRead(b"partial", 50)):
            opener = mock.Mock()
            opener.open.side_effect = error
            with self.subTest(error=type(error).__name__), \
                 mock.patch("urllib.request.build_opener", return_value=opener):
                with self.assertRaises(LicenseError) as result:
                    license_check.fetch_signed_license(SERIAL, DEVICE, "教师机")
                self.assertEqual(result.exception.status_code, 503)
                self.assertIn("重试", result.exception.message)

    def test_real_cloud_issue_activate_and_offline_access(self):
        from license_server.app import create_app, digest
        from cryptography.hazmat.primitives import serialization

        with tempfile.TemporaryDirectory() as cloud_dir:
            Path(cloud_dir, "signing-key.pem").write_bytes(self.private.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ))
            cloud_app = create_app(cloud_dir, secure_cookie=False)
            with cloud_app.state.db() as connection:
                connection.execute("INSERT INTO licenses VALUES(?,?,?,?,?,?,1,?)",
                                   ("integration", digest(SERIAL), "hint", "集成测试学校", "", 1, 1))
            with TestClient(cloud_app) as cloud:
                class CloudOpener:
                    def open(self, request, timeout):
                        response = cloud.post("/api/v1/activate", content=request.data,
                                              headers={"Content-Type": "application/json"})
                        if response.status_code != 200:
                            raise urllib.error.HTTPError(request.full_url, response.status_code,
                                                         "cloud", None, io.BytesIO(response.content))
                        return io.BytesIO(response.content)

                with mock.patch.object(license_check, "current_device_id", return_value=DEVICE), \
                     mock.patch("urllib.request.build_opener", return_value=CloudOpener()):
                    response = self.local.post("/api/license/activate", json={"serial": SERIAL})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["customer"], "集成测试学校")
                    # Repeating activation restores the same signed license and one device slot.
                    self.assertEqual(self.local.post("/api/license/activate", json={"serial": SERIAL}).status_code, 200)
                    with cloud_app.state.db() as connection:
                        self.assertEqual(connection.execute("SELECT count(*) FROM devices").fetchone()[0], 1)
                    with mock.patch("urllib.request.build_opener", side_effect=AssertionError("offline")):
                        self.assertTrue(license_check.evaluate().activated)
                        self.assertEqual(self.lan.get("/api/auth/student-classes").status_code, 200)

    def test_tamper_expiry_and_copied_file_are_rejected(self):
        with mock.patch.object(license_check, "current_device_id", return_value=DEVICE):
            license_check.save_license(self.sign())
            tampered = json.loads(license_check.license_path().read_text(encoding="utf-8"))
            tampered["signature"] = ("A" if tampered["signature"][:1] != "A" else "B") + tampered["signature"][1:]
            license_check.license_path().write_text(json.dumps(tampered), encoding="utf-8")
            state = license_check.evaluate()
            self.assertFalse(state.activated)
            self.assertEqual(state.reason, "授权文件无效")

            license_check.save_license(self.sign(device_id="cd" * 32))
            copied = license_check.evaluate()
            self.assertFalse(copied.activated)
            self.assertEqual(copied.reason, "授权与这台电脑不匹配")
            self.assertEqual(self.remote.get("/api/auth/student-classes").status_code, 403)

            with self.assertRaises(LicenseError) as expired:
                license_check.verify_document(self.sign(expires_at=1), DEVICE)
            self.assertEqual(expired.exception.message, "授权已过期")
            with self.assertRaises(LicenseError):
                license_check.verify_document(self.sign(expires_at=None, version=2), DEVICE)

    def test_cloud_errors_and_direct_connection(self):
        captured = {}

        class Opener:
            def open(self, request, timeout):
                captured["request"] = request
                captured["timeout"] = timeout
                raise urllib.error.URLError("offline")

        def build_opener(*handlers):
            captured["handlers"] = handlers
            return Opener()

        with mock.patch("urllib.request.build_opener", build_opener):
            with self.assertRaises(LicenseError) as offline:
                license_check.fetch_signed_license(SERIAL, DEVICE, "教师机")
        self.assertEqual(offline.exception.status_code, 503)
        self.assertIn("互联网", offline.exception.message)
        self.assertEqual(captured["request"].full_url, license_check.ACTIVATE_URL)
        self.assertEqual(captured["timeout"], 15)
        self.assertIsInstance(captured["handlers"][0], urllib.request.ProxyHandler)
        self.assertEqual(captured["handlers"][0].proxies, {})
        self.assertEqual(json.loads(captured["request"].data.decode())["device_id"], DEVICE)

        class Denied(urllib.error.HTTPError):
            pass

        def build_denied(*handlers):
            class DeniedOpener:
                def open(self, request, timeout):
                    raise urllib.error.HTTPError(
                        license_check.ACTIVATE_URL,
                        409,
                        "conflict",
                        hdrs=None,
                        fp=io.BytesIO("{\"detail\":\"该序列码的设备名额已满，请联系授权管理员\"}".encode()),
                    )
            return DeniedOpener()

        with mock.patch("urllib.request.build_opener", build_denied):
            with self.assertRaises(LicenseError) as full:
                license_check.fetch_signed_license(SERIAL, DEVICE, "教师机")
        self.assertEqual(full.exception.status_code, 409)
        self.assertIn("名额已满", full.exception.message)

        def build_ssl(*handlers):
            class SslOpener:
                def open(self, request, timeout):
                    raise urllib.error.URLError(ssl.SSLError("bad certificate"))
            return SslOpener()

        with mock.patch("urllib.request.build_opener", build_ssl):
            with self.assertRaises(LicenseError) as certificate:
                license_check.fetch_signed_license(SERIAL, DEVICE, "教师机")
        self.assertIn("证书", certificate.exception.message)
        with self.assertRaises(LicenseError):
            license_check._RejectRedirect().redirect_request(None, None, 302, "found", None, "http://elsewhere")

    def test_unpackaged_skip_is_ignored_after_packaging(self):
        os.environ["EXAM_LICENSE_SKIP"] = "1"
        self.assertEqual(self.remote.get("/api/auth/student-classes").status_code, 200)
        with mock.patch.object(license_check, "is_frozen", return_value=True):
            self.assertFalse(license_check.license_bypassed())
            blocked = self.remote.get("/api/auth/student-classes")
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json()["detail"]["code"], "license_required")


if __name__ == "__main__":
    unittest.main()
