"""Run from repository root: python -m license_server.manage init"""
import argparse
import getpass
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .app import create_app, password_hash


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['init', 'reset-password'])
    parser.add_argument('--username', default='admin')
    args = parser.parse_args()
    root = Path(os.getenv('LICENSE_DATA_DIR', Path(__file__).parent / 'data'))
    app = create_app(root)
    with app.state.db() as c:
        exists = c.execute('SELECT 1 FROM admins LIMIT 1').fetchone()
    if args.command == 'init' and exists:
        parser.error('管理员已存在；如需重设密码，请使用 reset-password。')
    first = getpass.getpass('设置管理员密码（至少 14 位，不显示）：')
    second = getpass.getpass('再次输入密码：')
    if first != second or len(first) < 14 or len(first) > 256:
        parser.error('密码不一致或长度不在 14–256 位范围内。')
    key_path = root / 'signing-key.pem'
    if args.command == 'init' and not key_path.exists():
        key = Ed25519PrivateKey.generate()
        content = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as handle:
            handle.write(content)
    salt = secrets.token_hex(16)
    with app.state.db() as c:
        c.execute('INSERT INTO admins VALUES(?,?,?) ON CONFLICT(username) DO UPDATE SET salt=excluded.salt,hash=excluded.hash', (args.username, salt, password_hash(first, salt)))
        c.execute('DELETE FROM sessions')
    print('管理员设置完成。请启动或重启本授权服务。')


if __name__ == '__main__':
    main()
