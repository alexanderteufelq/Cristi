"""Reglas deterministas de EST-01, Norma Técnica N°231, citas literales y avisos al médico.

Este módulo es la columna vertebral compartida por todos los extractores (baseline,
Qwen, DREX, LLM de pago), garantizando por construcción:
- CA2: verificación literal exacta de citas (cita in texto).
- R4 / R5: clasificación determinista conservadora (candidato / no_candidato / revisar).
- R7 / CA6: aviso al médico ≤ 60 palabras, solo PAC-###, sin PII y con estado del médico.
- Estándares MINSAL: Norma Técnica N°231 (UTF-8 BOM, ';') y CIE-10 E11.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from src.anonymizer import detectar_pii_residual


FECHA_REFERENCIA = date(2026, 12, 16)
CIE10_DM2 = "E11"

CRITERIOS_INCLUSION = ("edad", "diagnostico", "hba1c")
CRITERIOS_EXCLUSION = ("embarazo", "renal", "insulina", "otro_estudio")
CRITERIOS_TODOS = CRITERIOS_INCLUSION + CRITERIOS_EXCLUSION

ESTADOS_CRITERIO_VALIDOS = {"cumple", "no_cumple", "sin_info", "no_aplica"}
RESULTADOS_VALIDOS = {"candidato", "no_candidato", "revisar"}
ESTADOS_MEDICO_VALIDOS = {"pendiente", "visto", "acepto_evaluar", "descarto"}

ETIQUETAS_LEGIBLES = {
    "edad": "edad (40-75)",
    "diagnostico": "DM2 ≥1 año (E11)",
    "hba1c": "HbA1c (7,5-10%)",
    "embarazo": "embarazo",
    "renal": "IR grave (VFG<30)",
    "insulina": "insulina",
    "otro_estudio": "otro estudio (6m)",
}


@dataclass
class CriterioEvaluado:
    """Resultado estructurado de un criterio individual."""

    estado: str  # cumple | no_cumple | sin_info | no_aplica
    evidencia: Optional[str] = None
    confianza: Optional[float] = None

    def to_dict(self) -> Dict[str, object]:
        out: Dict[str, object] = {
            "estado": self.estado,
            "evidencia": self.evidencia,
        }
        if self.confianza is not None:
            out["confianza"] = round(self.confianza, 4)
        return out


@dataclass
class RegistroAvisoMedico:
    """Registro auditable de un aviso al médico tratante (R7)."""

    nota_id: str
    paciente_id: str
    medico_id: str
    resultado: str
    aviso_texto: str
    estado_medico: str = "pendiente"
    actualizado_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )

    def actualizar_estado(self, nuevo_estado: str) -> None:
        if nuevo_estado not in ESTADOS_MEDICO_VALIDOS:
            raise ValueError(f"Estado médico inválido: {nuevo_estado}")
        self.estado_medico = nuevo_estado
        self.actualizado_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")


def cargar_catalogo_n231(ruta_csv: Path) -> Dict[str, str]:
    """Lee una tabla oficial de la Norma Técnica N°231 (UTF-8 con BOM, separador ';')."""
    catalogo: Dict[str, str] = {}
    with ruta_csv.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=";")
        for row in reader:
            codigo = (row.get("Código") or row.get("Codigo") or "").strip()
            valor = (row.get("Valor") or "").strip()
            if codigo:
                catalogo[codigo] = valor
    return catalogo


def cargar_catalogos_n231(
    base_dir: Path = Path("data/raw/codigos_n231"),
) -> Dict[str, Dict[str, str]]:
    """Carga tipo_identificador y sexo_biologico desde data/raw/codigos_n231/."""
    return {
        "tipo_identificador": cargar_catalogo_n231(base_dir / "tipo_identificador_v1.0.0.csv"),
        "sexo_biologico": cargar_catalogo_n231(base_dir / "sexo_biologico_v1.0.0.csv"),
    }


def dividir_oraciones_literales(texto: str) -> List[str]:
    """Divide una nota en oraciones conservando exactamente los substrings literales (CA2).

    Cada elemento devuelto cumple `oracion in texto == True`.
    """
    oraciones: List[str] = []
    # Cortar tras punto/signo seguido de espacio (evitando cortar abreviaciones tipo 'Dr.')
    inicio = 0
    for match in re.finditer(r"(?<!\bDr)(?<!\bDra)(?<!\bSr)(?<!\bSra)[.!?]+(?=\s+|$)", texto):
        fin = match.end()
        fragmento = texto[inicio:fin].strip()
        if fragmento:
            oraciones.append(fragmento)
        inicio = fin
    resto = texto[inicio:].strip()
    if resto:
        oraciones.append(resto)
    return oraciones


def verificar_cita_literal(cita: Optional[str], texto_nota: str) -> bool:
    """CA2 / R3: comprueba que una cita aparezca literalmente (substring exacto) en la nota."""
    if cita is None or cita == "":
        return True
    return cita in texto_nota


def embarazo_no_aplica(sexo_biologico_codigo: str | int, edad: Optional[int]) -> bool:
    """Regla EST-01: embarazo es no_aplica si es hombre (código N°231 = 1) o tiene > 50 años."""
    if str(sexo_biologico_codigo).strip() == "1":
        return True
    if edad is not None and edad > 50:
        return True
    return False


def decidir_resultado(criterios: Dict[str, CriterioEvaluado]) -> str:
    """Motor de decisión determinista según R4 y R5.

    - no_candidato: alguna inclusión es no_cumple O alguna exclusión es cumple.
    - candidato: las 3 inclusiones son cumple Y las 4 exclusiones son no_cumple o no_aplica.
    - revisar: cualquier otro caso (al menos un criterio en sin_info sin descartantes).
    """
    for c in CRITERIOS_INCLUSION:
        if criterios[c].estado == "no_cumple":
            return "no_candidato"

    for c in CRITERIOS_EXCLUSION:
        if criterios[c].estado == "cumple":
            return "no_candidato"

    todas_inc_ok = all(criterios[c].estado == "cumple" for c in CRITERIOS_INCLUSION)
    todas_exc_ok = all(
        criterios[c].estado in {"no_cumple", "no_aplica"} for c in CRITERIOS_EXCLUSION
    )
    if todas_inc_ok and todas_exc_ok:
        return "candidato"

    return "revisar"


def generar_aviso_medico(
    paciente_id: str,
    resultado: str,
    criterios: Dict[str, CriterioEvaluado],
    codigo_cie10: Optional[str] = CIE10_DM2,
) -> Optional[str]:
    """Genera el aviso breve al médico tratante (R7 / CA6: ≤ 60 palabras, solo PAC-###, sin PII).

    Para 'no_candidato' devuelve None (no genera aviso de candidatura).
    """
    if resultado == "no_candidato":
        return None

    cumplidos = [
        ETIQUETAS_LEGIBLES[c]
        for c in CRITERIOS_INCLUSION
        if criterios[c].estado == "cumple"
    ]
    sin_exclusiones = [
        ETIQUETAS_LEGIBLES[c]
        for c in CRITERIOS_EXCLUSION
        if criterios[c].estado == "no_cumple"
    ]
    faltantes = [
        ETIQUETAS_LEGIBLES[c]
        for c in CRITERIOS_TODOS
        if criterios[c].estado == "sin_info"
    ]

    encabezado_estado = (
        "posible candidato para EST-01"
        if resultado == "candidato"
        else "requiere revisión para EST-01"
    )
    cie_tag = f" ({codigo_cie10})" if codigo_cie10 else ""

    partes = [f"{paciente_id}: {encabezado_estado}{cie_tag}."]
    if cumplidos:
        partes.append("Cumple: " + ", ".join(cumplidos) + ".")
    if sin_exclusiones:
        partes.append("Descartado: " + ", ".join(sin_exclusiones) + ".")
    if faltantes:
        partes.append("Falta verificar: " + ", ".join(faltantes) + ".")
    partes.append("Decisión sujeta al médico.")

    aviso = " ".join(partes)

    # Garantía dura CA6: máximo 60 palabras y cero PII
    palabras = aviso.split()
    if len(palabras) > 60:
        aviso = " ".join(palabras[:59]) + "."

    assert len(aviso.split()) <= 60, f"Aviso excede 60 palabras: {len(aviso.split())}"
    assert detectar_pii_residual(aviso) == [], f"PII detectada en aviso: {aviso}"
    return aviso
