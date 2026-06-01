"""Settings de la aplicación.

Carga configuración desde variables de entorno (y `.env` cuando existe) usando
Pydantic Settings. Todos los módulos del backend leen su configuración a
través del singleton `settings`.

Reglas:
    - **Nada de secretos hardcodeados**.
    - Cada variable expone un default razonable para `local`, pero los valores
      "fuertes" (passwords, JWT secret) DEBEN sobreescribirse en producción.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["local", "test", "staging", "prod"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Configuración tipada del backend."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ------------------------------------------------------------------ App
    app_env: AppEnv = Field(default="local", alias="APP_ENV")
    app_log_level: LogLevel = Field(default="INFO", alias="APP_LOG_LEVEL")
    app_cors_origins: str = Field(
        default="http://localhost:8081,http://localhost:19006",
        alias="APP_CORS_ORIGINS",
    )

    # ----------------------------------------------------------- Database
    database_url: str = Field(
        default="postgresql+asyncpg://agroflow:changeme-strong@localhost:5432/agroflow",
        alias="DATABASE_URL",
        description="Async SQLAlchemy URL (driver asyncpg).",
    )

    # Pool de conexiones DB (asyncpg). En produccion tipica para Fly:
    # pool_size 10 + max_overflow 20 = 30 conexiones simultaneas por worker.
    # pool_recycle 1800 (30 min) reabre conexiones idle para evitar que
    # pgbouncer / load balancer las corte sin avisar.
    db_pool_size: int = Field(default=10, alias="DB_POOL_SIZE", ge=1)
    db_max_overflow: int = Field(default=20, alias="DB_MAX_OVERFLOW", ge=0)
    db_pool_timeout_s: int = Field(default=30, alias="DB_POOL_TIMEOUT_S", ge=1)
    db_pool_recycle_s: int = Field(default=1800, alias="DB_POOL_RECYCLE_S", ge=60)
    db_echo: bool = Field(default=False, alias="DB_ECHO")

    # TimescaleDB (usado por la migración inicial)
    tsdb_compression_after_days: int = Field(default=7, alias="TSDB_COMPRESSION_AFTER_DAYS", ge=1)
    tsdb_retention_days: int = Field(default=90, alias="TSDB_RETENTION_DAYS", ge=1)
    tsdb_chunk_interval: str = Field(default="1 day", alias="TSDB_CHUNK_INTERVAL")

    # --------------------------------------------------------------- JWT
    jwt_secret: SecretStr = Field(
        default=SecretStr("replace-with-256-bit-random"),
        alias="JWT_SECRET",
    )
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_access_ttl_minutes: int = Field(default=15, alias="JWT_ACCESS_TTL_MINUTES", ge=1)
    jwt_refresh_ttl_days: int = Field(default=30, alias="JWT_REFRESH_TTL_DAYS", ge=1)

    # --------------------------------------------------------------- MQTT
    mqtt_host: str = Field(default="mosquitto", alias="MQTT_HOST")
    mqtt_port: int = Field(default=1883, alias="MQTT_PORT", ge=1, le=65535)
    # TLS: si True, conecta vía MQTT-over-TLS al puerto MQTT_PORT.
    # En Fly, configurar:
    #   MQTT_HOST=agroflow-mqtt.fly.dev
    #   MQTT_PORT=8883
    #   MQTT_TLS_ENABLED=true
    # En desarrollo local (mosquitto sin TLS):
    #   MQTT_TLS_ENABLED=false
    mqtt_tls_enabled: bool = Field(default=False, alias="MQTT_TLS_ENABLED")
    # Ruta opcional a CA bundle propia. Si vacia, usa los certs del SO.
    # Solo aplica cuando MQTT_TLS_ENABLED=true.
    mqtt_tls_ca_path: str = Field(default="", alias="MQTT_TLS_CA_PATH")
    # Si True, NO valida el certificado del broker. SOLO para dev.
    mqtt_tls_insecure: bool = Field(default=False, alias="MQTT_TLS_INSECURE")
    mqtt_username: str = Field(default="backend", alias="MQTT_USERNAME")
    mqtt_password: SecretStr = Field(
        default=SecretStr("changeme-strong"),
        alias="MQTT_PASSWORD",
    )
    mqtt_client_id: str = Field(default="agroflow-backend", alias="MQTT_CLIENT_ID")

    # -------------------------------------------------------------- Media
    mediamtx_base_url: str = Field(default="", alias="MEDIAMTX_BASE_URL")

    # ---------------------------------------------------- Cache
    # Si vacio, se usa cache in-memory (proceso-local; se pierde al redeploy).
    # Para multi-instancia / consistencia entre redeploys, apuntar a Redis:
    #   REDIS_URL=redis://default:<pass>@<host>:6379/0
    redis_url: str = Field(default="", alias="REDIS_URL")
    # TTL de las entradas cacheadas (segundos).
    cache_default_ttl_s: int = Field(default=60, alias="CACHE_DEFAULT_TTL_S", ge=1)

    # ---------------------------------------------------- Observabilidad
    prometheus_enabled: bool = Field(default=True, alias="PROMETHEUS_ENABLED")

    # ----------------------------------------------------------- Helpers
    @property
    def cors_origins(self) -> list[str]:
        """Lista de orígenes CORS parseada desde `APP_CORS_ORIGINS`."""
        return [o.strip() for o in self.app_cors_origins.split(",") if o.strip()]

    @property
    def is_prod(self) -> bool:
        return self.app_env == "prod"

    @field_validator("database_url")
    @classmethod
    def _ensure_async_driver(cls, v: str) -> str:
        """Garantiza que la URL use `postgresql+asyncpg`.

        Si llega `postgresql://...` la promovemos a `postgresql+asyncpg://...`
        para que SQLAlchemy use el driver async correcto.
        """
        if v.startswith("postgresql://"):
            return v.replace("postgresql://", "postgresql+asyncpg://", 1)
        return v

    def assert_production_secrets(self) -> None:
        """Hard-stop si en prod siguen los defaults inseguros. Llamar al boot."""
        if self.app_env != "prod":
            return
        weak = []
        if self.jwt_secret.get_secret_value() in (
            "replace-with-256-bit-random", "", "secret",
        ):
            weak.append("JWT_SECRET")
        if len(self.jwt_secret.get_secret_value()) < 32:
            weak.append("JWT_SECRET (longitud < 32)")
        if self.mqtt_password.get_secret_value() in (
            "changeme-strong", "", "password",
        ):
            weak.append("MQTT_PASSWORD")
        if weak:
            raise RuntimeError(
                f"Secrets debiles en produccion: {', '.join(weak)}. "
                "Rotar antes de bootear el backend."
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Devuelve el singleton de settings (cached)."""
    return Settings()


# Singleton conveniente para imports directos.
settings = get_settings()
