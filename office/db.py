"""The database connection."""

import json
from typing import Any

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg.types.numeric import FloatLoader
from psycopg_pool import ConnectionPool

from . import config

_pool: list[ConnectionPool] = []


def pool() -> ConnectionPool:
    if not _pool:
        _pool.append(ConnectionPool(config.DATABASE_URL, min_size=1, max_size=10, timeout=10, open=True, check=ConnectionPool.check_connection,
                                    configure=lambda c: c.adapters.register_loader("numeric", FloatLoader), kwargs={"row_factory": dict_row, "connect_timeout": 5}))
    return _pool[0]


def close() -> None:
    while _pool:
        _pool.pop().close()


def rows(sql: str, args: Any = ()) -> list[dict[str, Any]]:
    with pool().connection() as c:
        cur = c.execute(sql, args)
        return cur.fetchall() if cur.description else []


def row(sql: str, args: Any = ()) -> dict[str, Any] | None:
    found = rows(sql, args)
    return found[0] if found else None


def js(value: Any) -> Jsonb:
    return Jsonb(value, dumps=lambda v: json.dumps(v, default=str, ensure_ascii=False))
