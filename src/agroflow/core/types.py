"""Tipos SQLAlchemy custom portables Postgres/SQLite.

- `ArrayOrJsonText`: usa ARRAY nativo en Postgres y JSON-string en SQLite.
  Permite que la suite de tests corra con SQLite sin perder ARRAY en prod.

Uso:
    from agroflow.core.types import ArrayOrJsonText
    from sqlalchemy import String

    suggested_roles: Mapped[list[str]] = mapped_column(
        ArrayOrJsonText(String(20)),
        nullable=False,
        default=list,
    )
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import String, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator


class ArrayOrJsonText(TypeDecorator):
    """ARRAY(item_type) en Postgres; TEXT con JSON serializado en otros."""

    impl = Text
    cache_ok = True

    def __init__(self, item_type: Any = None, **kw: Any) -> None:
        super().__init__(**kw)
        self.item_type = item_type or String()

    def load_dialect_impl(self, dialect: Dialect) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(ARRAY(self.item_type))
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        if dialect.name == "postgresql":
            return list(value)
        return json.dumps(list(value))

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        if dialect.name == "postgresql":
            return value
        if isinstance(value, str):
            try:
                return json.loads(value)
            except (json.JSONDecodeError, TypeError):
                return []
        return value


__all__ = ["ArrayOrJsonText"]
