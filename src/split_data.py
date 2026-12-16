"""Genera splits estratificados (dev / test_holdout / unlabeled) sobre notas ya anonimizadas.

Propósito:
- Evitar sobreajuste (data leakage) al diseñar prompts, umbrales de confianza o reglas.
- Mantener data/raw/ completamente intacto.
- Trabajar exclusivamente con notas ya anonimizadas por src/anonymizer.py.
- Incluir en dev los ejemplos públicos de ejemplos_aceptacion.json (NOTA-025 y NOTA-028)
  y dejar test_holdout (20 notas) como conjunto ciego hasta la evaluación final.
"""

from __future__ import annotations

import csv
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List

from src.anonymizer import anonimizar_csv


RAW_ETIQUETAS = Path("data/raw/etiquetas.csv")
NOTAS_ANON = Path("data/processed/notas_anonimizadas.csv")
PROCESSED_DIR = Path("data/processed")

# Notas ya conocidas por estar nombradas explícitamente en ejemplos_aceptacion.json
PUBLIC_ACCEPTANCE_IDS = {"NOTA-025", "NOTA-028"}

# Split estratificado 10 dev (33 %) / 20 test_holdout (67 %) sobre las 30 etiquetadas
DEV_TARGETS = {
    "candidato": 3,      # de 10 -> 3 dev, 7 test
    "no_candidato": 5,   # de 14 -> 5 dev, 9 test
    "revisar": 2,        # de 6  -> 2 dev, 4 test
}


def _write_csv(path: Path, fieldnames: List[str], rows: List[Dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def generar_splits(seed: int = 42) -> Dict[str, Counter]:
    """Asegura notas anonimizadas y crea dev.csv, test_holdout.csv y unlabeled.csv."""
    if not NOTAS_ANON.exists():
        anonimizar_csv()

    with NOTAS_ANON.open("r", encoding="utf-8", newline="") as f:
        notas_rows = list(csv.DictReader(f))
        nota_fields = list(notas_rows[0].keys())

    with RAW_ETIQUETAS.open("r", encoding="utf-8", newline="") as f:
        etiquetas_rows = list(csv.DictReader(f))
        etiqueta_fields = [c for c in etiquetas_rows[0].keys() if c != "nota_id"]

    etiquetas_by_id = {r["nota_id"]: r for r in etiquetas_rows}

    labeled_by_class: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    unlabeled_rows: List[Dict[str, str]] = []

    for nota in notas_rows:
        nid = nota["nota_id"]
        if nid in etiquetas_by_id:
            merged = dict(nota)
            for col in etiqueta_fields:
                merged[col] = etiquetas_by_id[nid][col]
            labeled_by_class[merged["resultado"]].append(merged)
        else:
            unlabeled_rows.append(nota)

    rng = random.Random(seed)
    dev_rows: List[Dict[str, str]] = []
    test_rows: List[Dict[str, str]] = []

    for clase, target_dev in DEV_TARGETS.items():
        grupo = sorted(labeled_by_class[clase], key=lambda r: r["nota_id"])
        publicos = [r for r in grupo if r["nota_id"] in PUBLIC_ACCEPTANCE_IDS]
        resto = [r for r in grupo if r["nota_id"] not in PUBLIC_ACCEPTANCE_IDS]
        rng.shuffle(resto)

        faltan = target_dev - len(publicos)
        dev_rows.extend(publicos + resto[:faltan])
        test_rows.extend(resto[faltan:])

    dev_rows.sort(key=lambda r: r["nota_id"])
    test_rows.sort(key=lambda r: r["nota_id"])
    unlabeled_rows.sort(key=lambda r: r["nota_id"])

    merged_fields = nota_fields + etiqueta_fields
    _write_csv(PROCESSED_DIR / "dev.csv", merged_fields, dev_rows)
    _write_csv(PROCESSED_DIR / "test_holdout.csv", merged_fields, test_rows)
    _write_csv(PROCESSED_DIR / "unlabeled.csv", nota_fields, unlabeled_rows)

    return {
        "dev": Counter(r["resultado"] for r in dev_rows),
        "test_holdout": Counter(r["resultado"] for r in test_rows),
        "unlabeled": Counter({"sin_etiqueta": len(unlabeled_rows)}),
    }


if __name__ == "__main__":
    resumen = generar_splits(seed=42)
    print("Splits generados en data/processed/ (desde notas ya anonimizadas):")
    for split_name, counts in resumen.items():
        total = sum(counts.values())
        print(f"  {split_name} (n={total}): {dict(counts)}")
