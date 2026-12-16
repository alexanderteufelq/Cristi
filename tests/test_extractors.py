"""Pruebas unitarias (con clientes HTTP simulados) para conectores Qwen, ChatGPT y DREX."""

import json
import unittest

from src.extractors.common import PrivacyViolationError
from src.extractors.drex_extractor import DrexExtractor, OPCION_SIN_INFO
from src.extractors.llm_extractor import LLMExtractor
from src.rules import verificar_cita_literal


NOTA_LIMPIA = {
    "nota_id": "NOTA-003",
    "paciente_id": "PAC-303",
    "sexo_biologico_codigo": "1",
    "medico_id": "MED-04",
    "texto": (
        "Control ambulatorio del 3 de noviembre de 2026. "
        "Paciente hombre de 50 años. "
        "Antecedentes: Diabetes mellitus tipo 2 diagnosticada en abril de 2019, hipertensión arterial. "
        "Exámenes recientes: HbA1c 9,1 %, colesterol LDL 104 mg/dL. "
        "Función renal: creatinina 1,1 mg/dL, VFG estimada 93 mL/min. "
        "Medicamentos: metformina 1000 mg cada 12 horas. "
        "Sin insulina. "
        "No participa en otros estudios clínicos."
    ),
}

NOTA_CON_PII = {
    "nota_id": "NOTA-009",
    "paciente_id": "PAC-309",
    "sexo_biologico_codigo": "2",
    "medico_id": "MED-03",
    "texto": (
        "Paciente mujer de 71 años. Diabetes mellitus tipo 2. "
        "Datos de contacto: Fernanda Vergara Pizarro, teléfono +56 9 5550 5687."
    ),
}


class TestExtractors(unittest.TestCase):
    def test_guardia_privacidad_bloquea_pii_antes_de_http(self) -> None:
        """CA3: Si llega texto sin anonimizar con PII, bloquea ANTES de llamar a la API."""
        called = {"n": 0}

        def fake_http(**kwargs):
            called["n"] += 1
            return {}

        ext = LLMExtractor("qwen", "https://openrouter.ai/api/v1", "key", "qwen/test", fake_http)
        with self.assertRaises(PrivacyViolationError):
            ext.evaluar_nota(NOTA_CON_PII, ya_anonimizada=True)
        self.assertEqual(called["n"], 0)

    def test_llm_extractor_qwen_chatgpt_citas_literales_y_costo(self) -> None:
        """LLMExtractor resuelve oracion_id a cita 100 % literal (CA2) y calcula costo."""
        def fake_http(**kwargs):
            # Verifica que el prompt no contenga PII y sí oraciones numeradas
            self.assertIn("[1] Paciente hombre de 50 años.", kwargs["user_prompt"])
            payload = {
                "edad": {"estado": "cumple", "oracion_id": 1},
                "diagnostico": {"estado": "cumple", "oracion_id": 2},
                "hba1c": {"estado": "cumple", "oracion_id": 3},
                "embarazo": {"estado": "no_aplica", "oracion_id": 1},
                "renal": {"estado": "no_cumple", "oracion_id": 4},
                "insulina": {"estado": "no_cumple", "oracion_id": 6},
                "otro_estudio": {"estado": "no_cumple", "oracion_id": 7},
            }
            return {
                "choices": [{"message": {"content": json.dumps(payload)}}],
                "usage": {"prompt_tokens": 350, "completion_tokens": 110},
            }

        ext = LLMExtractor("chatgpt", "https://api.openai.com/v1", "key", "gpt-4o-mini", fake_http)
        out = ext.evaluar_nota(NOTA_LIMPIA, ya_anonimizada=True)

        self.assertEqual(out["resultado"], "candidato")
        self.assertEqual(out["codigo_cie10"], "E11")
        self.assertIsNotNone(out["aviso_medico"])
        self.assertLessEqual(out["aviso_palabras"], 60)
        self.assertGreater(out["usage"]["costo_usd"], 0.0)

        for c_data in out["criterios"].values():
            self.assertTrue(verificar_cita_literal(c_data["evidencia"], NOTA_LIMPIA["texto"]))

    def test_drex_baja_confianza_deriva_a_revisar_r5(self) -> None:
        """DREX: baja confianza (< 0.65) en un criterio deriva a sin_info -> revisar (R5)."""
        def fake_drex(**kwargs):
            opciones = kwargs["opciones"]
            pregunta = kwargs["pregunta"]
            if OPCION_SIN_INFO in opciones:
                # Retrieval: simula que encuentra la oración relevante con 0.90
                for o in opciones:
                    if "años" in pregunta and "50 años" in o:
                        return {opt: (0.95 if opt == o else 0.01) for opt in opciones}
                    if "diabetes" in pregunta and "Diabetes" in o:
                        return {opt: (0.95 if opt == o else 0.01) for opt in opciones}
                    if "HbA1c" in pregunta and "HbA1c" in o:
                        return {opt: (0.95 if opt == o else 0.01) for opt in opciones}
                    if "renal" in pregunta and "VFG" in o:
                        return {opt: (0.95 if opt == o else 0.01) for opt in opciones}
                    if "insulina" in pregunta and "Sin insulina" in o:
                        return {opt: (0.95 if opt == o else 0.01) for opt in opciones}
                    if "estudios" in pregunta and "estudios" in o:
                        return {opt: (0.95 if opt == o else 0.01) for opt in opciones}
                return {opt: (0.9 if opt == OPCION_SIN_INFO else 0.01) for opt in opciones}

            # Decisión: devuelve baja confianza (0.52) específicamente para insulina -> debe ir a sin_info
            if "insulina" in pregunta:
                return {"cumple": 0.48, "no_cumple": 0.52, "sin_info": 0.0}
            if "estudio" in pregunta or "renal" in pregunta:
                return {"cumple": 0.02, "no_cumple": 0.96, "sin_info": 0.02}
            return {"cumple": 0.95, "no_cumple": 0.03, "sin_info": 0.02}

        ext = DrexExtractor(
            base_url="https://api.nace.ai/v1",
            api_key="key",
            model="drex-v2.0",
            confidence_threshold=0.65,
            decision_client=fake_drex,
        )
        out = ext.evaluar_nota(NOTA_LIMPIA, ya_anonimizada=True)

        # Por baja confianza (0.52 < 0.65), insulina queda sin_info y paciente pasa a revisar (R5)
        self.assertEqual(out["criterios"]["insulina"]["estado"], "sin_info")
        self.assertEqual(out["resultado"], "revisar")
        for c_data in out["criterios"].values():
            self.assertTrue(verificar_cita_literal(c_data["evidencia"], NOTA_LIMPIA["texto"]))


if __name__ == "__main__":
    unittest.main()
