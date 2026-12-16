"""Carga liviana de variables de entorno desde `.env` (sin dependencias externas)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict


MODELS_CONFIG_PATH = Path("config/models.json")


def cargar_config_modelos(ruta: Path = MODELS_CONFIG_PATH) -> Dict[str, Dict[str, Any]]:
    """Lee la configuración versionada de modelos desde config/models.json."""
    if not ruta.exists():
        return {}
    return json.loads(ruta.read_text(encoding="utf-8"))


def cargar_env(ruta: Path = Path(".env")) -> None:
    """Carga pares KEY=VALUE desde `.env` sin sobreescribir variables ya exportadas."""
    if not ruta.exists():
        return
    for raw_line in ruta.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def env_str(key: str, default: str = "") -> str:
    cargar_env()
    return os.environ.get(key, default).strip()


def env_float(key: str, default: float) -> float:
    val = env_str(key, "")
    if not val:
        return default
    return float(val)
