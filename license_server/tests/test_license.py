import base64
import json
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from license_server.app import create_app, password_hash


def decode(value):
    return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))


class LicenseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.key = Ed25519PrivateKey.generate()
        (self.root / 'signing-key.pem').write_bytes(self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.app = create_app(self.root, secure_cookie=False)
        self.password = secrets.token_urlsafe(20)
        with self.app.state.db() as c:
            salt = secrets.token_hex(16)
            c.execute('INSERT INTO admins VALUES(?,?,?)', ('admin', salt, password_hash(self.password, salt)))
        self.client = TestClient(self.app)
        result = self.client.post('/api/admin/login', json={'username': 'admin', 'password': self.password}, headers={'X-Requested-With': 'ExamLicenseAdmin'})
        self.assertEqual(result.status_code, 200)
        self.client.headers['X-CSRF-Token'] = result.json()['csrf']

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def issue(self, count=1, slots=1):
        response = self.client.post('/api/admin/licenses', json={'customer': '测试学校', 'count': count, 'max_devices': slots})
        self.assertEqual(response.status_code, 200)
        return response.json()['items']

    def activate(self, serial, fingerprint='a' * 64):
        return self.client.post('/api/v1/activate', json={'serial': serial, 'device_id': fingerprint, 'device_name': '教师机'})

    def test_signed_activation_recovery_and_capacity(self):
        issued = self.issue()[0]
        first = self.activate(issued['serial'])
        self.assertEqual(first.status_code, 200)
        signed = first.json()
        self.key.public_key().verify(decode(signed['signature']), signed['payload'].encode())
        payload = json.loads(decode(signed['payload']))
        self.assertEqual(payload['device_id'], 'a' * 64)
        self.assertEqual(payload['product'], 'exam-system')
        self.assertIsNone(payload['expires_at'])
        self.assertEqual(self.activate(issued['serial']).json(), signed)
        self.assertEqual(self.activate(issued['serial'], 'b' * 64).status_code, 409)
        with self.assertRaises(InvalidSignature):
            self.key.public_key().verify(decode(signed['signature']), (signed['payload'] + 'x').encode())

    def test_admin_auth_csrf_and_secret_redaction(self):
        issued = self.issue()[0]
        with TestClient(self.app) as anonymous:
            self.assertEqual(anonymous.get('/api/admin/licenses').status_code, 401)
            self.assertEqual(anonymous.post('/api/admin/login', json={'username': 'admin', 'password': self.password}).status_code, 403)
        csrf = self.client.headers.pop('X-CSRF-Token')
        self.assertEqual(self.client.patch('/api/admin/licenses/' + issued['id'], json={'enabled': False}).status_code, 403)
        self.client.headers['X-CSRF-Token'] = csrf
        self.activate(issued['serial'])
        for route in ['/api/admin/licenses', '/api/admin/events', '/api/admin/overview']:
            text = self.client.get(route).text
            self.assertNotIn(issued['serial'], text)
            self.assertNotIn(self.password, text)
        self.assertEqual(self.client.post('/api/admin/logout').status_code, 200)
        self.assertEqual(self.client.get('/api/admin/licenses').status_code, 401)

    def test_disable_unbind_and_restore(self):
        issued = self.issue()[0]
        self.activate(issued['serial'])
        self.client.patch('/api/admin/licenses/' + issued['id'], json={'enabled': False})
        self.assertEqual(self.activate(issued['serial']).status_code, 403)
        self.client.patch('/api/admin/licenses/' + issued['id'], json={'enabled': True})
        device = self.client.get('/api/admin/licenses/' + issued['id'] + '/devices').json()['items'][0]
        self.assertEqual(self.client.delete('/api/admin/devices/' + device['id']).status_code, 200)
        self.assertEqual(self.activate(issued['serial'], 'c' * 64).status_code, 200)
        self.assertEqual(self.client.get('/api/admin/overview').json()['devices'], 1)

    def test_concurrent_activation_does_not_overbook(self):
        issued = self.issue()[0]
        def activate(index):
            with TestClient(self.app) as client:
                return client.post('/api/v1/activate', json={'serial': issued['serial'], 'device_id': f'{index:064x}'}).status_code
        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(activate, range(6)))
        self.assertEqual(statuses.count(200), 1)
        self.assertEqual(statuses.count(409), 5)

    def test_input_limits_and_rate_limit(self):
        self.assertEqual(self.client.post('/api/admin/licenses', json={'customer': ' ', 'count': 1}).status_code, 422)
        self.assertEqual(self.client.post('/api/admin/licenses', json={'customer': '学校', 'count': 101}).status_code, 422)
        for _ in range(30):
            self.assertEqual(self.activate('INVALID').status_code, 403)
        result = self.activate('INVALID')
        self.assertEqual(result.status_code, 429)
        self.assertIn('retry-after', result.headers)

    def test_static_security_and_no_key_regeneration(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('frame-ancestors', response.headers['content-security-policy'])
        self.assertEqual(self.client.get('/static/app.js').status_code, 200)
        (self.root / 'signing-key.pem').unlink()
        with TestClient(create_app(self.root)) as client:
            self.assertEqual(client.get('/api/health').json()['status'], 'setup_required')
            self.assertEqual(client.get('/api/v1/public-key').status_code, 503)
        self.assertFalse((self.root / 'signing-key.pem').exists())


if __name__ == '__main__':
    unittest.main()
