"""Ejecuta Cristi (baseten/mammoth-1) sobre las 60 notas completas y exporta CSV + JSON.

Verifica CA2 (citas literales), CA3 (cero PII) y CA6 (avisos ≤ 60 palabras) en las 60 salidas.
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Dict, List

from src.anonymizer import detectar_pii_residual
from src.extractors.mammoth_extractor import crear_extractor_mammoth
from src.rules import CRITERIOS_TODOS, verificar_cita_literal


NOTAS_ANON = Path("data/processed/notas_anonimizadas.csv")
NOTAS_RAW = Path("data/raw/notas_clinicas.csv")
OUT_JSON = Path("outputs/resultados_60_notas.json")
OUT_CSV = Path("outputs/resultados_60_notas.csv")


def ejecutar_60_notas() -> Dict[str, object]:
    with NOTAS_ANON.open("r", encoding="utf-8") as f:
        notas = list(csv.DictReader(f))
    with NOTAS_RAW.open("r", encoding="utf-8") as f:
        raw_by_id = {r["nota_id"]: r["texto"] for r in csv.DictReader(f)}

    extractor = crear_extractor_mammoth()
    resultados: List[Dict[str, object]] = []

    citas_ok = 0
    citas_tot = 0
    pii_leaks = 0
    avisos_ok = 0
    avisos_tot = 0
    costo_total = 0.0

    for row in notas:
        out = extractor.evaluar_nota(row, ya_anonimizada=True)
        resultados.append(out)

        texto_anon = row["texto"]
        texto_raw = raw_by_id[row["nota_id"]]
        crits = out["criterios"]
        assert isinstance(crits, dict)

        for c in CRITERIOS_TODOS:
            ev = crits[c].get("evidencia")
            if ev:
                citas_tot += 1
                if verificar_cita_literal(str(ev), texto_anon) and verificar_cita_literal(str(ev), texto_raw):
                    citas_ok += 1

        if detectar_pii_residual(json.dumps(out, ensure_ascii=False)):
            pii_leaks += 1

        aviso = out.get("aviso_medico")
        if aviso is not None:
            avisos_tot += 1
            if (
                len(str(aviso).split()) <= 60
                and row["paciente_id"] in str(aviso)
                and not detectar_pii_residual(str(aviso))
            ):
                avisos_ok += 1

        usage = out.get("usage", {})
        if isinstance(usage, dict) and "costo_usd" in usage:
            costo_total += float(usage["costo_usd"])

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(resultados, ensure_ascii=False, indent=2), encoding="utf-8")

    csv_fields = [
        "nota_id",
        "paciente_id",
        "medico_id",
        "codigo_cie10",
        "resultado",
        *CRITERIOS_TODOS,
        "aviso_medico",
        "aviso_palabras",
        "estado_medico",
    ]
    with OUT_CSV.open("w", encoding="utf-8", newline="") as f_out:
        writer = csv.DictWriter(f_out, fieldnames=csv_fields)
        writer.writeheader()
        for out in resultados:
            crits = out["criterios"]
            assert isinstance(crits, dict)
            row_csv = {
                "nota_id": out["nota_id"],
                "paciente_id": out["paciente_id"],
                "medico_id": out["medico_id"],
                "codigo_cie10": out["codigo_cie10"] or "",
                "resultado": out["resultado"],
                "aviso_medico": out["aviso_medico"] or "",
                "aviso_palabras": out["aviso_palabras"],
                "estado_medico": out["estado_medico"],
            }
            for c in CRITERIOS_TODOS:
                row_csv[c] = crits[c]["estado"]
            writer.writerow(row_csv)

    resumen = {
        "total_notas": len(resultados),
        "distribucion_resultados": dict(Counter(str(r["resultado"]) for r in resultados)),
        "citas_literales_ca2": f"{citas_ok}/{citas_tot}",
        "filtraciones_pii_ca3": pii_leaks,
        "avisos_validos_ca6": f"{avisos_ok}/{avisos_tot}",
        "costo_total_60_notas_usd": round(costo_total, 6),
        "costo_promedio_por_nota_usd": round(costo_total / len(resultados), 6),
    }
    return resumen


if __name__ == "__main__":
    stats = ejecutar_60_notas()
    print("=== CORRIDA COMPLETA 60 NOTAS (Cristi — baseten/mammoth-1) ===")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
