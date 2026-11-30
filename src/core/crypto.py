"""
加密工具模块（C07）

提供 Fernet 对称加密能力，用于敏感数据（如 app_secret）的加密存储和解密读取。
加密密钥从环境变量 ENCRYPTION_KEY 读取，启动时校验是否存在。
"""

import logging
import os
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger(__name__)

_ENVIRONMENT: str = os.environ.get("ENVIRONMENT", "production").lower()
_ENCRYPTION_KEY: Optional[str] = os.environ.get("ENCRYPTION_KEY")

if not _ENCRYPTION_KEY:
    _ENCRYPTION_KEY = os.environ.get("APP_SECRET_ENCRYPTION_KEY")
    if _ENCRYPTION_KEY:
        logger.info(
            "使用旧环境变量 APP_SECRET_ENCRYPTION_KEY，" "建议迁移到 ENCRYPTION_KEY"
        )

_fernet: Optional[Fernet] = None

if _ENCRYPTION_KEY:
    try:
        _key_bytes = (
            _ENCRYPTION_KEY.encode()
            if isinstance(_ENCRYPTION_KEY, str)
            else _ENCRYPTION_KEY
        )
        _fernet = Fernet(_key_bytes)
        logger.info("加密模块初始化成功")
    except Exception as e:
        logger.error(f"加密密钥格式无效，加密功能不可用: {e}")
        _fernet = None
elif _ENVIRONMENT == "production":
    raise RuntimeError(
        "ENCRYPTION_KEY 未设置。生产环境禁止以明文存储敏感数据，"
        "请设置 ENCRYPTION_KEY 环境变量或将 ENVIRONMENT 设为 development。"
    )
else:
    logger.warning("ENCRYPTION_KEY 未设置，敏感数据将以明文存储（development 模式）。")


def is_encryption_available() -> bool:
    """检查加密功能是否可用"""
    return _fernet is not None


def encrypt_value(plaintext: str) -> str:
    if not plaintext:
        raise ValueError("待加密内容不能为空")

    if not _fernet:
        if _ENVIRONMENT == "production":
            raise RuntimeError("加密功能不可用，生产环境禁止明文存储")
        logger.warning("加密功能不可用，返回明文（development 模式）")
        return plaintext

    return _fernet.encrypt(plaintext.encode()).decode()


def decrypt_value(ciphertext: str) -> str:
    if not ciphertext:
        raise ValueError("待解密内容不能为空")

    if not _fernet:
        if _ENVIRONMENT == "production":
            raise RuntimeError("加密功能不可用，生产环境禁止明文降级")
        logger.warning("加密功能不可用，返回原始值（development 模式）")
        return ciphertext

    try:
        return _fernet.decrypt(ciphertext.encode()).decode()
    except InvalidToken:
        logger.warning("解密失败，可能是迁移前的明文数据，返回原始值")
        return ciphertext
