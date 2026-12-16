"""Pruebas unitarias para src/rules.py, Norma Técnica N°231, CA2, CA6 y evaluador."""

import json
import tempfile
import unittest
from pathlib import Path

from src.avisos import cargar_avisos_activos, registrar_decision_medico
from src.extractors.common import aplicar_guardias_deterministas, construir_salida_estandar
from src.rules import (
    CriterioEvaluado,
    RegistroAvisoMedico,
    cargar_catalogos_n231,
    decidir_resultado,
    describir_sexo_n231,
    detectar_codigo_cie10,
    dividir_oraciones_literales,
    embarazo_no_aplica,
    generar_aviso_medico,
    verificar_cita_literal,
)


def _criterios_base(**overrides) -> dict:
    base = {
        "edad": CriterioEvaluado("cumple", "50 años"),
        "diagnostico": CriterioEvaluado("cumple", "Diabetes mellitus tipo 2"),
        "hba1c": CriterioEvaluado("cumple", "HbA1c 8,5 %"),
        "embarazo": CriterioEvaluado("no_aplica", "50 años"),
        "renal": CriterioEvaluado("no_cumple", "VFG estimada 80 mL/min"),
        "insulina": CriterioEvaluado("no_cumple", "Sin insulina."),
        "otro_estudio": CriterioEvaluado("no_cumple", "No participa en otros estudios clínicos."),
    }
    base.update(overrides)
    return base


class TestCoreRules(unittest.TestCase):
    def test_catalogos_norma_tecnica_231(self) -> None:
        cats = cargar_catalogos_n231()
        self.assertEqual(cats["tipo_identificador"]["7"], "Número de Historia Clínica")
        self.assertEqual(cats["sexo_biologico"]["1"], "Hombre")
        self.assertEqual(cats["sexo_biologico"]["2"], "Mujer")

    def test_embarazo_no_aplica(self) -> None:
        self.assertTrue(embarazo_no_aplica(1, 35))
        self.assertTrue(embarazo_no_aplica("2", 51))
        self.assertFalse(embarazo_no_aplica("2", 50))
        self.assertFalse(embarazo_no_aplica("2", 42))

    def test_motor_decision_r4_r5(self) -> None:
        self.assertEqual(decidir_resultado(_criterios_base()), "candidato")
        self.assertEqual(
            decidir_resultado(_criterios_base(hba1c=CriterioEvaluado("sin_info", None))),
            "revisar",
        )
        self.assertEqual(
            decidir_resultado(_criterios_base(insulina=CriterioEvaluado("cumple", "insulina"))),
            "no_candidato",
        )
        # Exclusión cumplida prevalece sobre sin_info
        self.assertEqual(
            decidir_resultado(
                _criterios_base(
                    hba1c=CriterioEvaluado("sin_info", None),
                    insulina=CriterioEvaluado("cumple", "insulina"),
                )
            ),
            "no_candidato",
        )

    def test_oraciones_literales_ca2(self) -> None:
        texto = (
            "Control del 3 de noviembre de 2026. Paciente hombre de 50 años. "
            "Dr. Pérez indica metformina. HbA1c 9,1 %."
        )
        oraciones = dividir_oraciones_literales(texto)
        self.assertGreaterEqual(len(oraciones), 3)
        for o in oraciones:
            self.assertTrue(verificar_cita_literal(o, texto))

    def test_aviso_medico_ca6_y_registro_estado(self) -> None:
        crits = _criterios_base(hba1c=CriterioEvaluado("sin_info", None))
        aviso = generar_aviso_medico("PAC-325", "revisar", crits)
        self.assertIsNotNone(aviso)
        assert aviso is not None
        self.assertIn("PAC-325", aviso)
        self.assertIn("E11", aviso)
        self.assertIn("Sin exclusiones:", aviso)
        self.assertNotIn("Descartado:", aviso)
        self.assertLessEqual(len(aviso.split()), 60)

        reg = RegistroAvisoMedico(
            nota_id="NOTA-025",
            paciente_id="PAC-325",
            medico_id="MED-06",
            resultado="revisar",
            aviso_texto=aviso,
        )
        self.assertEqual(reg.estado_medico, "pendiente")
        reg.actualizar_estado("visto")
        reg.actualizar_estado("acepto_evaluar", comentario="Se solicitará HbA1c en control.")
        self.assertEqual(reg.estado_medico, "acepto_evaluar")
        self.assertEqual(reg.comentario_opcional, "Se solicitará HbA1c en control.")

        # Para no_candidato no se emite aviso
        self.assertIsNone(generar_aviso_medico("PAC-328", "no_candidato", _criterios_base()))

    def test_cie10_e11_independiente_de_antiguedad_y_n231(self) -> None:
        self.assertEqual(describir_sexo_n231("1"), "Hombre (1)")
        self.assertEqual(describir_sexo_n231("2"), "Mujer (2)")
        # DM2 reciente (< 1 año) o sin fecha igualmente es CIE-10 E11
        self.assertEqual(
            detectar_codigo_cie10(
                "Antecedentes: Diabetes mellitus tipo 2 diagnosticada en septiembre de 2026.",
                "no_cumple",
            ),
            "E11",
        )
        self.assertEqual(
            detectar_codigo_cie10(
                "Antecedentes: Diabetes mellitus tipo 2 en control regular.",
                "sin_info",
            ),
            "E11",
        )
        # DM1 no es E11
        self.assertIsNone(
            detectar_codigo_cie10("Diabetes mellitus tipo 1 desde 2010.", "no_cumple")
        )

    def test_guardias_deterministas_fechas_bidireccionales_y_r2(self) -> None:
        texto = (
            "Paciente mujer de 70 años. "
            "Antecedentes: Diabetes mellitus tipo 2 diagnosticada en noviembre de 2024. "
            "HbA1c 7,8 %. VFG estimada 75 mL/min. Sin insulina. No participa en otros estudios."
        )
        crits = {
            "edad": CriterioEvaluado("cumple", "Paciente mujer de 70 años."),
            # Simula sesgo temporal del LLM (NOTA-006): predijo no_cumple para nov 2024
            "diagnostico": CriterioEvaluado(
                "no_cumple",
                "Antecedentes: Diabetes mellitus tipo 2 diagnosticada en noviembre de 2024.",
            ),
            "hba1c": CriterioEvaluado("cumple", "HbA1c 7,8 %."),
            "embarazo": CriterioEvaluado("sin_info", None),
            "renal": CriterioEvaluado("no_cumple", "VFG estimada 75 mL/min."),
            # Simula criterio afirmado sin evidencia (viola R2 -> debe degradar a sin_info)
            "insulina": CriterioEvaluado("no_cumple", None),
            "otro_estudio": CriterioEvaluado("no_cumple", "No participa en otros estudios."),
        }
        ajustados = aplicar_guardias_deterministas(crits, "2", texto)
        self.assertEqual(ajustados["diagnostico"].estado, "cumple")
        self.assertEqual(ajustados["embarazo"].estado, "no_aplica")
        self.assertEqual(ajustados["insulina"].estado, "sin_info")

    def test_ca4_nota_025_y_ca5_nota_028_y_contrato_json(self) -> None:
        """Valida CA4 (NOTA-025 sin HbA1c -> revisar) y CA5 (NOTA-028 insulina -> no_candidato)."""
        nota_25 = {
            "nota_id": "NOTA-025",
            "paciente_id": "PAC-325",
            "medico_id": "MED-06",
            "texto": "Paciente hombre de 58 años. Diabetes mellitus tipo 2 diagnosticada en abril de 2018.",
            "pii_detectada_y_oculta": "0",
        }
        out_25 = construir_salida_estandar(
            nota_25,
            _criterios_base(hba1c=CriterioEvaluado("sin_info", None)),
        )
        self.assertEqual(out_25["resultado"], "revisar")
        self.assertEqual(out_25["criterios"]["hba1c"]["estado"], "sin_info")
        self.assertEqual(out_25["pii_detectada_y_oculta"], 0)
        self.assertEqual(out_25["codigo_cie10"], "E11")

        nota_28 = {
            "nota_id": "NOTA-028",
            "paciente_id": "PAC-328",
            "medico_id": "MED-02",
            "texto": "Paciente mujer de 45 años. Insulina glargina 18 UI nocturna.",
            "pii_detectada_y_oculta": "0",
        }
        out_28 = construir_salida_estandar(
            nota_28,
            _criterios_base(
                insulina=CriterioEvaluado("cumple", "Insulina glargina 18 UI nocturna.")
            ),
        )
        self.assertEqual(out_28["resultado"], "no_candidato")
        self.assertEqual(out_28["criterios"]["insulina"]["estado"], "cumple")
        self.assertIsNotNone(out_28["criterios"]["insulina"]["evidencia"])
        self.assertIsNone(out_28["aviso_medico"])

    def test_cli_avisos_persistencia_decision_medica_r7(self) -> None:
        """R7: registrar y persistir visto / acepto_evaluar / descarto con comentario."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ruta_res = tmp_dir / "resultados.json"
            ruta_dec = tmp_dir / "decisiones.json"
            muestra = [
                {
                    "nota_id": "NOTA-025",
                    "paciente_id": "PAC-325",
                    "medico_id": "MED-06",
                    "resultado": "revisar",
                    "aviso_medico": "PAC-325: requiere revisión para EST-01 (E11). Decisión sujeta al médico.",
                    "aviso_palabras": 11,
                    "estado_medico": "pendiente",
                }
            ]
            ruta_res.write_text(json.dumps(muestra, ensure_ascii=False), encoding="utf-8")

            reg = registrar_decision_medico(
                nota_id="NOTA-025",
                nuevo_estado="acepto_evaluar",
                comentario="Pedir HbA1c actualizada",
                ruta_resultados=ruta_res,
                ruta_decisiones=ruta_dec,
            )
            self.assertEqual(reg.estado_medico, "acepto_evaluar")
            avisos = cargar_avisos_activos(ruta_res, ruta_dec, medico_id="MED-06")
            self.assertEqual(len(avisos), 1)
            self.assertEqual(avisos[0]["estado_medico"], "acepto_evaluar")
            self.assertEqual(avisos[0]["comentario_opcional"], "Pedir HbA1c actualizada")


if __name__ == "__main__":
    unittest.main()
