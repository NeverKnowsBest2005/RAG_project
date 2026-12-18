"""数据层门面（S2-02）：按 ``DB_BACKEND`` 在 sqlite / mysql 两份实现之间切换。

为什么不是“自动方言翻译器”：见分工计划 D-3。两份实现各自手写，
``db.py`` 保持 v2.0 原样不动（165 个旧测试的红线），``db_mysql.py``
提供同名函数与相同的返回值形状（dict / list[dict] / tuple）。

调用方统一写::

    from .. import db_factory as db
    db.get_document(doc_id)

模块级 ``__getattr__``（PEP 562）在每次属性访问时才解析后端，
所以测试里改 ``DB_BACKEND`` + 清缓存就能立刻切库，不用重载模块。
"""

from __future__ import annotations

import types

from .config import get_platform_settings


def get_db() -> types.ModuleType:
    """返回当前生效的数据层模块。"""
    if get_platform_settings().db_backend == "mysql":
        from . import db_mysql

        return db_mysql
    from . import db

    return db


def backend_name() -> str:
    return get_platform_settings().db_backend


def integrity_errors() -> tuple[type[BaseException], ...]:
    """唯一约束冲突的异常类型（两个驱动不同类）。

    用法：``except db.integrity_errors() as exc:`` —— 异常元组可以是表达式。
    """
    if backend_name() == "mysql":
        import pymysql

        return (pymysql.err.IntegrityError,)
    import sqlite3

    return (sqlite3.IntegrityError,)


def __getattr__(name: str):
    # 只转发公开函数/常量，避免 dir() 之类的探测把后端模块整个拉起来。
    if name.startswith("__"):
        raise AttributeError(name)
    return getattr(get_db(), name)
