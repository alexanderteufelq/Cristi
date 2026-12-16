"""Conector LLM unificado para Qwen (open-weight) y ChatGPT (OpenAI de pago).

Características:
- Envía la nota anonimizada completa con oraciones numeradas ([0], [1], ...)
  para que el modelo devuelva `oracion_id` y Python recupere la cita 100 % literal (CA2).
- Guardia dura pre-HTTP (`validar_payload_sin_pii`) que bloquea cualquier envío con PII (CA3).
- Registra tokens y costo real estimado por nota (R8).
- Compatible con OpenRouter, OpenAI directo y Ollama/vLLM local (base_url configurable).
"""

from __future__ import annotations

import json
import re
import time
from typing import Callable, Dict, Optional

import requests

from src.config import cargar_config_modelos, env_str
from src.extractors.common import (
    aplicar_guardias_deterministas,
    construir_salida_estandar,
    formatear_oraciones_numeradas,
    preparar_texto_seguro,
    resolver_evidencia_literal,
    validar_payload_sin_pii,
)
from src.rules import (
    CRITERIOS_TODOS,
    FECHA_REFERENCIA,
    CriterioEvaluado,
    describir_sexo_n231,
)


SYSTEM_PROMPT = f"""Eres Cristi, un asistente clínico de extracción estricta para el estudio ficticio EST-01.
Fecha de referencia oficial: {FECHA_REFERENCIA.isoformat()}.

Tu tarea es evaluar 7 criterios independientes a partir de una nota clínica YA ANONIMIZADA
cuyas oraciones están numeradas como [0], [1], [2], ...

Criterios de INCLUSIÓN:
1. "edad": cumple si tiene entre 40 y 75 años (inclusive); no_cumple si está fuera de rango; sin_info si no se menciona.
2. "diagnostico": cumple si tiene diabetes mellitus tipo 2 (DM2, CIE-10 E11) diagnosticada hace 1 año o más respecto a {FECHA_REFERENCIA.isoformat()}; no_cumple si es diabetes tipo 1 o si DM2 fue diagnosticada hace menos de 1 año; sin_info si falta el diagnóstico o la fecha.
3. "hba1c": cumple si HbA1c (hemoglobina glicosilada) está entre 7,5 % y 10,0 % (inclusive); no_cumple si está fuera de rango; sin_info si no aparece valor de HbA1c.

Criterios de EXCLUSIÓN (IMPORTANTE: en exclusiones, "cumple" significa que el paciente SÍ TIENE la condición excluyente):
4. "embarazo": no_aplica si es hombre (sexo_biologico_codigo=1) o tiene más de 50 años; cumple si está embarazada; no_cumple si hay test negativo o se niega embarazo; sin_info si es mujer ≤50 años y no se menciona.
5. "renal": cumple si tiene insuficiencia renal grave (VFG < 30 mL/min o mención explícita de IR grave/severa); no_cumple si VFG ≥ 30 mL/min o función renal normal/conservada; sin_info si no se menciona.
6. "insulina": cumple si usa insulina actualmente; no_cumple si dice explícitamente "sin insulina" o "no usa insulina"; sin_info si no se menciona.
7. "otro_estudio": cumple si participa actualmente o terminó hace ≤6 meses (desde 2026-06-16) en otro estudio clínico; no_cumple si dice "no participa" o terminó hace >6 meses; sin_info si no se menciona.

REGLAS CRÍTICAS:
- Ante cualquier duda o ambigüedad, responde "sin_info" (nunca inventes datos).
- Para respaldar cada criterio, devuelve el número entero `oracion_id` de la oración exacta que contiene la evidencia (o `null` si es `sin_info`).
- Responde EXCLUSIVAMENTE un objeto JSON válido con esta estructura exacta:
{{
  "edad": {{"estado": "cumple|no_cumple|sin_info", "oracion_id": 1}},
  "diagnostico": {{"estado": "cumple|no_cumple|sin_info", "oracion_id": 2}},
  "hba1c": {{"estado": "cumple|no_cumple|sin_info", "oracion_id": 3}},
  "embarazo": {{"estado": "cumple|no_cumple|sin_info|no_aplica", "oracion_id": 1}},
  "renal": {{"estado": "cumple|no_cumple|sin_info", "oracion_id": 4}},
  "insulina": {{"estado": "cumple|no_cumple|sin_info", "oracion_id": 5}},
  "otro_estudio": {{"estado": "cumple|no_cumple|sin_info", "oracion_id": 6}}
}}"""


# Tarifas referenciales por millón de tokens (USD) para estimar costo si la API no devuelve costo directo
PRECIOS_POR_M_TOKENS = {
    "qwen/qwen3.7-flash": (0.03, 0.13),
    "qwen/qwen3.5-35b-a3b": (0.065, 0.75),
    "qwen/qwen3.8-27b": (0.035, 1.50),
    "qwen/qwen3.5-27b": (0.26, 2.60),
    "openai/gpt-6-luna": (0.10, 0.50),
    "gpt-6-luna": (0.10, 0.50),
    "gpt-4o-mini": (0.15, 0.60),
    "openai/gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
    "openai/gpt-4.1-mini": (0.40, 1.60),
    "gpt-4o": (2.50, 10.00),
}


def _extraer_json_respuesta(contenido: str) -> Dict[str, object]:
    """Parsea JSON incluso si el modelo envolvió la respuesta en ```json ... ```."""
    texto = contenido.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", texto, re.DOTALL)
    if m:
        texto = m.group(1)
    return json.loads(texto)


def _estimar_costo_usd(model: str, prompt_tokens: int, completion_tokens: int, base_url: str) -> float:
    if "localhost" in base_url or "127.0.0.1" in base_url:
        return 0.0
    in_price, out_price = PRECIOS_POR_M_TOKENS.get(model, (0.20, 0.60))
    return round((prompt_tokens * in_price + completion_tokens * out_price) / 1_000_000, 6)


def _llamar_chat_completions(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: int = 60,
) -> Dict[str, object]:
    """Llama a un endpoint compatible con OpenAI `/chat/completions`."""
    validar_payload_sin_pii(user_prompt)

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if "openrouter.ai" in base_url:
        headers["HTTP-Referer"] = "https://bitbucket.org/proyectos_ateufel/cristi"
        headers["X-Title"] = "Cristi Clinical Trial Matcher"

    payload: Dict[str, object] = {
        "model": model,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
    }
    if "openrouter.ai" in base_url and model.startswith("qwen/"):
        payload["reasoning"] = {"enabled": False}

    url = base_url.rstrip("/") + "/chat/completions"
    for intento in range(4):
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        if resp.status_code == 429 and intento < 3:
            time.sleep(5 * (intento + 1))
            continue
        if not resp.ok:
            raise RuntimeError(f"HTTP {resp.status_code} en {url} (model={model}): {resp.text[:500]}")
        return resp.json()
    raise RuntimeError(f"HTTP 429 persistente en {url} (model={model})")


class LLMExtractor:
    """Extractor reutilizable para Qwen (open-weight) y ChatGPT (OpenAI)."""

    def __init__(
        self,
        nombre: str,
        base_url: str,
        api_key: str,
        model: str,
        http_client: Optional[Callable[..., Dict[str, object]]] = None,
    ) -> None:
        self.nombre = nombre
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self._call = http_client or _llamar_chat_completions

    def evaluar_nota(
        self,
        nota_row: Dict[str, str],
        ya_anonimizada: bool = True,
    ) -> Dict[str, object]:
        if not self.api_key and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            if self._call is _llamar_chat_completions:
                raise RuntimeError(
                    f"Falta API key para '{self.nombre}'. Configura `.env` (ver `.env.example`)."
                )

        texto_anon, oraciones = preparar_texto_seguro(nota_row, ya_anonimizada=ya_anonimizada)
        sexo_codigo = str(nota_row.get("sexo_biologico_codigo", "")).strip()
        sexo_txt = describir_sexo_n231(sexo_codigo)

        user_prompt = (
            f"Código paciente: {nota_row['paciente_id']}\n"
            f"Sexo biológico (Norma Técnica N°231): {sexo_txt}\n"
            f"Nota clínica anonimizada (oraciones numeradas):\n"
            f"{formatear_oraciones_numeradas(oraciones)}"
        )

        raw_resp = self._call(
            base_url=self.base_url,
            api_key=self.api_key,
            model=self.model,
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
        )

        content = raw_resp["choices"][0]["message"]["content"]  # type: ignore[index]
        parsed = _extraer_json_respuesta(str(content))

        criterios: Dict[str, CriterioEvaluado] = {}
        for c in CRITERIOS_TODOS:
            item = parsed.get(c, {})
            if not isinstance(item, dict):
                criterios[c] = CriterioEvaluado(estado="sin_info", evidencia=None)
                continue
            estado = str(item.get("estado", "sin_info")).strip().lower()
            oracion_id = item.get("oracion_id")
            ev_raw = item.get("evidencia")
            evidencia = (
                None
                if estado == "sin_info"
                else resolver_evidencia_literal(
                    oraciones=oraciones,
                    oracion_id=oracion_id if isinstance(oracion_id, int) else None,
                    evidencia_raw=str(ev_raw) if ev_raw else None,
                    texto_anonimizado=texto_anon,
                )
            )
            criterios[c] = CriterioEvaluado(estado=estado, evidencia=evidencia)

        criterios = aplicar_guardias_deterministas(
            criterios=criterios,
            sexo_biologico_codigo=sexo_codigo,
            texto_anonimizado=texto_anon,
        )

        usage = raw_resp.get("usage", {})
        p_tok = int(usage.get("prompt_tokens", 0)) if isinstance(usage, dict) else 0
        c_tok = int(usage.get("completion_tokens", 0)) if isinstance(usage, dict) else 0
        if isinstance(usage, dict) and usage.get("cost") is not None:
            costo = round(float(usage["cost"]), 6)
        else:
            costo = _estimar_costo_usd(self.model, p_tok, c_tok, self.base_url)

        return construir_salida_estandar(
            nota_row=nota_row,
            criterios=criterios,
            texto_anonimizado=texto_anon,
            usage_meta={
                "model": self.model,
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "costo_usd": costo,
            },
        )


def crear_extractor_qwen(
    model_id: Optional[str] = None,
    http_client: Optional[Callable[..., Dict[str, object]]] = None,
) -> LLMExtractor:
    """Crea el extractor de Qwen leyendo config/models.json (y API key desde .env)."""
    cfg = cargar_config_modelos().get("qwen", {})
    base_url = env_str("QWEN_BASE_URL", str(cfg.get("base_url", "https://openrouter.ai/api/v1")))
    model = model_id or str(cfg.get("model_id", "qwen/qwen-2.5-32b-instruct"))
    api_key = env_str("OPENROUTER_API_KEY", "")
    return LLMExtractor(
        nombre="qwen",
        base_url=base_url,
        api_key=api_key,
        model=model,
        http_client=http_client,
    )


def crear_extractor_chatgpt(
    profile: str = "chatgpt_4o_mini",
    model_id: Optional[str] = None,
    http_client: Optional[Callable[..., Dict[str, object]]] = None,
) -> LLMExtractor:
    """Crea el extractor de ChatGPT para cualquier perfil definido en config/models.json."""
    cfg = cargar_config_modelos().get(profile, {})
    openai_key = env_str("OPENAI_API_KEY", "")
    openrouter_key = env_str("OPENROUTER_API_KEY", "")

    if cfg.get("provider") == "openrouter" or not openai_key:
        base_url = str(cfg.get("base_url", "https://openrouter.ai/api/v1"))
        default_or = str(cfg.get("openrouter_model_id", f"openai/{cfg.get('model_id', 'gpt-4o-mini')}"))
        model = model_id or default_or
        if "/" not in model:
            model = f"openai/{model}"
        api_key = openrouter_key
    else:
        base_url = "https://api.openai.com/v1"
        model = model_id or str(cfg.get("model_id", "gpt-4o-mini"))
        api_key = openai_key

    return LLMExtractor(
        nombre=profile,
        base_url=base_url,
        api_key=api_key,
        model=model,
        http_client=http_client,
    )
