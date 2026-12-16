"""Conector probabilístico nativo para Baseten Mammoth-1 (`baseten/mammoth-1`) vía OpenRouter.

Usa el endpoint nativo `POST https://openrouter.ai/api/v1/decisions`, evaluando en
UNA SOLA llamada por nota (un solo forward pass):
- Los 7 criterios (`cumple`, `no_cumple`, `sin_info`) con probabilidades calibradas.
- El retrieval de la oración literal exacta (`CA2 = 100 %`) por opción múltiple sobre
  las oraciones de la nota anonimizada (+ opción `none`).
- Regla R5: si la confianza calibrada está bajo `MAMMOTH_CONFIDENCE_THRESHOLD`, el
  criterio se deriva a `sin_info` (llevando el paciente a `revisar`, protegiendo CA1).
- Guardias deterministas en Python para rangos numéricos, fechas (`2026-12-16`) y N°231.
"""

from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional

import requests

from src.config import cargar_config_modelos, env_float, env_str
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
    describir_sexo_n231,
    embarazo_no_aplica,
)


CRITERIOS_DECISION_PROMPT: Dict[str, Dict[str, str]] = {
    "edad": {
        "cumple": "La nota indica que el paciente tiene entre 40 y 75 años (inclusive).",
        "no_cumple": "La nota indica que el paciente es menor de 40 años o mayor de 75 años.",
        "sin_info": "La nota no menciona la edad del paciente.",
    },
    "diagnostico": {
        "cumple": (
            f"La nota indica diabetes mellitus tipo 2 (DM2) diagnosticada hace 1 año o más "
            f"respecto a {FECHA_REFERENCIA.isoformat()} (es decir, en diciembre de 2025 o antes)."
        ),
        "no_cumple": (
            f"La nota indica diabetes tipo 1 (DM1) o diabetes tipo 2 diagnosticada hace menos "
            f"de 1 año respecto a {FECHA_REFERENCIA.isoformat()} (es decir, durante 2026)."
        ),
        "sin_info": "La nota no menciona diagnóstico de diabetes o no indica cuándo fue diagnosticada.",
    },
    "hba1c": {
        "cumple": "La nota reporta HbA1c (hemoglobina glicosilada) entre 7,5 % y 10,0 % (inclusive).",
        "no_cumple": "La nota reporta HbA1c menor a 7,5 % o mayor a 10,0 %.",
        "sin_info": "La nota no reporta ningún valor de HbA1c ni hemoglobina glicosilada.",
    },
    "embarazo": {
        "cumple": "La nota indica que la paciente está actualmente embarazada o en gestación.",
        "no_cumple": "La nota indica test de embarazo negativo o niega embarazo.",
        "sin_info": "La nota no menciona embarazo ni test de embarazo.",
    },
    "renal": {
        "cumple": "La nota indica insuficiencia renal grave o VFG menor de 30 mL/min.",
        "no_cumple": "La nota indica VFG de 30 mL/min o más, o función renal conservada/normal.",
        "sin_info": "La nota no menciona función renal ni valor de VFG.",
    },
    "insulina": {
        "cumple": "La nota indica que el paciente usa insulina actualmente (ej. insulina glargina, NPH, rápida).",
        "no_cumple": "La nota indica explícitamente que no usa insulina o dice 'sin insulina'.",
        "sin_info": "La nota no menciona insulina (ni su uso ni su ausencia).",
    },
    "otro_estudio": {
        "cumple": (
            f"La nota indica que participa actualmente en otro estudio clínico o terminó uno "
            f"en los últimos 6 meses respecto a {FECHA_REFERENCIA.isoformat()} (desde junio de 2026)."
        ),
        "no_cumple": (
            f"La nota indica que no participa en otros estudios clínicos o que participó en uno "
            f"que terminó hace más de 6 meses respecto a {FECHA_REFERENCIA.isoformat()} (antes de junio de 2026)."
        ),
        "sin_info": "La nota no menciona si participa o no en otros estudios clínicos.",
    },
}

TEMAS_CITA = {
    "edad": "la edad del paciente en años",
    "diagnostico": "el diagnóstico de diabetes (tipo 1 o tipo 2) y su fecha",
    "hba1c": "el valor de HbA1c o hemoglobina glicosilada",
    "embarazo": "embarazo o test de embarazo",
    "renal": "la función renal o valor de VFG",
    "insulina": "el uso o ausencia de insulina",
    "otro_estudio": "la participación en otros estudios clínicos",
}


def _construir_preguntas_batch(
    oraciones: List[str],
    criterios_activos: List[str],
) -> Dict[str, Dict[str, object]]:
    """Construye en un solo dict todas las preguntas de decisión y de retrieval literal."""
    questions: Dict[str, Dict[str, object]] = {}
    for c in criterios_activos:
        questions[f"dec_{c}"] = {
            "type": "choice",
            "criteria": CRITERIOS_DECISION_PROMPT[c],
        }
        cita_criteria = {
            str(idx): f"La oración que menciona {TEMAS_CITA[c]} es: {sent}"
            for idx, sent in enumerate(oraciones)
        }
        cita_criteria["none"] = f"Ninguna oración de la nota menciona {TEMAS_CITA[c]}."
        questions[f"cita_{c}"] = {
            "type": "choice",
            "criteria": cita_criteria,
        }
    return questions


def _llamar_decisions_api(
    base_url: str,
    api_key: str,
    model: str,
    state: str,
    questions: Dict[str, Dict[str, object]],
    timeout: int = 60,
) -> Dict[str, object]:
    """Llama a `POST /api/v1/decisions` de OpenRouter para `baseten/mammoth-1`."""
    validar_payload_sin_pii(state)

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if "openrouter.ai" in base_url:
        headers["HTTP-Referer"] = "https://bitbucket.org/proyectos_ateufel/cristi"
        headers["X-Title"] = "Cristi Clinical Trial Matcher (Mammoth-1)"

    url = base_url.rstrip("/") + "/decisions"
    payload = {
        "model": model,
        "state": state,
        "questions": questions,
    }
    for intento in range(4):
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        if resp.status_code in {429, 502, 503, 504} and intento < 3:
            time.sleep(2 * (intento + 1))
            continue
        if not resp.ok:
            raise RuntimeError(f"HTTP {resp.status_code} en {url} (model={model}): {resp.text[:500]}")
        return resp.json()
    raise RuntimeError(f"Error HTTP transitorio persistente en {url} (model={model})")


class MammothExtractor:
    """Extractor probabilístico en 1 llamada batch usando `baseten/mammoth-1`."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str = "baseten/mammoth-1",
        confidence_threshold: float = 0.65,
        decision_client: Optional[Callable[..., Dict[str, object]]] = None,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.confidence_threshold = confidence_threshold
        self._call = decision_client or _llamar_decisions_api

    def evaluar_nota(
        self,
        nota_row: Dict[str, str],
        ya_anonimizada: bool = True,
    ) -> Dict[str, object]:
        is_local = "localhost" in self.base_url or "127.0.0.1" in self.base_url
        if not self.api_key and not is_local and self._call is _llamar_decisions_api:
            raise RuntimeError(
                "Falta OPENROUTER_API_KEY para 'mammoth' (`baseten/mammoth-1`). Configura `.env`."
            )

        texto_anon, oraciones = preparar_texto_seguro(nota_row, ya_anonimizada=ya_anonimizada)
        sexo_codigo = str(nota_row.get("sexo_biologico_codigo", "")).strip()
        sexo_txt = describir_sexo_n231(sexo_codigo)

        criterios: Dict[str, CriterioEvaluado] = {}
        criterios_activos: List[str] = []
        for c in CRITERIOS_TODOS:
            if c == "embarazo" and embarazo_no_aplica(sexo_codigo, None):
                criterios[c] = CriterioEvaluado(estado="no_aplica", evidencia=None, confianza=1.0)
            else:
                criterios_activos.append(c)

        state = (
            f"Fecha de referencia: {FECHA_REFERENCIA.isoformat()}\n"
            f"Sexo biológico (N°231): {sexo_txt}\n"
            f"Nota clínica anonimizada:\n{texto_anon}"
        )
        questions = _construir_preguntas_batch(oraciones, criterios_activos)

        raw = self._call(
            base_url=self.base_url,
            api_key=self.api_key,
            model=self.model,
            state=state,
            questions=questions,
        )
        answers = raw.get("answers", {})
        assert isinstance(answers, dict)

        for c in criterios_activos:
            ans_dec = answers.get(f"dec_{c}", {})
            ans_cita = answers.get(f"cita_{c}", {})

            estado = str(ans_dec.get("choice", "sin_info"))
            probs_dec = ans_dec.get("probabilities", {})
            prob_ganadora = float(probs_dec.get(estado, ans_dec.get("confidence", 0.0)))

            cita_choice = str(ans_cita.get("choice", "none"))
            evidencia: Optional[str] = None
            if cita_choice.isdigit():
                idx = int(cita_choice)
                if 0 <= idx < len(oraciones):
                    evidencia = oraciones[idx]

            # Regla R5: ante baja probabilidad calibrada o falta de cita, derivar a sin_info (-> revisar)
            if estado == "sin_info" or prob_ganadora < self.confidence_threshold or evidencia is None:
                criterios[c] = CriterioEvaluado(
                    estado="sin_info",
                    evidencia=None,
                    confianza=prob_ganadora,
                )
            else:
                criterios[c] = CriterioEvaluado(
                    estado=estado,
                    evidencia=evidencia,
                    confianza=prob_ganadora,
                )

        criterios = aplicar_guardias_deterministas(
            criterios=criterios,
            sexo_biologico_codigo=sexo_codigo,
            texto_anonimizado=texto_anon,
        )

        usage = raw.get("usage", {})
        p_tok = int(usage.get("input_tokens", 0)) if isinstance(usage, dict) else 0
        if is_local:
            costo = 0.0
        elif isinstance(usage, dict) and usage.get("cost") is not None:
            costo = round(float(usage["cost"]), 6)
        else:
            costo = round((p_tok * 0.10) / 1_000_000, 6)

        return construir_salida_estandar(
            nota_row=nota_row,
            criterios=criterios,
            texto_anonimizado=texto_anon,
            usage_meta={
                "model": raw.get("model", self.model),
                "input_tokens": p_tok,
                "costo_usd": costo,
                "confidence_threshold": self.confidence_threshold,
            },
        )


def crear_extractor_mammoth(
    decision_client: Optional[Callable[..., Dict[str, object]]] = None,
) -> MammothExtractor:
    """Crea el extractor Mammoth-1 leyendo config/models.json (y MAMMOTH_BASE_URL opcional)."""
    cfg = cargar_config_modelos().get("mammoth", {})
    base_url = env_str("MAMMOTH_BASE_URL", str(cfg.get("base_url", "https://openrouter.ai/api/v1")))
    model = str(cfg.get("model_id", "baseten/mammoth-1"))
    api_key = env_str("OPENROUTER_API_KEY", "")
    threshold = env_float("MAMMOTH_CONFIDENCE_THRESHOLD", float(cfg.get("confidence_threshold", 0.65)))
    return MammothExtractor(
        base_url=base_url,
        api_key=api_key,
        model=model,
        confidence_threshold=threshold,
        decision_client=decision_client,
    )
