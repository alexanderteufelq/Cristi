"""CLI liviano para bandeja de avisos al médico y registro de decisiones (R7 / CA6).

Permite al médico tratante:
- Listar sus avisos pendientes (≤ 60 palabras, solo PAC-###) junto a la evidencia literal.
- Registrar su decisión (`visto`, `acepto_evaluar`, `descarto`) con comentario opcional y timestamp UTC.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict, List, Optional

from src.rules import ESTADOS_MEDICO_VALIDOS, RegistroAvisoMedico


DEFAULT_RESULTADOS = Path("outputs/resultados_60_notas.json")
DEFAULT_DECISIONES = Path("outputs/decisiones_medicas.json")


def cargar_decisiones(ruta: Path = DEFAULT_DECISIONES) -> Dict[str, RegistroAvisoMedico]:
    """Carga el historial persistido de decisiones médicas indexado por nota_id."""
    if not ruta.exists():
        return {}
    raw = json.loads(ruta.read_text(encoding="utf-8"))
    return {nid: RegistroAvisoMedico.from_dict(item) for nid, item in raw.items()}


def guardar_decisiones(
    decisiones: Dict[str, RegistroAvisoMedico],
    ruta: Path = DEFAULT_DECISIONES,
) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    payload = {nid: reg.to_dict() for nid, reg in sorted(decisiones.items())}
    ruta.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def cargar_avisos_activos(
    ruta_resultados: Path = DEFAULT_RESULTADOS,
    ruta_decisiones: Path = DEFAULT_DECISIONES,
    medico_id: Optional[str] = None,
) -> List[Dict[str, object]]:
    """Lista las notas con aviso médico (`candidato` o `revisar`) mezclando su estado actual."""
    if not ruta_resultados.exists():
        raise FileNotFoundError(
            f"No existe {ruta_resultados}. Ejecuta primero `python -m src.run_all`."
        )
    resultados = json.loads(ruta_resultados.read_text(encoding="utf-8"))
    decisiones = cargar_decisiones(ruta_decisiones)

    avisos: List[Dict[str, object]] = []
    for item in resultados:
        if not item.get("aviso_medico"):
            continue
        if medico_id and item.get("medico_id") != medico_id:
            continue
        nid = str(item["nota_id"])
        reg = decisiones.get(nid)
        out = dict(item)
        out["estado_medico"] = reg.estado_medico if reg else item.get("estado_medico", "pendiente")
        out["actualizado_utc"] = reg.actualizado_utc if reg else None
        out["comentario_opcional"] = reg.comentario_opcional if reg else None
        avisos.append(out)
    return avisos


def registrar_decision_medico(
    nota_id: str,
    nuevo_estado: str,
    comentario: Optional[str] = None,
    ruta_resultados: Path = DEFAULT_RESULTADOS,
    ruta_decisiones: Path = DEFAULT_DECISIONES,
) -> RegistroAvisoMedico:
    """Registra y persiste la decisión del médico (`visto`, `acepto_evaluar`, `descarto`)."""
    if nuevo_estado not in ESTADOS_MEDICO_VALIDOS:
        raise ValueError(
            f"Estado inválido '{nuevo_estado}'. Opciones: {sorted(ESTADOS_MEDICO_VALIDOS)}"
        )

    resultados = json.loads(ruta_resultados.read_text(encoding="utf-8"))
    por_id = {str(r["nota_id"]): r for r in resultados}
    if nota_id not in por_id:
        raise KeyError(f"Nota '{nota_id}' no encontrada en {ruta_resultados}.")
    nota = por_id[nota_id]
    if not nota.get("aviso_medico"):
        raise ValueError(f"La nota '{nota_id}' es '{nota['resultado']}' y no tiene aviso médico.")

    decisiones = cargar_decisiones(ruta_decisiones)
    reg = decisiones.get(nota_id) or RegistroAvisoMedico(
        nota_id=nota_id,
        paciente_id=str(nota["paciente_id"]),
        medico_id=str(nota["medico_id"]),
        resultado=str(nota["resultado"]),
        aviso_texto=str(nota["aviso_medico"]),
    )
    reg.actualizar_estado(nuevo_estado, comentario=comentario)
    decisiones[nota_id] = reg
    guardar_decisiones(decisiones, ruta_decisiones)
    return reg


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Bandeja CLI de avisos médicos y registro de decisión (R7 / CA6)."
    )
    parser.add_argument("--medico", default=None, help="Filtrar bandeja por medico_id (ej. MED-01).")
    parser.add_argument("--nota", default=None, help="Nota específica a registrar (ej. NOTA-025).")
    parser.add_argument(
        "--estado",
        choices=sorted(ESTADOS_MEDICO_VALIDOS),
        default=None,
        help="Nuevo estado médico a registrar.",
    )
    parser.add_argument("--comentario", default=None, help="Comentario clínico opcional.")
    parser.add_argument("--resultados", type=Path, default=DEFAULT_RESULTADOS)
    parser.add_argument("--decisiones", type=Path, default=DEFAULT_DECISIONES)
    args = parser.parse_args()

    if args.nota and args.estado:
        reg = registrar_decision_medico(
            nota_id=args.nota,
            nuevo_estado=args.estado,
            comentario=args.comentario,
            ruta_resultados=args.resultados,
            ruta_decisiones=args.decisiones,
        )
        print(f"Decisión registrada para {reg.nota_id} ({reg.paciente_id}):")
        print(json.dumps(reg.to_dict(), ensure_ascii=False, indent=2))
        return

    avisos = cargar_avisos_activos(
        ruta_resultados=args.resultados,
        ruta_decisiones=args.decisiones,
        medico_id=args.medico,
    )
    filtro = f" ({args.medico})" if args.medico else ""
    print(f"=== BANDEJA DE AVISOS MÉDICOS{filtro}: {len(avisos)} pacientes ===")
    for item in avisos:
        print(
            f"\n[{item['nota_id']} | {item['paciente_id']} | {item['medico_id']} | "
            f"resultado={item['resultado']} | estado_medico={item['estado_medico']}]"
        )
        print(f"  Aviso ({item['aviso_palabras']} palabras): {item['aviso_medico']}")
        if item.get("comentario_opcional"):
            print(f"  Comentario médico: {item['comentario_opcional']}")


if __name__ == "__main__":
    main()
