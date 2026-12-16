"""Conector probabilístico para DREX (Nace.AI) con retrieval de oraciones literales.

Lógica en 2 pasos (garantiza CA2 = 100 % y calibración de duda R5):
1. Retrieval de cita por opción múltiple sobre las oraciones literales de la nota
   anonimizada (+ opción "No se menciona en la nota").
2. Clasificación probabilística sobre [cumple, no_cumple, sin_info] con umbral de
   confianza `DREX_CONFIDENCE_THRESHOLD`: si la probabilidad máxima < umbral, el
   criterio pasa a `sin_info` (llevando el paciente a `revisar`, protegiendo CA1).
3. Verificación determinista de rangos numéricos, fechas (2026-12-16) y N°231.

Soporta:
- API nativa de Nace.AI (`https://api.nace.ai/v1/decisions` con `NACE_API_KEY`), o
- OpenRouter (`https://openrouter.ai/api/v1/chat/completions` con `OPENROUTER_API_KEY`).
"""

from __future__ import annotations

import json
import re
from typing import Callable, Dict, List, Optional, Tuple

import requests

from src.config import env_float, env_str
from src.extractors.common import (
    aplicar_guardias_deterministas,
    construir_salida_estandar,
    preparar_texto_seguro,
    validar_payload_sin_pii,
)
from src.rules import (
    CRITERIOS_TODOS,
    FECHA_REFERENCIA,
    CriterioEvaluado,
    embarazo_no_aplica,
)


OPCION_SIN_INFO = "No se menciona en la nota"

PREGUNTAS_RETRIEVAL = {
    "edad": "¿Qué oración menciona la edad del paciente en años?",
    "diagnostico": "¿Qué oración menciona el diagnóstico de diabetes (tipo 1 o tipo 2) y su fecha?",
    "hba1c": "¿Qué oración menciona el valor de HbA1c o hemoglobina glicosilada?",
    "embarazo": "¿Qué oración menciona embarazo, gestación o test de embarazo?",
    "renal": "¿Qué oración menciona función renal, VFG o insuficiencia renal?",
    "insulina": "¿Qué oración menciona uso o ausencia de insulina?",
    "otro_estudio": "¿Qué oración menciona participación en otros estudios clínicos?",
}

PREGUNTAS_DECISION = {
    "edad": "Según la evidencia, ¿el paciente tiene entre 40 y 75 años (inclusive)?",
    "diagnostico": (
        f"Según la evidencia y fecha de referencia {FECHA_REFERENCIA.isoformat()}, "
        "¿tiene diabetes tipo 2 diagnosticada hace 1 año o más?"
    ),
    "hba1c": "Según la evidencia, ¿la HbA1c está entre 7,5 % y 10,0 % (inclusive)?",
    "embarazo": "Según la evidencia, ¿la paciente está actualmente embarazada?",
    "renal": "Según la evidencia, ¿tiene insuficiencia renal grave (VFG < 30 mL/min)?",
    "insulina": "Según la evidencia, ¿el paciente usa insulina actualmente?",
    "otro_estudio": (
        f"Según la evidencia y fecha de referencia {FECHA_REFERENCIA.isoformat()}, "
        "¿participa o participó en otro estudio clínico en los últimos 6 meses?"
    ),
}

OPCIONES_ESTADO = ["cumple", "no_cumple", "sin_info"]


def _llamar_drex_http(
    base_url: str,
    api_key: str,
    model: str,
    contexto: str,
    pregunta: str,
    opciones: List[str],
    timeout: int = 45,
) -> Dict[str, float]:
    """Devuelve {opcion: probabilidad} consultando Nace.AI nativo u OpenRouter."""
    validar_payload_sin_pii(contexto)

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    if "nace.ai" in base_url:
        # API nativa de decisiones de Nace.AI (/v1/decisions)
        url = base_url.rstrip("/") + "/decisions"
        payload = {
            "model": model,
            "state": contexto,
            "questions": [
                {
                    "id": "q1",
                    "question": pregunta,
                    "type": "multiple_choice",
                    "options": opciones,
                }
            ],
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        probs = data["answers"][0]["probabilities"]
        return {opt: float(probs.get(opt, 0.0)) for opt in opciones}

    # Vía OpenRouter (OpenAI-compatible con salida estructurada de probabilidades)
    if "openrouter.ai" in base_url:
        headers["HTTP-Referer"] = "https://bitbucket.org/proyectos_ateufel/cristi"
        headers["X-Title"] = "Cristi Clinical Trial Matcher (DREX)"

    opciones_numeradas = "\n".join(f"{i}: {opt}" for i, opt in enumerate(opciones))
    prompt = (
        f"Contexto clínico (anonimizado):\n{contexto}\n\n"
        f"Pregunta: {pregunta}\n"
        f"Opciones:\n{opciones_numeradas}\n\n"
        'Devuelve exclusivamente JSON: {"indice": <int>, "confianza": <float entre 0 y 1>}.'
    )
    url = base_url.rstrip("/") + "/chat/completions"
    payload_or = {
        "model": model,
        "temperature": 0.0,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
    }
    resp = requests.post(url, headers=headers, json=payload_or, timeout=timeout)
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", content, re.DOTALL)
    parsed = json.loads(m.group(0) if m else content)
    idx = int(parsed.get("indice", len(opciones) - 1))
    conf = float(parsed.get("confianza", 0.0))
    dist = {opt: 0.0 for opt in opciones}
    if 0 <= idx < len(opciones):
        dist[opciones[idx]] = conf
    return dist


def _mejor_opcion(probs: Dict[str, float]) -> Tuple[str, float]:
    best_opt = max(probs, key=lambda k: probs[k])
    return best_opt, probs[best_opt]


class DrexExtractor:
    """Extractor probabilístico en 2 pasos (retrieval de oración + decisión calibrada)."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        confidence_threshold: float = 0.65,
        decision_client: Optional[Callable[..., Dict[str, float]]] = None,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.confidence_threshold = confidence_threshold
        self._decide = decision_client or _llamar_drex_http

    def evaluar_nota(
        self,
        nota_row: Dict[str, str],
        ya_anonimizada: bool = True,
    ) -> Dict[str, object]:
        if not self.api_key and self._decide is _llamar_drex_http:
            raise RuntimeError(
                "Falta API key para 'drex' (NACE_API_KEY u OPENROUTER_API_KEY en `.env`)."
            )

        texto_anon, oraciones = preparar_texto_seguro(nota_row, ya_anonimizada=ya_anonimizada)
        sexo_codigo = str(nota_row.get("sexo_biologico_codigo", "")).strip()
        criterios: Dict[str, CriterioEvaluado] = {}

        opciones_oraciones = list(oraciones) + [OPCION_SIN_INFO]
        llamadas = 0

        for c in CRITERIOS_TODOS:
            # Atajo determinista N°231 para embarazo si es hombre
            if c == "embarazo" and embarazo_no_aplica(sexo_codigo, None):
                criterios[c] = CriterioEvaluado(estado="no_aplica", evidencia=None, confianza=1.0)
                continue

            # Paso 1: Retrieval de la oración literal exacta (CA2 = 100 %)
            probs_ret = self._decide(
                base_url=self.base_url,
                api_key=self.api_key,
                model=self.model,
                contexto=texto_anon,
                pregunta=PREGUNTAS_RETRIEVAL[c],
                opciones=opciones_oraciones,
            )
            llamadas += 1
            oracion_ganadora, conf_ret = _mejor_opcion(probs_ret)

            if oracion_ganadora == OPCION_SIN_INFO or conf_ret < self.confidence_threshold:
                criterios[c] = CriterioEvaluado(
                    estado="sin_info", evidencia=None, confianza=conf_ret
                )
                continue

            # Paso 2: Decisión probabilística sobre la oración recuperada (R5)
            probs_dec = self._decide(
                base_url=self.base_url,
                api_key=self.api_key,
                model=self.model,
                contexto=oracion_ganadora,
                pregunta=PREGUNTAS_DECISION[c],
                opciones=OPCIONES_ESTADO,
            )
            llamadas += 1
            estado_ganador, conf_dec = _mejor_opcion(probs_dec)

            # Regla R5: ante baja confianza, preferir sin_info (-> revisar) para proteger CA1
            if conf_dec < self.confidence_threshold or estado_ganador == "sin_info":
                criterios[c] = CriterioEvaluado(
                    estado="sin_info", evidencia=None, confianza=conf_dec
                )
            else:
                criterios[c] = CriterioEvaluado(
                    estado=estado_ganador,
                    evidencia=oracion_ganadora,
                    confianza=conf_dec,
                )

        criterios = aplicar_guardias_deterministas(
            criterios=criterios,
            sexo_biologico_codigo=sexo_codigo,
            texto_anonimizado=texto_anon,
        )

        return construir_salida_estandar(
            nota_row=nota_row,
            criterios=criterios,
            usage_meta={
                "model": self.model,
                "decision_calls": llamadas,
                "confidence_threshold": self.confidence_threshold,
            },
        )


def crear_extractor_drex(
    decision_client: Optional[Callable[..., Dict[str, float]]] = None,
) -> DrexExtractor:
    """Crea el extractor DREX usando NACE_API_KEY directo o OpenRouter."""
    nace_key = env_str("NACE_API_KEY", "")
    openrouter_key = env_str("OPENROUTER_API_KEY", "")
    threshold = env_float("DREX_CONFIDENCE_THRESHOLD", 0.65)

    if nace_key:
        base_url = env_str("DREX_BASE_URL", "https://api.nace.ai/v1")
        model = env_str("DREX_MODEL", "drex-v2.0")
        api_key = nace_key
    else:
        base_url = env_str("DREX_BASE_URL", "https://openrouter.ai/api/v1")
        model = env_str("DREX_MODEL", "nace/drex-v2.0")
        api_key = openrouter_key

    return DrexExtractor(
        base_url=base_url,
        api_key=api_key,
        model=model,
        confidence_threshold=threshold,
        decision_client=decision_client,
    )
