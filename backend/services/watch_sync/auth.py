"""本地密钥与个人凭证。"""

import os

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from ...utils.paths import USER_DATA_DIR


def cipher(create=False):
    path = USER_DATA_DIR / "watch-sync.key"
    key = os.getenv("MAM_WATCH_SYNC_KEY")
    try:
        if key is None:
            if create and not path.exists():
                with os.fdopen(
                    os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "wb"
                ) as f:
                    f.write(Fernet.generate_key())
            key = path.read_bytes().strip()
        return Fernet(key)
    except (OSError, ValueError):
        raise HTTPException(503, "请检查 Watch Sync 密钥或恢复备份") from None


def seal(value, create=False):
    return cipher(create).encrypt(value.encode()).decode()


def token(account):
    try:
        return (
            cipher()
            .decrypt(
                account.credential if hasattr(account, "credential") else account.key
            )
            .decode()
        )
    except InvalidToken:
        raise HTTPException(503, "Watch Sync 密钥与已有凭证不匹配") from None
