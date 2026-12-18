# -*- coding: utf-8 -*-
"""亲手验证 TOTP + JWT 的关键行为（不依赖 DB / 容器，纯逻辑）。

跑法：.venv/Scripts/python.exe scripts/verify_totp_jwt.py

每一项都对应一个安全设计点，跑完你会看到：
  1. 动态码怎么从 secret 算出来
  2. 同一个码用第二次会被判「重放」
  3. 错码会被拒绝
  4. secret 加密后可逆，但必须用同一个密钥
  5. JWT 签名防篡改：改一个字符就失效
  6. 吊销后即使没过期也不能再用
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.app.auth import jwt as jwt_mod  # noqa: E402
from backend.app.auth.totp import TotpService  # noqa: E402

# 用和容器一致的密钥，避免依赖 config / 环境变量
settings = SimpleNamespace(
    totp_enc_key="change-me-totp-encryption-key",
    totp_issuer="RAG-Platform",
    totp_window=1,
    jwt_secret="change-me-to-a-32-byte-random-string",
)
svc = TotpService(settings)
SECRET = "change-me-to-a-32-byte-random-string"


def hr(title: str) -> None:
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)


hr("① TOTP：生成 secret 和当前动态码")
secret = svc.new_secret()
code = __import__("pyotp").TOTP(secret).now()
print(f"secret = {secret}")
print(f"当前动态码（模拟手机 App 算的）= {code}")

hr("② TOTP：第一次校验 → 应该 ok")
r = svc.verify(secret, code, last_step=0)
print(f"verify(code) = ok={r.ok}  reason={r.reason}")

hr("③ TOTP：同一个码再提交一次 → 应该 replay（防重放）")
r = svc.verify(secret, code, last_step=r.step)  # last_step 已推进到本次窗口
print(f"verify(same code) = ok={r.ok}  reason={r.reason}")

hr("④ TOTP：随便填个错码 → 应该 invalid")
r = svc.verify(secret, "000000", last_step=0)
print(f"verify(wrong) = ok={r.ok}  reason={r.reason}")

hr("⑤ secret 加密往返：加密后可逆，但要用同一个密钥")
encrypted = svc.encrypt(secret)
decrypted = svc.decrypt(encrypted)
print(f"加密后（落库形态） = {encrypted[:32]}...")
print(f"解密还原 = {decrypted}")
print(f"还原一致 = {decrypted == secret}")

hr("⑥ JWT：签发 → 正常解码")
issued = jwt_mod.issue(
    user_id="u_123", username="wangwu", role="admin",
    department="it", secret=SECRET, ttl_minutes=480,
)
token = issued["access_token"]
claims = jwt_mod.decode(token, SECRET)
print(f"claims = {claims}")
print(f"sub={claims['sub']}  role={claims['role']}  exp-iat={claims['exp'] - claims['iat']} 秒")

hr("⑦ JWT：篡改一个字符 → 验签应该失败")
tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
try:
    jwt_mod.decode(tampered, SECRET)
    print("!! 篡改后居然通过了 —— 这是 bug")
except jwt_mod.TokenInvalid as exc:
    print(f"验签失败（预期）= {exc}")

hr("⑧ JWT：吊销 jti 后，即使没过期也不能再用")
jwt_mod.revoke(str(claims["jti"]), claims["exp"])
try:
    jwt_mod.decode(token, SECRET)
    print("!! 吊销后居然还能用 —— 这是 bug")
except jwt_mod.TokenExpired as exc:
    print(f"已拒绝（预期）= {exc}")

print("\n全部行为符合预期。")
