"""Anonimizador local en dos capas (Regex + Safeguard NER spaCy) para notas clínicas (R6 / CA3).

Capa 1 (Regex determinista):
  Oculta correos electrónicos, RUT (incluso con dígito verificador inválido según LEEME.txt),
  teléfonos chilenos y nombres en encabezados/bloques de contacto.

Capa 2 (Safeguard NER local — spaCy es_core_news_lg):
  Se ejecuta localmente sobre el texto resultante de Capa 1 para atrapar nombres propios
  sueltos que se salten las convenciones cubiertas por regex, sin enviar datos a terceros
  y preservando el texto clínico (CA2) y el código anónimo PAC-### (R7).
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# --- Capa 1: Patrones Regex ---
EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
    re.UNICODE,
)

# RUT chileno con o sin puntos y sin exigir DV válido (LEEME.txt)
RUT_CONTEXT_RE = re.compile(
    r"\b(?:RUT|RUN)\s*:?\s*\d{1,2}\.?\d{3}\.?\d{3}\s*-\s*[\dkK]\b",
    re.IGNORECASE | re.UNICODE,
)
RUT_BARE_RE = re.compile(
    r"\b\d{1,2}\.\d{3}\.\d{3}-[\dkK]\b|\b\d{7,8}-[\dkK]\b",
    re.UNICODE,
)

# Teléfonos chilenos (+56 9 XXXX XXXX, +56 2 XXXX XXXX, y móviles/fijos con etiqueta o sin +56)
PHONE_RE = re.compile(
    r"(?:\+?56\s*(?:9|2|[3-7]\d)\s*\d{3,4}[\s-]?\d{4}\b"
    r"|(?<=teléfono\s)\d[\d\s-]{7,12}\d\b"
    r"|(?<=telefono\s)\d[\d\s-]{7,12}\d\b"
    r"|(?<=fono\s)\d[\d\s-]{7,12}\d\b"
    r"|(?<=cel\s)\d[\d\s-]{7,12}\d\b"
    r"|(?<=teléfono:\s)\d[\d\s-]{7,12}\d\b"
    r"|(?<=telefono:\s)\d[\d\s-]{7,12}\d\b"
    r"|(?<=fono:\s)\d[\d\s-]{7,12}\d\b"
    r"|(?<=cel:\s)\d[\d\s-]{7,12}\d\b"
    r"|(?<=llamar al\s)\d[\d\s-]{7,12}\d\b"
    r"|\b9\s?\d{4}[\s-]?\d{4}\b)",
    re.IGNORECASE | re.UNICODE,
)

# Nombres propios en bloques de contacto o encabezados de identificación
NAME_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(Datos de contacto\s*:\s*)"
            r"([A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){1,3})",
            re.UNICODE,
        ),
        r"\1[NOMBRE_OCULTO]",
    ),
    (
        re.compile(
            r"(\b(?:Nombre|Contacto|Paciente)\s*:\s*)"
            r"([A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){1,3})",
            re.UNICODE,
        ),
        r"\1[NOMBRE_OCULTO]",
    ),
    (
        re.compile(
            r"(\b(?:Sr\.|Sra\.|Srta\.|Don|Doña)\s+)"
            r"([A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){0,3})",
            re.UNICODE,
        ),
        r"\1[NOMBRE_OCULTO]",
    ),
]

PLACEHOLDER_RE = re.compile(
    r"\[?[A-Z_]+_OCULTO\]?|PAC-\d+|MED-\d+|NOTA-\d+|EST-\d+"
)

# Palabras clínicas / verbos de inicio de oración que NER no debe enmascarar
NER_ALLOWLIST = {
    "paciente",
    "diabetes",
    "antecedentes",
    "exámenes",
    "examen",
    "función",
    "medicamentos",
    "control",
    "peso",
    "presión",
    "pies",
    "acude",
    "refiere",
    "niega",
    "sin",
    "insulina",
    "metformina",
    "losartán",
    "linagliptina",
    "empagliflozina",
    "atorvastatina",
    "hba1c",
    "vfg",
    "creatinina",
    # Abreviaturas clínicas frecuentes
    "pct",
    "pacte",
    "antec",
    "lab",
    "tto",
    "dx",
    "dm2",
    "dm1",
    "hta",
    "irc",
    "erc",
}


@lru_cache(maxsize=1)
def _load_spacy_ner(model_name: str = "es_core_news_lg"):
    """Carga perezosa del modelo spaCy local (Capa 2)."""
    import spacy

    return spacy.load(model_name)


@dataclass
class AnonymizationResult:
    """Resultado detallado de anonimizar una nota clínica con conteo por capa."""

    texto_anonimizado: str
    conteo_regex: Dict[str, int] = field(default_factory=dict)
    conteo_ner: Dict[str, int] = field(default_factory=dict)

    @property
    def conteo_por_tipo(self) -> Dict[str, int]:
        merged = dict(self.conteo_regex)
        for k, v in self.conteo_ner.items():
            merged[k] = merged.get(k, 0) + v
        return merged

    @property
    def total_regex(self) -> int:
        return sum(self.conteo_regex.values())

    @property
    def total_ner(self) -> int:
        return sum(self.conteo_ner.values())

    @property
    def total_ocultos(self) -> int:
        return self.total_regex + self.total_ner

    @property
    def contenia_pii(self) -> bool:
        return self.total_ocultos > 0


def _aplicar_ner_safeguard(texto: str, model_name: str = "es_core_news_lg") -> Tuple[str, int]:
    """Capa 2: enmascara entidades PER residuales detectadas por spaCy local."""
    nlp = _load_spacy_ner(model_name)
    doc = nlp(texto)

    spans_a_ocultar: List[Tuple[int, int]] = []
    for ent in doc.ents:
        if ent.label_ != "PER":
            continue
        raw = ent.text.strip()
        if not raw or PLACEHOLDER_RE.search(raw):
            continue
        # Ignorar palabras sueltas de la allowlist clínica
        tokens = [w.strip(".,;:").lower() for w in raw.split() if w.strip(".,;:")]
        if not tokens or all(t in NER_ALLOWLIST for t in tokens):
            continue
        # Evitar falsos positivos de una sola palabra común no compuesta al inicio de frase
        if len(tokens) == 1 and tokens[0] in NER_ALLOWLIST:
            continue
        spans_a_ocultar.append((ent.start_char, ent.end_char))

    if not spans_a_ocultar:
        return texto, 0

    # Reemplazar de derecha a izquierda para no desplazar índices
    salida = texto
    for start, end in sorted(spans_a_ocultar, reverse=True):
        salida = salida[:start] + "[NOMBRE_OCULTO]" + salida[end:]

    return salida, len(spans_a_ocultar)


def anonimizar_texto(
    texto: str,
    usar_regex: bool = True,
    usar_ner: bool = True,
    ner_model: str = "es_core_news_lg",
) -> AnonymizationResult:
    """Anonimiza una nota clínica en dos capas locales: Regex (Capa 1) + spaCy NER (Capa 2).

    Preserva intacto el contenido clínico (CA2) y el código anónimo PAC-### (R7).
    """
    conteo_regex: Dict[str, int] = {"email": 0, "rut": 0, "telefono": 0, "nombre": 0}
    conteo_ner: Dict[str, int] = {"nombre_ner": 0}
    salida = texto

    if usar_regex:
        salida, n_email = EMAIL_RE.subn("[EMAIL_OCULTO]", salida)
        conteo_regex["email"] += n_email

        salida, n_rut_ctx = RUT_CONTEXT_RE.subn("RUT [RUT_OCULTO]", salida)
        salida, n_rut_bare = RUT_BARE_RE.subn("[RUT_OCULTO]", salida)
        conteo_regex["rut"] += n_rut_ctx + n_rut_bare

        salida, n_phone = PHONE_RE.subn("[TELEFONO_OCULTO]", salida)
        conteo_regex["telefono"] += n_phone

        for pattern, replacement in NAME_PATTERNS:
            salida, n_name = pattern.subn(replacement, salida)
            conteo_regex["nombre"] += n_name

    if usar_ner:
        salida, n_ner = _aplicar_ner_safeguard(salida, model_name=ner_model)
        conteo_ner["nombre_ner"] += n_ner

    return AnonymizationResult(
        texto_anonimizado=salida,
        conteo_regex=conteo_regex,
        conteo_ner=conteo_ner,
    )


def detectar_pii_residual(texto: str, usar_ner: bool = False) -> List[str]:
    """Audita un texto (prompt, JSON o aviso) en busca de PII residual."""
    hallazgos: List[str] = []

    for m in EMAIL_RE.finditer(texto):
        hallazgos.append(f"email:{m.group(0)}")
    for m in RUT_CONTEXT_RE.finditer(texto):
        hallazgos.append(f"rut:{m.group(0)}")
    for m in RUT_BARE_RE.finditer(texto):
        hallazgos.append(f"rut:{m.group(0)}")
    for m in PHONE_RE.finditer(texto):
        hallazgos.append(f"telefono:{m.group(0)}")
    for pattern, _ in NAME_PATTERNS:
        for m in pattern.finditer(texto):
            hallazgos.append(f"nombre:{m.group(2)}")

    if usar_ner:
        _, n_ner = _aplicar_ner_safeguard(texto)
        if n_ner > 0:
            hallazgos.append(f"nombre_ner:{n_ner}")

    return hallazgos


def anonimizar_csv(
    ruta_entrada: Path = Path("data/raw/notas_clinicas.csv"),
    ruta_salida: Path = Path("data/processed/notas_anonimizadas.csv"),
    ruta_auditoria: Optional[Path] = Path("outputs/anonimizacion_auditoria.json"),
    usar_ner: bool = True,
) -> Dict[str, object]:
    """Genera una copia anonimizada de notas_clinicas.csv y documenta cuánto encontró cada capa."""
    ruta_salida.parent.mkdir(parents=True, exist_ok=True)

    auditoria: Dict[str, object] = {
        "total_notas": 0,
        "notas_con_pii_hibrido": 0,
        "capa_1_regex": {"email": 0, "rut": 0, "telefono": 0, "nombre": 0, "total": 0},
        "capa_2_ner_safeguard_sobre_post_regex": {"nombre_ner": 0, "total": 0},
        "comparativa_aislada_sin_regex": {
            "notas_con_pii_solo_ner": 0,
            "entidades_solo_ner": 0,
        },
    }

    with ruta_entrada.open("r", encoding="utf-8", newline="") as f_in:
        reader = csv.DictReader(f_in)
        fieldnames = list(reader.fieldnames or []) + [
            "pii_ocultas_regex",
            "pii_ocultas_ner",
            "pii_detectada_y_oculta",
        ]

        with ruta_salida.open("w", encoding="utf-8", newline="") as f_out:
            writer = csv.DictWriter(f_out, fieldnames=fieldnames)
            writer.writeheader()

            for row in reader:
                res = anonimizar_texto(row["texto"], usar_regex=True, usar_ner=usar_ner)
                auditoria["total_notas"] = int(auditoria["total_notas"]) + 1
                if res.contenia_pii:
                    auditoria["notas_con_pii_hibrido"] = int(auditoria["notas_con_pii_hibrido"]) + 1

                c1 = auditoria["capa_1_regex"]
                assert isinstance(c1, dict)
                for k, v in res.conteo_regex.items():
                    c1[k] += v
                c1["total"] += res.total_regex

                c2 = auditoria["capa_2_ner_safeguard_sobre_post_regex"]
                assert isinstance(c2, dict)
                c2["nombre_ner"] += res.conteo_ner["nombre_ner"]
                c2["total"] += res.total_ner

                # Medición aislada solo NER (para documentar cuánto encuentra por sí solo)
                if usar_ner:
                    res_ner_only = anonimizar_texto(row["texto"], usar_regex=False, usar_ner=True)
                    comp = auditoria["comparativa_aislada_sin_regex"]
                    assert isinstance(comp, dict)
                    if res_ner_only.total_ner > 0:
                        comp["notas_con_pii_solo_ner"] += 1
                        comp["entidades_solo_ner"] += res_ner_only.total_ner

                out_row = dict(row)
                out_row["texto"] = res.texto_anonimizado
                out_row["pii_ocultas_regex"] = str(res.total_regex)
                out_row["pii_ocultas_ner"] = str(res.total_ner)
                out_row["pii_detectada_y_oculta"] = str(res.total_ocultos)
                writer.writerow(out_row)

    if ruta_auditoria is not None:
        ruta_auditoria.parent.mkdir(parents=True, exist_ok=True)
        ruta_auditoria.write_text(
            json.dumps(auditoria, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return auditoria


if __name__ == "__main__":
    stats = anonimizar_csv(usar_ner=True)
    print("Anonimización en 2 capas completada -> data/processed/notas_anonimizadas.csv")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
