"""Ouroboros Mem 的异常类型（唯一事实源）。

从 Ouroboros core_memory.api 抽出，供 api.py / store.py 共用，
避免两个 Unauthorized 类导致捕获失效。
"""


class OuroError(Exception):
    """所有错误的基类。"""


class Unauthorized(OuroError):
    """越权访问（连接句柄不可见、跨核写）。"""


class InvalidPayload(OuroError):
    """字段缺失或类型错误。"""


class UnknownKind(OuroError):
    """kind 不在白名单。"""
