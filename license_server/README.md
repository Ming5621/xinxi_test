# 考试系统授权中心

独立 FastAPI 服务 + 无构建依赖的中文管理页面。与原考试系统代码、数据库、账号分离。本目录实现云端管理和签发；教师机已接入激活页面、后端拦截与本地验签，首次联网激活后可离线使用。

## 功能

- 管理员登录，HttpOnly/SameSite Cookie、CSRF 验证、登录和激活限流。
- 批量创建永久序列码，授权单位、备注、每码设备名额、搜索和分页。
- 完整序列码仅生成时返回，数据库只存摘要与尾号；支持复制、下载。
- 启用/停用、绑定设备查看、解绑、操作与激活日志。
- Ed25519 签名授权；同设备重复激活不额外占名额，并发激活以事务限制设备数量。

永久离线授权不能远程吊销。停用只阻止后续联网激活，解绑不能让离线旧电脑失效。

## 本地运行

在项目根目录运行（Python 3.10+，使用独立虚拟环境）：

```sh
python3 -m venv license_server/.venv
license_server/.venv/bin/pip install -r license_server/requirements.txt
license_server/.venv/bin/python -m license_server.manage init
LICENSE_SECURE_COOKIE=0 license_server/.venv/bin/uvicorn license_server.app:create_app --factory --host 127.0.0.1 --port 18991
```

本地入口为 `http://127.0.0.1:18991/`。仅本机开发允许关闭 Secure Cookie，生产必须经 HTTPS。

## 本服务器部署设计

- 源码 `/opt/exam-license/license_server/`，虚拟环境 `/opt/exam-license/.venv/`。
- 非登录账号 `exam-license`；数据库及签名私钥在 `/var/lib/exam-license/`，目录权限 700。
- 独立 `exam-license.service`，内存上限 256 MB、CPU 配额 50%、只监听 `127.0.0.1:18991`。
- 公网入口 `https://139.129.20.212/exam-license/`。
- 独立 Nginx 片段 `/etc/nginx/snippets/exam-license.conf`，仅在现有 IP HTTPS server 中添加一条 include；不修改其他路由，不新增安全组端口。
- 修改现有 Nginx 配置前备份，并先 `nginx -t` 再平滑 reload。现有配置中重复 server_name 警告应记录，不在本任务内顺手改动。

已于 2026-12-01 部署并完成 HTTPS 核心流程验收。验收临时授权已清理，生产授权列表初始为空。当前公开验签密钥保存在 `public-key.json`，它不是私钥。初始一致性备份位于服务器 `/var/backups/exam-license/initial/`，只允许 root 访问；这是一份初始备份，尚未添加本项目的定时备份任务。临时部署 SSH 公钥已撤销。

服务与维护：

```sh
systemctl status exam-license --no-pager
journalctl -u exam-license -n 100 --no-pager
curl http://127.0.0.1:18991/api/health
sudo -u exam-license env LICENSE_DATA_DIR=/var/lib/exam-license /opt/exam-license/.venv/bin/python -m license_server.manage reset-password
```

重设密码命令需先 `cd /opt/exam-license`。重设后旧登录会话失效。初始化时生成签名私钥；正常启动发现私钥丢失会拒绝签发，不会自行换钥。

## 客户端接口

`POST /exam-license/api/v1/activate` 请求 JSON：

```json
{"serial":"EXAM-...","device_id":"64位十六进制设备指纹摘要","device_name":"第一教室教师机"}
```

返回 `algorithm=Ed25519`、`payload`、`signature`。两字段均为不带 padding 的 base64url；签名覆盖 **payload 的 ASCII 字节**。先验签再解码 payload，检查 `product=exam-system`、`version=1` 和 `device_id`。`expires_at=null` 表示永久授权。

`GET /exam-license/api/v1/public-key` 返回公开验签公钥。客户端应在发布时内置经核对的公钥，不能在每次激活时无条件信任动态下载的公钥。签名私钥永远不下发。

管理员 API 都要求登录 Cookie；非 GET 请求额外要求 `X-CSRF-Token`。登录还要求 `X-Requested-With: ExamLicenseAdmin`。代理必须覆盖转发 IP 头，只信任本机反代。

## 备份和回滚

对 `/var/lib/exam-license/licenses.db` 使用 SQLite 在线 backup API 制作一致性备份，再同时备份 `signing-key.pem`（权限 600，存入受控位置）。不要只复制正在写入的 WAL 数据库主文件。签名私钥丢失会影响后续签发，必须单独做好保管。

回滚只移除 `ming-os.conf` 中的 `include /etc/nginx/snippets/exam-license.conf;`，先校验再 reload，然后停止并禁用 `exam-license.service`。保留数据目录，不操作其他业务服务。若其他人部署后又修改了共享配置，不可直接用旧备份整体覆盖。

## 验证

```sh
python -m pip install -r tests/requirements.txt
python -m unittest discover -s license_server/tests -v
python tests/test_license_client.py
npm --prefix frontend ci
npm --prefix frontend run test:license
node --check license_server/static/app.js
```

测试使用临时目录，覆盖登录/CSRF、密文验签、文件篡改、重复激活、停用与换绑、并发名额竞争、限流、静态页面和签名私钥丢失。
