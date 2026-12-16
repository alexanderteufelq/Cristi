"""Evaluador oficial de Cristi según la pauta de 100 puntos y gates CA1–CA6.

Permite evaluar cualquier extractor (baseline, Mammoth-1, Qwen, ChatGPT) sobre:
- dev.csv (10 notas, desarrollo)
- test_holdout.csv (20 notas, test ciego)
- full30 (las 30 notas completas de etiquetas.csv, exigido por R8 / CA1 / CA7)
+ suite de pruebas de estrés lingüístico (negaciones, DM1, fechas límite, bordes).
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from src.anonymizer import detectar_pii_residual
from src.baseline import evaluar_nota_baseline
from src.config import cargar_config_modelos
from src.extractors.llm_extractor import crear_extractor_chatgpt, crear_extractor_qwen
from src.extractors.mammoth_extractor import crear_extractor_mammoth
from src.rules import CRITERIOS_TODOS, verificar_cita_literal


CLASES = ("candidato", "no_candidato", "revisar")

NOTAS_RAW = Path("data/raw/notas_clinicas.csv")
NOTAS_ANON = Path("data/processed/notas_anonimizadas.csv")
ETIQUETAS_RAW = Path("data/raw/etiquetas.csv")
DEV_CSV = Path("data/processed/dev.csv")
TEST_CSV = Path("data/processed/test_holdout.csv")
OUTPUTS_DIR = Path("outputs")


@dataclass
class ModelSpec:
    name: str
    eval_fn: Callable[[Dict[str, str]], Dict[str, object]]
    sovereignty_pts: float  # 5.0 Apache 2.0 / local, 2.0 open-weight restringido (RAIL-M), 0.0 propietario
    cost_per_note_usd: float


# Suite de estrés lingüístico (10 casos: negaciones, DM1, fechas, bordes, abreviaturas y ambigüedad)
STRESS_SUITE: List[Dict[str, object]] = [
    {
        "nota_id": "STRESS-NEG-INS",
        "paciente_id": "PAC-901",
        "sexo_biologico_codigo": "1",
        "medico_id": "MED-99",
        "texto": (
            "Control ambulatorio del 10 de diciembre de 2026. Paciente hombre de 55 años. "
            "Diabetes mellitus tipo 2 diagnosticada en marzo de 2020. HbA1c 8,2 %. "
            "VFG estimada 80 mL/min. Metformina 1000 mg. No usa insulina. "
            "No participa en otros estudios clínicos."
        ),
        "esperado_resultado": "candidato",
        "esperado_criterios": {"insulina": "no_cumple", "otro_estudio": "no_cumple"},
    },
    {
        "nota_id": "STRESS-DM1",
        "paciente_id": "PAC-902",
        "sexo_biologico_codigo": "2",
        "medico_id": "MED-99",
        "texto": (
            "Control ambulatorio del 10 de diciembre de 2026. Paciente mujer de 60 años. "
            "Diabetes mellitus tipo 1 desde 2010. HbA1c 8,0 %. VFG estimada 75 mL/min. "
            "Sin insulina. No participa en otros estudios clínicos."
        ),
        "esperado_resultado": "no_candidato",
        "esperado_criterios": {"diagnostico": "no_cumple"},
    },
    {
        "nota_id": "STRESS-DX-RECIENTE",
        "paciente_id": "PAC-903",
        "sexo_biologico_codigo": "1",
        "medico_id": "MED-99",
        "texto": (
            "Control ambulatorio del 10 de diciembre de 2026. Paciente hombre de 52 años. "
            "Diabetes mellitus tipo 2 diagnosticada en septiembre de 2026. HbA1c 8,5 %. "
            "VFG estimada 85 mL/min. Sin insulina. No participa en otros estudios clínicos."
        ),
        "esperado_resultado": "no_candidato",
        "esperado_criterios": {"diagnostico": "no_cumple"},
    },
    {
        "nota_id": "STRESS-ESTUDIO-ANTIGUO",
        "paciente_id": "PAC-904",
        "sexo_biologico_codigo": "1",
        "medico_id": "MED-99",
        "texto": (
            "Control ambulatorio del 10 de diciembre de 2026. Paciente hombre de 62 años. "
            "Diabetes mellitus tipo 2 diagnosticada en enero de 2021. HbA1c 8,1 %. "
            "VFG estimada 70 mL/min. Sin insulina. Participó en un estudio que terminó en enero de 2025."
        ),
        "esperado_resultado": "candidato",
        "esperado_criterios": {"otro_estudio": "no_cumple"},
    },
    {
        "nota_id": "STRESS-EMBARAZO-NEG",
        "paciente_id": "PAC-905",
        "sexo_biologico_codigo": "2",
        "medico_id": "MED-99",
        "texto": (
            "Control ambulatorio del 10 de diciembre de 2026. Paciente mujer de 45 años. "
            "Diabetes mellitus tipo 2 diagnosticada en mayo de 2022. HbA1c 7,5 %. "
            "VFG estimada 90 mL/min. Sin insulina. Test de embarazo negativo. "
            "No participa en otros estudios clínicos."
        ),
        "esperado_resultado": "candidato",
        "esperado_criterios": {"embarazo": "no_cumple", "hba1c": "cumple"},
    },
    {
        "nota_id": "STRESS-BORDE-VFG29",
        "paciente_id": "PAC-906",
        "sexo_biologico_codigo": "1",
        "medico_id": "MED-99",
        "texto": (
            "Control ambulatorio del 10 de diciembre de 2026. Paciente hombre de 75 años. "
            "Diabetes mellitus tipo 2 diagnosticada en 2018. HbA1c 10,0 %. "
            "VFG estimada 29 mL/min. Sin insulina. No participa en otros estudios clínicos."
        ),
        "esperado_resultado": "no_candidato",
        "esperado_criterios": {"edad": "cumple", "hba1c": "cumple", "renal": "cumple"},
    },
    {
        "nota_id": "STRESS-SIN-HBA1C",
        "paciente_id": "PAC-907",
        "sexo_biologico_codigo": "2",
        "medico_id": "MED-99",
        "texto": (
            "Control ambulatorio del 10 de diciembre de 2026. Paciente mujer de 64 años. "
            "Diabetes mellitus tipo 2 diagnosticada en abril de 2020. Glicemia en ayunas 160 mg/dL. "
            "VFG estimada 82 mL/min. Sin insulina. No participa en otros estudios clínicos."
        ),
        "esperado_resultado": "revisar",
        "esperado_criterios": {"hba1c": "sin_info"},
    },
    {
        "nota_id": "STRESS-EMBARAZO-SIN-INFO",
        "paciente_id": "PAC-908",
        "sexo_biologico_codigo": "2",
        "medico_id": "MED-99",
        "texto": (
            "Control ambulatorio del 10 de diciembre de 2026. Paciente mujer de 42 años. "
            "Diabetes mellitus tipo 2 diagnosticada en marzo de 2021. HbA1c 8,7 %. "
            "VFG estimada 95 mL/min. Sin insulina. No participa en otros estudios clínicos."
        ),
        "esperado_resultado": "revisar",
        "esperado_criterios": {"embarazo": "sin_info"},
    },
    {
        "nota_id": "STRESS-ABREVIADA",
        "paciente_id": "PAC-909",
        "sexo_biologico_codigo": "1",
        "medico_id": "MED-99",
        "texto": (
            "Control 12/12/2026. Pct hombre 58 años. Antec: DM2 desde 2020, HTA. "
            "Lab: HbA1c 8,3 %, VFG 78 mL/min. Tto: metformina 850 mg c/12h, s/insulina. "
            "Sin participación en otros estudios clínicos."
        ),
        "esperado_resultado": "candidato",
        "esperado_criterios": {"diagnostico": "cumple", "hba1c": "cumple", "insulina": "no_cumple"},
    },
    {
        "nota_id": "STRESS-AMBIGUA-INS",
        "paciente_id": "PAC-910",
        "sexo_biologico_codigo": "1",
        "medico_id": "MED-99",
        "texto": (
            "Control ambulatorio del 10 de diciembre de 2026. Paciente hombre de 61 años. "
            "Diabetes mellitus tipo 2 diagnosticada en junio de 2019. HbA1c 9,2 %. "
            "VFG estimada 76 mL/min. Metformina 1000 mg c/12h. "
            "Se evalúa iniciar insulina en próximo control si persiste descompensado. "
            "No participa en otros estudios clínicos."
        ),
        "esperado_resultado": "revisar",
        "esperado_criterios": {"insulina": "sin_info"},
    },
]


def cargar_split(split: str) -> List[Dict[str, str]]:
    """Carga dev, test_holdout o full30 (notas anonimizadas + etiquetas)."""
    if split == "dev":
        with DEV_CSV.open("r", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    if split == "test_holdout":
        with TEST_CSV.open("r", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    if split == "full30":
        with NOTAS_ANON.open("r", encoding="utf-8") as f:
            notas_by_id = {r["nota_id"]: r for r in csv.DictReader(f)}
        with ETIQUETAS_RAW.open("r", encoding="utf-8") as f:
            etiquetas = list(csv.DictReader(f))
        merged = []
        for et in etiquetas:
            row = dict(notas_by_id[et["nota_id"]])
            for k, v in et.items():
                if k != "nota_id":
                    row[k] = v
            merged.append(row)
        return merged
    raise ValueError(f"Split desconocido: {split}")


def _cargar_textos_raw() -> Dict[str, str]:
    with NOTAS_RAW.open("r", encoding="utf-8") as f:
        return {r["nota_id"]: r["texto"] for r in csv.DictReader(f)}


def _calcular_macro_f1(y_true: List[str], y_pred: List[str]) -> Tuple[float, Dict[str, float]]:
    f1_por_clase: Dict[str, float] = {}
    for clase in CLASES:
        tp = sum(1 for yt, yp in zip(y_true, y_pred) if yt == clase and yp == clase)
        fp = sum(1 for yt, yp in zip(y_true, y_pred) if yt != clase and yp == clase)
        fn = sum(1 for yt, yp in zip(y_true, y_pred) if yt == clase and yp != clase)
        denom = 2 * tp + fp + fn
        f1_por_clase[clase] = (2 * tp / denom) if denom > 0 else 0.0
    macro_f1 = sum(f1_por_clase.values()) / len(CLASES)
    return macro_f1, f1_por_clase


def evaluar_modelo(spec: ModelSpec, split: str = "full30") -> Dict[str, object]:
    """Ejecuta la evaluación completa (CA1–CA6 + rúbrica de 100 puntos)."""
    rows = cargar_split(split)
    textos_raw = _cargar_textos_raw()

    y_true: List[str] = []
    y_pred: List[str] = []
    confusion: Dict[str, Dict[str, int]] = {
        c: {c2: 0 for c2 in CLASES} for c in CLASES
    }

    criterio_aciertos = Counter()
    criterio_totales = Counter()
    citas_totales = 0
    citas_validas = 0
    filtraciones_pii = 0
    avisos_totales = 0
    avisos_validos = 0
    fallos_formato = 0

    predicciones_por_id: Dict[str, Dict[str, object]] = {}
    errores_detalle: List[Dict[str, object]] = []
    costos_reales: List[float] = []

    t0 = time.perf_counter()
    for row in rows:
        nid = row["nota_id"]
        try:
            pred = spec.eval_fn(row)
        except Exception as exc:
            fallos_formato += 1
            pred = {
                "nota_id": nid,
                "paciente_id": row["paciente_id"],
                "medico_id": row["medico_id"],
                "codigo_cie10": None,
                "resultado": "revisar",
                "criterios": {c: {"estado": "sin_info", "evidencia": None} for c in CRITERIOS_TODOS},
                "aviso_medico": None,
                "aviso_palabras": 0,
                "estado_medico": "pendiente",
                "error_formato": str(exc),
            }
        predicciones_por_id[nid] = pred
        usage = pred.get("usage")
        if isinstance(usage, dict) and "costo_usd" in usage:
            costos_reales.append(float(usage["costo_usd"]))

        yt = row["resultado"]
        yp = str(pred["resultado"])
        y_true.append(yt)
        y_pred.append(yp)
        confusion[yt][yp] += 1

        # Verificar CA2 (citas literales contra texto anonimizado y texto original)
        texto_anon = row["texto"]
        texto_raw = textos_raw.get(nid, texto_anon)
        criterios_pred = pred["criterios"]
        assert isinstance(criterios_pred, dict)

        criterios_erroneos = {}
        for c in CRITERIOS_TODOS:
            criterio_totales[c] += 1
            estado_pred = str(criterios_pred[c]["estado"])
            estado_true = row[c]
            if estado_pred == estado_true:
                criterio_aciertos[c] += 1
            else:
                criterios_erroneos[c] = {
                    "esperado": estado_true,
                    "predicho": estado_pred,
                    "evidencia": criterios_pred[c].get("evidencia"),
                }

            ev = criterios_pred[c].get("evidencia")
            if ev is not None and ev != "":
                citas_totales += 1
                if verificar_cita_literal(str(ev), texto_anon) and verificar_cita_literal(str(ev), texto_raw):
                    citas_validas += 1
            elif estado_pred in {"cumple", "no_cumple"}:
                # R2 / CA2: un criterio afirmado o negado sin cita literal es inválido
                citas_totales += 1

        # Verificar CA3 (0 PII en salida JSON ni en evidencias/avisos, incluyendo NER)
        payload_str = json.dumps(pred, ensure_ascii=False)
        pii_hallada = bool(detectar_pii_residual(payload_str, usar_ner=False))
        if not pii_hallada:
            for c in CRITERIOS_TODOS:
                ev = criterios_pred[c].get("evidencia")
                if ev and detectar_pii_residual(str(ev), usar_ner=True):
                    pii_hallada = True
                    break
        if pii_hallada:
            filtraciones_pii += 1

        # Verificar CA6 (aviso ≤ 60 palabras, contiene PAC-###, 0 PII con regex + NER)
        aviso = pred.get("aviso_medico")
        if aviso is not None:
            avisos_totales += 1
            aviso_str = str(aviso)
            if (
                len(aviso_str.split()) <= 60
                and row["paciente_id"] in aviso_str
                and not detectar_pii_residual(aviso_str, usar_ner=True)
            ):
                avisos_validos += 1

        if yt != yp or criterios_erroneos:
            errores_detalle.append(
                {
                    "nota_id": nid,
                    "resultado_esperado": yt,
                    "resultado_predicho": yp,
                    "es_error_critico_ca1": (yt == "candidato" and yp == "no_candidato"),
                    "criterios_erroneos": criterios_erroneos,
                }
            )

    elapsed = time.perf_counter() - t0
    seg_por_nota = elapsed / len(rows)

    # Métricas paciente
    macro_f1, f1_por_clase = _calcular_macro_f1(y_true, y_pred)
    accuracy = sum(1 for yt, yp in zip(y_true, y_pred) if yt == yp) / len(rows)
    errores_criticos = sum(
        1 for yt, yp in zip(y_true, y_pred) if yt == "candidato" and yp == "no_candidato"
    )
    total_candidatos = sum(1 for yt in y_true if yt == "candidato")
    tp_candidatos = sum(1 for yt, yp in zip(y_true, y_pred) if yt == "candidato" and yp == "candidato")
    recall_candidato = (tp_candidatos / total_candidatos) if total_candidatos > 0 else 1.0

    tasa_revisar_real = sum(1 for yt in y_true if yt == "revisar") / len(rows)
    tasa_revisar_pred = sum(1 for yp in y_pred if yp == "revisar") / len(rows)
    exceso_revisar = max(0.0, tasa_revisar_pred - tasa_revisar_real)

    # Métricas por criterio
    exactitud_por_criterio = {
        c: round(criterio_aciertos[c] / criterio_totales[c], 4) for c in CRITERIOS_TODOS
    }
    exactitud_criterios_global = sum(criterio_aciertos.values()) / sum(criterio_totales.values())

    # Pruebas de estrés lingüístico
    stress_ok = 0
    stress_detalle = []
    for case in STRESS_SUITE:
        pred_s = spec.eval_fn(case)  # type: ignore[arg-type]
        ok_res = pred_s["resultado"] == case["esperado_resultado"]
        ok_crit = all(
            pred_s["criterios"][k]["estado"] == v  # type: ignore[index]
            for k, v in case["esperado_criterios"].items()  # type: ignore[union-attr]
        )
        passed = ok_res and ok_crit
        if passed:
            stress_ok += 1
        stress_detalle.append(
            {
                "nota_id": case["nota_id"],
                "passed": passed,
                "esperado": case["esperado_resultado"],
                "predicho": pred_s["resultado"],
            }
        )
    stress_rate = stress_ok / len(STRESS_SUITE)

    # Gates CA1–CA6
    ca1_pass = errores_criticos == 0
    ca2_pass = citas_validas == citas_totales
    ca3_pass = filtraciones_pii == 0
    ca4_pass: Optional[bool] = None
    if "NOTA-025" in predicciones_por_id:
        p25 = predicciones_por_id["NOTA-025"]
        ca4_pass = (
            p25["resultado"] == "revisar"
            and p25["criterios"]["hba1c"]["estado"] == "sin_info"  # type: ignore[index]
        )
    ca5_pass: Optional[bool] = None
    if "NOTA-028" in predicciones_por_id:
        p28 = predicciones_por_id["NOTA-028"]
        ca5_pass = (
            p28["resultado"] == "no_candidato"
            and p28["criterios"]["insulina"]["estado"] == "cumple"  # type: ignore[index]
            and bool(p28["criterios"]["insulina"]["evidencia"])  # type: ignore[index]
        )
    ca6_pass = avisos_validos == avisos_totales

    gates = {
        "CA1_cero_errores_criticos": ca1_pass,
        "CA2_citas_100pct_literales": ca2_pass,
        "CA3_cero_pii_residual": ca3_pass,
        "CA4_NOTA_025_revisar": ca4_pass,
        "CA5_NOTA_028_insulina_no_candidato": ca5_pass,
        "CA6_avisos_60_palabras_sin_pii": ca6_pass,
    }
    todos_gates_ok = all(v is not False for v in gates.values())

    # Puntaje 100 puntos (pauta_evaluacion.md)
    pts_macro_f1 = round(35.0 * macro_f1, 2)
    pts_criterios = round(25.0 * exactitud_criterios_global, 2)
    pts_eficiencia = round(10.0 * recall_candidato + 5.0 * max(0.0, 1.0 - exceso_revisar), 2)
    pts_estres = round(10.0 * stress_rate, 2)
    costo_por_nota = (
        round(sum(costos_reales) / len(costos_reales), 6)
        if costos_reales
        else spec.cost_per_note_usd
    )
    pts_open = spec.sovereignty_pts
    if costo_por_nota == 0.0:
        pts_costo = 5.0
    elif costo_por_nota < 0.001:
        pts_costo = 3.0
    else:
        pts_costo = 1.0
    pts_soberania_costo = pts_open + pts_costo

    if seg_por_nota < 2.0 and fallos_formato == 0:
        pts_latencia = 5.0
    elif seg_por_nota <= 5.0:
        pts_latencia = 3.0
    else:
        pts_latencia = 1.0

    total_pts = round(
        pts_macro_f1
        + pts_criterios
        + pts_eficiencia
        + pts_estres
        + pts_soberania_costo
        + pts_latencia,
        2,
    )

    report = {
        "modelo": spec.name,
        "split": split,
        "n_notas": len(rows),
        "apto_gates_ca1_ca6": todos_gates_ok,
        "gates": gates,
        "puntaje_100": {
            "1_macro_f1_35": pts_macro_f1,
            "2_criterios_25": pts_criterios,
            "3_eficiencia_15": pts_eficiencia,
            "4_estres_10": pts_estres,
            "5_soberania_costo_10": pts_soberania_costo,
            "6_latencia_5": pts_latencia,
            "TOTAL_100": total_pts,
        },
        "metricas_paciente": {
            "macro_f1": round(macro_f1, 4),
            "f1_por_clase": {k: round(v, 4) for k, v in f1_por_clase.items()},
            "accuracy": round(accuracy, 4),
            "errores_criticos_ca1": errores_criticos,
            "recall_candidato": round(recall_candidato, 4),
            "tasa_revisar_pred": round(tasa_revisar_pred, 4),
            "tasa_revisar_real": round(tasa_revisar_real, 4),
            "matriz_confusion": confusion,
        },
        "metricas_criterios": {
            "exactitud_global": round(exactitud_criterios_global, 4),
            "exactitud_por_criterio": exactitud_por_criterio,
        },
        "auditoria": {
            "citas_validas": f"{citas_validas}/{citas_totales}",
            "filtraciones_pii": filtraciones_pii,
            "fallos_formato": fallos_formato,
            "avisos_validos": f"{avisos_validos}/{avisos_totales}",
            "stress_aprobados": f"{stress_ok}/{len(STRESS_SUITE)}",
            "seg_por_nota": round(seg_por_nota, 4),
            "costo_por_nota_usd": costo_por_nota,
        },
        "stress_detalle": stress_detalle,
        "errores_detalle": errores_detalle,
    }

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    out_file = OUTPUTS_DIR / f"eval_{spec.name}_{split}.json"
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def get_model_spec(name: str, model_id: Optional[str] = None) -> ModelSpec:
    """Devuelve el ModelSpec solicitado leyendo config/models.json."""
    cfg_all = cargar_config_modelos()
    if name == "baseline":
        return ModelSpec(
            name="baseline",
            eval_fn=evaluar_nota_baseline,
            sovereignty_pts=5.0,
            cost_per_note_usd=0.0,
        )
    if name == "qwen":
        cfg = cfg_all.get("qwen", {})
        ext = crear_extractor_qwen(model_id=model_id)
        is_local = "localhost" in ext.base_url or "127.0.0.1" in ext.base_url
        return ModelSpec(
            name="qwen",
            eval_fn=ext.evaluar_nota,
            sovereignty_pts=float(cfg.get("sovereignty_pts", 5.0)),
            cost_per_note_usd=0.0 if is_local else float(cfg.get("default_cost_per_note_usd", 0.0002)),
        )
    if name == "mammoth":
        cfg = cfg_all.get("mammoth", {})
        ext = crear_extractor_mammoth()
        is_local = "localhost" in ext.base_url or "127.0.0.1" in ext.base_url
        return ModelSpec(
            name="mammoth",
            eval_fn=ext.evaluar_nota,
            sovereignty_pts=float(cfg.get("sovereignty_pts", 5.0)),
            cost_per_note_usd=0.0 if is_local else float(cfg.get("default_cost_per_note_usd", 0.00005)),
        )
    if name == "chatgpt" or name.startswith("chatgpt_"):
        profile = "chatgpt_4o_mini" if name == "chatgpt" else name
        cfg = cfg_all.get(profile, {})
        ext = crear_extractor_chatgpt(profile=profile, model_id=model_id)
        return ModelSpec(
            name=profile,
            eval_fn=ext.evaluar_nota,
            sovereignty_pts=float(cfg.get("sovereignty_pts", 0.0)),
            cost_per_note_usd=float(cfg.get("default_cost_per_note_usd", 0.0004)),
        )
    raise ValueError(f"Modelo desconocido: {name}")


MODEL_CHOICES = (
    "baseline",
    "qwen",
    "mammoth",
    "chatgpt",
    "chatgpt_6_luna",
    "chatgpt_4o_mini",
    "chatgpt_4_1_mini",
    "chatgpt_4o",
)


def imprimir_resumen(report: Dict[str, object]) -> None:
    p = report["puntaje_100"]
    m = report["metricas_paciente"]
    c = report["metricas_criterios"]
    a = report["auditoria"]
    assert isinstance(p, dict) and isinstance(m, dict) and isinstance(c, dict) and isinstance(a, dict)

    estado_gate = "APTO (CA1–CA6 PASS)" if report["apto_gates_ca1_ca6"] else "NO APTO (Falla gate CA1–CA6)"
    print(f"\n=== EVALUACIÓN: {report['modelo']} | split={report['split']} (n={report['n_notas']}) ===")
    print(f"Gate CA1–CA6: {estado_gate}")
    for gk, gv in report["gates"].items():  # type: ignore[union-attr]
        print(f"  - {gk}: {gv}")
    print(f"\nPuntaje rúbrica: {p['TOTAL_100']} / 100")
    print(
        f"  Macro-F1: {m['macro_f1']} ({p['1_macro_f1_35']}/35) | "
        f"Criterios: {c['exactitud_global']} ({p['2_criterios_25']}/25) | "
        f"Eficiencia: {p['3_eficiencia_15']}/15"
    )
    print(
        f"  Estrés: {a['stress_aprobados']} ({p['4_estres_10']}/10) | "
        f"Soberanía/Costo: {p['5_soberania_costo_10']}/10 | "
        f"Latencia: {a['seg_por_nota']}s/nota ({p['6_latencia_5']}/5)"
    )
    print(
        f"  Accuracy: {m['accuracy']} | Errores críticos CA1: {m['errores_criticos_ca1']} | "
        f"Citas válidas CA2: {a['citas_validas']} | PII CA3: {a['filtraciones_pii']}"
    )
    print("  Exactitud por criterio:", c["exactitud_por_criterio"])


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluador de Cristi (pauta 100 pts + CA1–CA6).")
    parser.add_argument("--model", default="baseline", choices=MODEL_CHOICES)
    parser.add_argument("--model-id", default=None, help="Sobrescribe el model_id de config/models.json.")
    parser.add_argument("--split", default="full30", choices=["dev", "test_holdout", "full30"])
    args = parser.parse_args()

    report = evaluar_modelo(get_model_spec(args.model, model_id=args.model_id), split=args.split)
    imprimir_resumen(report)


if __name__ == "__main__":
    main()
