"""Utilidades compartidas por todos los extractores externos/locales (CA2, CA3, R4–R7)."""

from __future__ import annotations

import re
from datetime import date
from typing import Dict, List, Optional

from src.anonymizer import anonimizar_texto, detectar_pii_residual
from src.rules import (
    CRITERIOS_TODOS,
    DM1_TEXT_RE,
    DM2_TEXT_RE,
    ESTADOS_CRITERIO_VALIDOS,
    FECHA_REFERENCIA,
    CriterioEvaluado,
    decidir_resultado,
    detectar_codigo_cie10,
    dividir_oraciones_literales,
    embarazo_no_aplica,
    generar_aviso_medico,
    verificar_cita_literal,
)


MESES_ES = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

EDAD_NUM_RE = re.compile(r"\b(\d{2,3})\s*años\b", re.IGNORECASE)
HBA1C_NUM_RE = re.compile(
    r"(?:HbA1c|hemoglobina\s+glicosilada)[^0-9]{0,12}(\d{1,2}[.,]\d)",
    re.IGNORECASE,
)
VFG_NUM_RE = re.compile(r"VFG[^0-9]{0,18}(\d{1,3})\s*mL/min", re.IGNORECASE)
MES_ANIO_RE = re.compile(
    r"\b(" + "|".join(MESES_ES.keys()) + r")\s+de\s+(20\d{2}|19\d{2})\b",
    re.IGNORECASE,
)
SOLO_ANIO_RE = re.compile(r"\b(?:en|desde)\s+(20\d{2}|19\d{2})\b", re.IGNORECASE)


class PrivacyViolationError(RuntimeError):
    """Error bloqueante si un payload saliente hacia un modelo externo contiene PII (CA3)."""


def preparar_texto_seguro(
    nota_row: Dict[str, str],
    ya_anonimizada: bool = True,
) -> Tuple_SafeText:
    """Asegura texto anonimizado y bloquea cualquier PII antes de salir (CA3)."""
    texto = nota_row["texto"]
    if not ya_anonimizada:
        texto = anonimizar_texto(texto, usar_regex=True, usar_ner=True).texto_anonimizado

    residual = detectar_pii_residual(texto, usar_ner=True)
    if residual:
        raise PrivacyViolationError(
            f"CA3 BLOCKED: Se detectó PII residual antes de enviar a modelo externo: {residual}"
        )
    oraciones = dividir_oraciones_literales(texto)
    return texto, oraciones


Tuple_SafeText = tuple[str, List[str]]


def validar_payload_sin_pii(payload_texto: str) -> None:
    """Guardia dura pre-HTTP: impide enviar cualquier payload que contenga PII (CA3)."""
    residual = detectar_pii_residual(payload_texto, usar_ner=False)
    if residual:
        raise PrivacyViolationError(
            f"CA3 BLOCKED: Payload saliente contiene PII: {residual}"
        )


def formatear_oraciones_numeradas(oraciones: List[str]) -> str:
    """Formatea oraciones con índices [0], [1], ... para evitar parafraseo (CA2)."""
    return "\n".join(f"[{idx}] {sent}" for idx, sent in enumerate(oraciones))


def resolver_evidencia_literal(
    oraciones: List[str],
    oracion_id: Optional[int],
    evidencia_raw: Optional[str],
    texto_anonimizado: str,
) -> Optional[str]:
    """Garantiza que la evidencia sea siempre un substring literal exacto de la nota (CA2)."""
    if isinstance(oracion_id, int) and 0 <= oracion_id < len(oraciones):
        candidata = oraciones[oracion_id]
        if verificar_cita_literal(candidata, texto_anonimizado):
            return candidata

    if evidencia_raw:
        limpia = evidencia_raw.strip()
        if verificar_cita_literal(limpia, texto_anonimizado):
            return limpia
        # Rescate: buscar la oración que contiene las palabras principales si hubo alteración menor
        for sent in oraciones:
            if limpia.lower() in sent.lower():
                return sent

    return None


def _parsear_fecha_en_texto(texto: str) -> Optional[date]:
    """Extrae fecha (mes y año, o solo año) desde una oración clínica."""
    m = MES_ANIO_RE.search(texto)
    if m:
        mes = MESES_ES[m.group(1).lower()]
        anio = int(m.group(2))
        return date(anio, mes, 15)
    m_anio = SOLO_ANIO_RE.search(texto)
    if m_anio:
        return date(int(m_anio.group(1)), 6, 15)
    return None


def aplicar_guardias_deterministas(
    criterios: Dict[str, CriterioEvaluado],
    sexo_biologico_codigo: str,
    texto_anonimizado: str,
) -> Dict[str, CriterioEvaluado]:
    """Refuerza exactitud en rangos numéricos, fechas (2026-12-16) y regla demográfica N°231."""
    # 1. Edad numérica exacta si la cita trae el número
    edad_val: Optional[int] = None
    ev_edad = criterios["edad"].evidencia or ""
    m_edad = EDAD_NUM_RE.search(ev_edad) or EDAD_NUM_RE.search(texto_anonimizado)
    if m_edad:
        edad_val = int(m_edad.group(1))
        if criterios["edad"].evidencia is None:
            criterios["edad"].evidencia = m_edad.group(0)
        criterios["edad"].estado = "cumple" if 40 <= edad_val <= 75 else "no_cumple"

    # 2. Embarazo: regla demográfica N°231 (hombre o > 50 años => no_aplica)
    if embarazo_no_aplica(sexo_biologico_codigo, edad_val):
        ev_demo = criterios["edad"].evidencia
        criterios["embarazo"] = CriterioEvaluado(estado="no_aplica", evidencia=ev_demo)

    # 3. HbA1c numérico exacto (7,5 % a 10,0 %)
    ev_hb = criterios["hba1c"].evidencia or ""
    m_hb = HBA1C_NUM_RE.search(ev_hb)
    if m_hb:
        val_hb = float(m_hb.group(1).replace(",", "."))
        criterios["hba1c"].estado = "cumple" if 7.5 <= val_hb <= 10.0 else "no_cumple"

    # 4. Función renal (VFG < 30 mL/min => insuficiencia renal grave => cumple exclusión)
    ev_ren = criterios["renal"].evidencia or ""
    m_vfg = VFG_NUM_RE.search(ev_ren)
    if m_vfg:
        vfg = int(m_vfg.group(1))
        criterios["renal"].estado = "cumple" if vfg < 30 else "no_cumple"

    # 5. Fecha de diagnóstico DM2 (≥ 1 año respecto a 2026-12-16, verificación bidireccional)
    ev_dx = criterios["diagnostico"].evidencia or ""
    if ev_dx and DM2_TEXT_RE.search(ev_dx) and not DM1_TEXT_RE.search(ev_dx):
        fecha_dx = _parsear_fecha_en_texto(ev_dx)
        if fecha_dx is not None:
            dias = (FECHA_REFERENCIA - fecha_dx).days
            criterios["diagnostico"].estado = "cumple" if dias >= 365 else "no_cumple"

    # 6. Ventana de 6 meses para otro estudio (terminó hace > 183 días => no_cumple)
    ev_est = criterios["otro_estudio"].evidencia or ""
    if ev_est and re.search(r"termin[oó]|finaliz[oó]", ev_est, re.IGNORECASE):
        fecha_fin = _parsear_fecha_en_texto(ev_est)
        if fecha_fin is not None:
            dias_fin = (FECHA_REFERENCIA - fecha_fin).days
            criterios["otro_estudio"].estado = "cumple" if dias_fin <= 183 else "no_cumple"

    # 7. Garantía R2 / CA2: todo cumple/no_cumple exige cita literal no nula y válida
    for c in CRITERIOS_TODOS:
        if criterios[c].estado not in ESTADOS_CRITERIO_VALIDOS:
            criterios[c] = CriterioEvaluado(estado="sin_info", evidencia=None)
        elif criterios[c].estado in {"cumple", "no_cumple"} and not criterios[c].evidencia:
            criterios[c] = CriterioEvaluado(estado="sin_info", evidencia=None)
        elif criterios[c].evidencia and not verificar_cita_literal(criterios[c].evidencia, texto_anonimizado):
            criterios[c] = CriterioEvaluado(estado="sin_info", evidencia=None)

    return criterios


def construir_salida_estandar(
    nota_row: Dict[str, str],
    criterios: Dict[str, CriterioEvaluado],
    usage_meta: Optional[Dict[str, object]] = None,
    texto_anonimizado: Optional[str] = None,
    pii_detectada_y_oculta: Optional[int] = None,
) -> Dict[str, object]:
    """Empaqueta la salida estándar de Cristi (R4, R5, R7, CA6, CIE-10 E11)."""
    resultado = decidir_resultado(criterios)
    texto_ref = texto_anonimizado if texto_anonimizado is not None else nota_row.get("texto", "")
    codigo_cie10 = detectar_codigo_cie10(
        texto_nota=texto_ref,
        diagnostico_estado=criterios["diagnostico"].estado,
        evidencia_dx=criterios["diagnostico"].evidencia,
    )
    aviso = generar_aviso_medico(
        paciente_id=nota_row["paciente_id"],
        resultado=resultado,
        criterios=criterios,
        codigo_cie10=codigo_cie10,
    )
    pii_count = (
        pii_detectada_y_oculta
        if pii_detectada_y_oculta is not None
        else int(nota_row.get("pii_detectada_y_oculta", 0) or 0)
    )

    salida: Dict[str, object] = {
        "nota_id": nota_row["nota_id"],
        "paciente_id": nota_row["paciente_id"],
        "medico_id": nota_row["medico_id"],
        "codigo_cie10": codigo_cie10,
        "resultado": resultado,
        "criterios": {k: v.to_dict() for k, v in criterios.items()},
        "aviso_medico": aviso,
        "aviso_palabras": len(aviso.split()) if aviso else 0,
        "estado_medico": "pendiente" if aviso else "no_aplica",
        "pii_detectada_y_oculta": pii_count,
    }
    if usage_meta:
        salida["usage"] = usage_meta
    return salida
