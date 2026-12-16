"""Baseline simple basado en palabras clave (R8).

Implementación deliberadamente sencilla (búsqueda básica de palabras clave y
números sin manejo fino de negaciones ni aritmética de fechas) para servir como
referencia honesta contra los modelos de Cristi (Mammoth-1, Qwen, ChatGPT).

Cumple igualmente con anonimización previa (CA3), citas literales (CA2),
motor de decisión (R4/R5) y aviso ≤ 60 palabras (CA6).
"""

from __future__ import annotations

import re
from typing import Dict, Optional

from src.anonymizer import anonimizar_texto
from src.rules import (
    CriterioEvaluado,
    decidir_resultado,
    detectar_codigo_cie10,
    embarazo_no_aplica,
    generar_aviso_medico,
)


EDAD_RE = re.compile(r"\b(\d{2,3})\s*años\b", re.IGNORECASE)
HBA1C_RE = re.compile(
    r"(?:HbA1c|hemoglobina\s+glicosilada)[^0-9]{0,12}(\d{1,2}[.,]\d)",
    re.IGNORECASE,
)
VFG_RE = re.compile(
    r"VFG[^0-9]{0,18}(\d{1,3})\s*mL/min",
    re.IGNORECASE,
)


def _match_span(pattern: re.Pattern[str], texto: str) -> Optional[re.Match[str]]:
    return pattern.search(texto)


def evaluar_nota_baseline(
    nota_row: Dict[str, str],
    ya_anonimizada: bool = True,
) -> Dict[str, object]:
    """Evalúa una nota clínica usando reglas simples de palabras clave."""
    texto_raw = nota_row["texto"]
    if ya_anonimizada:
        texto = texto_raw
        pii_ocultas = int(nota_row.get("pii_detectada_y_oculta", 0) or 0)
    else:
        anon_res = anonimizar_texto(texto_raw, usar_regex=True, usar_ner=True)
        texto = anon_res.texto_anonimizado
        pii_ocultas = anon_res.total_ocultos

    sexo_codigo = str(nota_row.get("sexo_biologico_codigo", "")).strip()
    criterios: Dict[str, CriterioEvaluado] = {}

    # 1. Edad (número + 'años')
    m_edad = _match_span(EDAD_RE, texto)
    edad_val: Optional[int] = None
    if m_edad:
        edad_val = int(m_edad.group(1))
        estado_edad = "cumple" if 40 <= edad_val <= 75 else "no_cumple"
        criterios["edad"] = CriterioEvaluado(estado=estado_edad, evidencia=m_edad.group(0))
    else:
        criterios["edad"] = CriterioEvaluado(estado="sin_info", evidencia=None)

    # 2. Diagnóstico (keyword simple: busca 'diabetes mellitus tipo 2' / 'DM2' sin calcular fechas)
    m_dm2 = re.search(r"Diabetes mellitus tipo 2|diabetes tipo 2|\bDM2\b", texto, re.IGNORECASE)
    m_dm1 = re.search(r"Diabetes mellitus tipo 1|diabetes tipo 1|\bDM1\b", texto, re.IGNORECASE)
    if m_dm2:
        criterios["diagnostico"] = CriterioEvaluado(estado="cumple", evidencia=m_dm2.group(0))
    elif m_dm1:
        criterios["diagnostico"] = CriterioEvaluado(estado="no_cumple", evidencia=m_dm1.group(0))
    else:
        criterios["diagnostico"] = CriterioEvaluado(estado="sin_info", evidencia=None)

    # 3. HbA1c
    m_hba1c = _match_span(HBA1C_RE, texto)
    if m_hba1c:
        val = float(m_hba1c.group(1).replace(",", "."))
        estado_hb = "cumple" if 7.5 <= val <= 10.0 else "no_cumple"
        criterios["hba1c"] = CriterioEvaluado(estado=estado_hb, evidencia=m_hba1c.group(0))
    else:
        criterios["hba1c"] = CriterioEvaluado(estado="sin_info", evidencia=None)

    # 4. Embarazo (regla demográfica + keyword simple 'embarazo' sin manejo fino de negaciones)
    if embarazo_no_aplica(sexo_codigo, edad_val):
        ev_demo = m_edad.group(0) if m_edad else None
        criterios["embarazo"] = CriterioEvaluado(estado="no_aplica", evidencia=ev_demo)
    else:
        m_emb = re.search(r"embarazo|embarazada|gestaci[oó]n", texto, re.IGNORECASE)
        if m_emb:
            # Regla ingenua de palabras clave: si aparece la palabra 'embarazo', marca cumple
            criterios["embarazo"] = CriterioEvaluado(estado="cumple", evidencia=m_emb.group(0))
        else:
            criterios["embarazo"] = CriterioEvaluado(estado="sin_info", evidencia=None)

    # 5. Renal (VFG < 30 mL/min)
    m_vfg = _match_span(VFG_RE, texto)
    if m_vfg:
        vfg = int(m_vfg.group(1))
        estado_ren = "cumple" if vfg < 30 else "no_cumple"
        criterios["renal"] = CriterioEvaluado(estado=estado_ren, evidencia=m_vfg.group(0))
    else:
        criterios["renal"] = CriterioEvaluado(estado="sin_info", evidencia=None)

    # 6. Insulina (regla ingenua de palabras clave: si aparece 'insulina', marca cumple!)
    m_ins = re.search(r"insulina", texto, re.IGNORECASE)
    if m_ins:
        criterios["insulina"] = CriterioEvaluado(estado="cumple", evidencia=m_ins.group(0))
    else:
        criterios["insulina"] = CriterioEvaluado(estado="sin_info", evidencia=None)

    # 7. Otro estudio (regla ingenua: si aparece 'estudio', marca cumple sin revisar fechas ni negación)
    m_est = re.search(r"estudios?\s+cl[ií]nicos?|estudio\s+[A-Z0-9-]+|particip[oó]\s+en\s+un\s+estudio", texto, re.IGNORECASE)
    if m_est:
        criterios["otro_estudio"] = CriterioEvaluado(estado="cumple", evidencia=m_est.group(0))
    else:
        criterios["otro_estudio"] = CriterioEvaluado(estado="sin_info", evidencia=None)

    resultado = decidir_resultado(criterios)
    codigo_cie10 = detectar_codigo_cie10(
        texto_nota=texto,
        diagnostico_estado=criterios["diagnostico"].estado,
        evidencia_dx=criterios["diagnostico"].evidencia,
    )
    aviso = generar_aviso_medico(
        paciente_id=nota_row["paciente_id"],
        resultado=resultado,
        criterios=criterios,
        codigo_cie10=codigo_cie10,
    )

    return {
        "nota_id": nota_row["nota_id"],
        "paciente_id": nota_row["paciente_id"],
        "medico_id": nota_row["medico_id"],
        "codigo_cie10": codigo_cie10,
        "resultado": resultado,
        "criterios": {k: v.to_dict() for k, v in criterios.items()},
        "aviso_medico": aviso,
        "aviso_palabras": len(aviso.split()) if aviso else 0,
        "estado_medico": "pendiente" if aviso else "no_aplica",
        "pii_detectada_y_oculta": pii_ocultas,
    }
