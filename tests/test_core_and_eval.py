"""Pruebas unitarias para src/rules.py, Norma Técnica N°231, CA2, CA6 y evaluador."""

import unittest

from src.rules import (
    CriterioEvaluado,
    RegistroAvisoMedico,
    cargar_catalogos_n231,
    decidir_resultado,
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
        reg.actualizar_estado("acepto_evaluar")
        self.assertEqual(reg.estado_medico, "acepto_evaluar")

        # Para no_candidato no se emite aviso
        self.assertIsNone(generar_aviso_medico("PAC-328", "no_candidato", _criterios_base()))


if __name__ == "__main__":
    unittest.main()
