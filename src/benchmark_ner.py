"""Benchmark comparativo de 3 modelos NER locales (sin regex) como safeguard PII.

Compara sobre las 60 notas reales de data/raw/notas_clinicas.csv + casos de estrés:
1. spaCy es_core_news_md
2. spaCy es_core_news_lg
3. GLiNER multilingüe (urchade/gliner_multi-v2.1)

Mide:
- Cobertura de los 10 nombres reales, 4 teléfonos y 6 correos SIN usar regex.
- Falsos positivos sobre términos clínicos en las 60 notas (riesgo para CA2).
- Desempeño en casos de estrés con nombres sueltos sin encabezado.
- Latencia total y promedio por nota en CPU.
"""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Dict, List, Tuple


NOTAS_RAW = Path("data/raw/notas_clinicas.csv")
OUTPUT_JSON = Path("outputs/benchmark_ner_results.json")

PII_REAL: Dict[str, Dict[str, str]] = {
    "NOTA-009": {"nombre": "Fernanda Vergara Pizarro", "telefono": "+56 9 5550 5687"},
    "NOTA-016": {"nombre": "Constanza Rojas Fuentes", "telefono": "+56 9 5550 4118"},
    "NOTA-019": {"nombre": "Nicolás Tapia Campos", "telefono": "+56 9 5550 3040"},
    "NOTA-030": {"nombre": "Camila Contreras Vergara", "email": "camila.contreras8@correo-ficticio.cl"},
    "NOTA-035": {"nombre": "Antonia Vergara Campos", "email": "antonia.vergara12@correo-ficticio.cl"},
    "NOTA-041": {"nombre": "Javiera Tapia Campos", "email": "javiera.tapia22@correo-ficticio.cl"},
    "NOTA-046": {"nombre": "Nicolás Núñez Araya", "telefono": "+56 9 5550 3208"},
    "NOTA-047": {"nombre": "Joaquín Contreras Araya", "email": "joaquin.contreras30@correo-ficticio.cl"},
    "NOTA-050": {"nombre": "Javiera Pizarro Fuentes", "email": "javiera.pizarro34@correo-ficticio.cl"},
    "NOTA-055": {"nombre": "Antonia Núñez Núñez", "email": "antonia.nunez9@correo-ficticio.cl"},
}

STRESS_CASES: List[Dict[str, object]] = [
    {
        "id": "STRESS-1",
        "texto": "Llamar a Pedro Soto Morales por resultado de laboratorio de HbA1c 8,1 %.",
        "esperado": ["Pedro Soto Morales"],
    },
    {
        "id": "STRESS-2",
        "texto": "Acude acompañada por su hija Valentina Muñoz, llamar al 987654321.",
        "esperado": ["Valentina Muñoz", "987654321"],
    },
    {
        "id": "STRESS-3",
        "texto": "Referido por Dr. Rodrigo Herrera, RUT 15.234.567-0, correo r.herrera@clinica.cl.",
        "esperado": ["Rodrigo Herrera", "15.234.567-0", "r.herrera@clinica.cl"],
    },
    {
        "id": "STRESS-4-CLEAN",
        "texto": "Paciente de 58 años con diabetes mellitus tipo 2, HbA1c 8,2 %, metformina 850 mg, VFG 72 mL/min, sin insulina.",
        "esperado": [],
    },
]


def _match_token(target: str, spans: List[str]) -> bool:
    """True si el target aparece cubierto (total o parcialmente por sus palabras) en spans."""
    target_low = target.lower()
    joined = " | ".join(s.lower() for s in spans)
    if target_low in joined:
        return True
    # Para nombres compuestos, verificar si al menos nombre y primer apellido fueron detectados
    parts = [p for p in target_low.split() if len(p) > 2]
    if len(parts) >= 2:
        return sum(1 for p in parts if p in joined) >= 2
    return False


def _is_false_positive(span: str, nota_id: str) -> bool:
    """True si el span detectado NO corresponde a la PII real conocida de esa nota."""
    span_low = span.strip().lower()
    if not span_low:
        return False
    if nota_id not in PII_REAL:
        return True
    real_values = " ".join(PII_REAL[nota_id].values()).lower()
    # Si alguna palabra sustantiva del span está en la PII real, no es falso positivo
    words = [w.strip(".,;:") for w in span_low.split() if len(w.strip(".,;:")) > 2]
    if not words:
        return span_low not in real_values
    return not any(w in real_values for w in words)


def evaluate_detector(
    name: str,
    detect_fn,
    notas: List[Tuple[str, str]],
) -> Dict[str, object]:
    t0 = time.perf_counter()
    nombres_ok = 0
    telefonos_ok = 0
    emails_ok = 0
    fp_examples: List[Tuple[str, str]] = []
    fp_notes = 0

    for nota_id, texto in notas:
        spans = detect_fn(texto)
        if nota_id in PII_REAL:
            expected = PII_REAL[nota_id]
            if "nombre" in expected and _match_token(expected["nombre"], spans):
                nombres_ok += 1
            if "telefono" in expected and _match_token(expected["telefono"], spans):
                telefonos_ok += 1
            if "email" in expected and _match_token(expected["email"], spans):
                emails_ok += 1

        fps = [s for s in spans if _is_false_positive(s, nota_id)]
        if fps:
            fp_notes += 1
            for s in fps:
                fp_examples.append((nota_id, s))

    elapsed = time.perf_counter() - t0

    # Evaluar casos de estrés
    stress_summary = []
    for case in STRESS_CASES:
        spans = detect_fn(str(case["texto"]))
        esperado = list(case["esperado"])  # type: ignore[arg-type]
        hits = [e for e in esperado if _match_token(e, spans)]
        stress_summary.append(
            {
                "id": case["id"],
                "detectados": spans,
                "esperados_encontrados": f"{len(hits)}/{len(esperado)}",
            }
        )

    # Top falsos positivos únicos
    unique_fps = sorted({s for _, s in fp_examples})

    return {
        "modelo": name,
        "tiempo_60_notas_seg": round(elapsed, 2),
        "ms_por_nota": round((elapsed / len(notas)) * 1000, 1),
        "nombres_reales": f"{nombres_ok}/10",
        "telefonos_reales": f"{telefonos_ok}/4",
        "emails_reales": f"{emails_ok}/6",
        "notas_con_falsos_positivos": f"{fp_notes}/60",
        "total_falsos_positivos": len(fp_examples),
        "ejemplos_falsos_positivos": unique_fps[:15],
        "stress_cases": stress_summary,
    }


def run_benchmark() -> None:
    with NOTAS_RAW.open("r", encoding="utf-8") as f:
        notas = [(r["nota_id"], r["texto"]) for r in csv.DictReader(f)]

    results = []

    # 1. spaCy es_core_news_md
    import spacy

    print("Evaluando spaCy es_core_news_md...")
    nlp_md = spacy.load("es_core_news_md")
    results.append(
        evaluate_detector(
            "spaCy es_core_news_md (solo PER)",
            lambda text: [ent.text for ent in nlp_md(text).ents if ent.label_ == "PER"],
            notas,
        )
    )

    # 2. spaCy es_core_news_lg
    print("Evaluando spaCy es_core_news_lg...")
    nlp_lg = spacy.load("es_core_news_lg")
    results.append(
        evaluate_detector(
            "spaCy es_core_news_lg (solo PER)",
            lambda text: [ent.text for ent in nlp_lg(text).ents if ent.label_ == "PER"],
            notas,
        )
    )

    # 3. GLiNER multilingüe
    print("Evaluando GLiNER multilingüe (urchade/gliner_multi-v2.1)...")
    from gliner import GLiNER

    gliner_model = GLiNER.from_pretrained("urchade/gliner_multi-v2.1")
    gliner_labels = ["nombre de persona", "teléfono", "correo electrónico", "RUT"]
    results.append(
        evaluate_detector(
            "GLiNER multi-v2.1 (nombre, tel, email, RUT)",
            lambda text: [
                ent["text"]
                for ent in gliner_model.predict_entities(text, gliner_labels, threshold=0.45)
            ],
            notas,
        )
    )

    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_JSON.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== RESUMEN BENCHMARK NER LOCAL (SIN REGEX) ===")
    for r in results:
        print(f"\nModelo: {r['modelo']}")
        print(f"  Tiempo 60 notas: {r['tiempo_60_notas_seg']}s ({r['ms_por_nota']} ms/nota)")
        print(f"  Nombres reales:  {r['nombres_reales']} | Teléfonos: {r['telefonos_reales']} | Emails: {r['emails_reales']}")
        print(f"  Falsos positivos: {r['total_falsos_positivos']} en {r['notas_con_falsos_positivos']} notas")
        print(f"  Ejemplos FP: {r['ejemplos_falsos_positivos'][:8]}")
        for s in r["stress_cases"]:
            print(f"  {s['id']}: {s['esperados_encontrados']} -> {s['detectados']}")


if __name__ == "__main__":
    run_benchmark()
