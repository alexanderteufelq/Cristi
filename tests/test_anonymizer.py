"""Pruebas unitarias y de aceptación (CA3) para el anonimizador en dos capas (Regex + spaCy NER)."""

import csv
import unittest
from pathlib import Path

from src.anonymizer import anonimizar_texto, detectar_pii_residual


NOTAS_RAW = Path("data/raw/notas_clinicas.csv")

# PII inventada presente en las 10 notas de prueba de data/raw/notas_clinicas.csv
PII_CONOCIDA_DATASET = {
    "NOTA-009": ["Fernanda Vergara Pizarro", "+56 9 5550 5687"],
    "NOTA-016": ["Constanza Rojas Fuentes", "+56 9 5550 4118"],
    "NOTA-019": ["Nicolás Tapia Campos", "+56 9 5550 3040"],
    "NOTA-030": ["Camila Contreras Vergara", "camila.contreras8@correo-ficticio.cl"],
    "NOTA-035": ["Antonia Vergara Campos", "antonia.vergara12@correo-ficticio.cl"],
    "NOTA-041": ["Javiera Tapia Campos", "javiera.tapia22@correo-ficticio.cl"],
    "NOTA-046": ["Nicolás Núñez Araya", "+56 9 5550 3208"],
    "NOTA-047": ["Joaquín Contreras Araya", "joaquin.contreras30@correo-ficticio.cl"],
    "NOTA-050": ["Javiera Pizarro Fuentes", "javiera.pizarro34@correo-ficticio.cl"],
    "NOTA-055": ["Antonia Núñez Núñez", "antonia.nunez9@correo-ficticio.cl"],
}


class TestAnonymizer(unittest.TestCase):
    def test_ca3_todas_las_notas_dataset_sin_pii(self) -> None:
        """CA3: Ninguno de los datos personales de las 10 notas aparece tras anonimizar (2 capas)."""
        with NOTAS_RAW.open("r", encoding="utf-8") as f:
            notas = {row["nota_id"]: row["texto"] for row in csv.DictReader(f)}

        self.assertEqual(len(notas), 60)

        notas_con_pii = 0
        for nota_id, texto in notas.items():
            res = anonimizar_texto(texto, usar_regex=True, usar_ner=True)
            if res.contenia_pii:
                notas_con_pii += 1

            # Cero PII residual detectada (ni por regex ni por NER)
            self.assertEqual(
                detectar_pii_residual(res.texto_anonimizado, usar_ner=True),
                [],
                f"PII residual en {nota_id}",
            )

            # Verificar explícitamente que los tokens inventados desaparecieron
            if nota_id in PII_CONOCIDA_DATASET:
                self.assertTrue(res.contenia_pii, f"Debía detectar PII en {nota_id}")
                for token_pii in PII_CONOCIDA_DATASET[nota_id]:
                    self.assertNotIn(
                        token_pii,
                        res.texto_anonimizado,
                        f"Se filtró '{token_pii}' en {nota_id}",
                    )
                    for parte in token_pii.split():
                        if len(parte) > 3 and "@" not in parte and not parte.isdigit():
                            self.assertNotIn(parte, res.texto_anonimizado)

        # Exactamente las 10 notas con PII real (0 falsos positivos en las otras 50)
        self.assertEqual(notas_con_pii, 10)

    def test_capa2_ner_atrapa_nombres_sueltos_sin_encabezado(self) -> None:
        """Safeguard: Capa 2 (spaCy NER) atrapa nombres sueltos que se saltan Capa 1 (regex)."""
        texto = "Llamar a Pedro Soto Morales por resultado de HbA1c 8,1 % y avisar a Valentina Muñoz."
        solo_regex = anonimizar_texto(texto, usar_regex=True, usar_ner=False)
        hibrido = anonimizar_texto(texto, usar_regex=True, usar_ner=True)

        # Regex no tenía encabezado para estos nombres sueltos
        self.assertEqual(solo_regex.total_regex, 0)
        # Capa 2 (NER) sí los detecta y oculta
        self.assertGreaterEqual(hibrido.total_ner, 2)
        self.assertNotIn("Pedro Soto Morales", hibrido.texto_anonimizado)
        self.assertNotIn("Valentina Muñoz", hibrido.texto_anonimizado)
        # Y preserva el dato clínico intacto para CA2
        self.assertIn("HbA1c 8,1 %", hibrido.texto_anonimizado)

    def test_preserva_contenido_clinico_y_codigo_paciente(self) -> None:
        """Anonimizar en 2 capas no debe alterar datos clínicos ni PAC-###."""
        texto = (
            "Código PAC-309. Paciente mujer de 71 años. "
            "Diabetes mellitus tipo 2 diagnosticada en septiembre de 2018. "
            "HbA1c 6,8 %, VFG estimada 69 mL/min. Sin insulina. "
            "Datos de contacto: Fernanda Vergara Pizarro, teléfono +56 9 5550 5687."
        )
        res = anonimizar_texto(texto, usar_regex=True, usar_ner=True)
        self.assertIn("PAC-309", res.texto_anonimizado)
        self.assertIn("Paciente mujer de 71 años", res.texto_anonimizado)
        self.assertIn("HbA1c 6,8 %", res.texto_anonimizado)
        self.assertIn("VFG estimada 69 mL/min", res.texto_anonimizado)
        self.assertIn("Sin insulina", res.texto_anonimizado)
        self.assertNotIn("Fernanda", res.texto_anonimizado)
        self.assertNotIn("5550 5687", res.texto_anonimizado)

    def test_oculta_rut_con_dv_invalido_y_formatos_variados(self) -> None:
        """LEEME.txt: Los RUT ficticios tienen DV inválido y deben ocultarse igual."""
        texto = (
            "Paciente: Carlos Soto Díaz, RUT 12.345.678-0, "
            "segundo identificador 9876543-K, correo c.soto@test.cl, "
            "fono +56 2 2345 6789."
        )
        res = anonimizar_texto(texto, usar_regex=True, usar_ner=True)
        self.assertNotIn("Carlos", res.texto_anonimizado)
        self.assertNotIn("12.345.678-0", res.texto_anonimizado)
        self.assertNotIn("9876543-K", res.texto_anonimizado)
        self.assertNotIn("c.soto@test.cl", res.texto_anonimizado)
        self.assertNotIn("2345 6789", res.texto_anonimizado)
        self.assertEqual(detectar_pii_residual(res.texto_anonimizado, usar_ner=True), [])

    def test_oculta_telefonos_con_dos_puntos_y_sin_prefijo_56(self) -> None:
        """Capa 1 oculta teléfonos chilenos con ':' o sin +56 sin dañar datos clínicos."""
        texto = (
            "HbA1c 8,4 %, VFG 72 mL/min. "
            "Teléfono: 9 5550 5687, Cel: 987654321, llamar al 912345678."
        )
        res = anonimizar_texto(texto, usar_regex=True, usar_ner=False)
        self.assertNotIn("5550 5687", res.texto_anonimizado)
        self.assertNotIn("987654321", res.texto_anonimizado)
        self.assertNotIn("912345678", res.texto_anonimizado)
        self.assertIn("HbA1c 8,4 %", res.texto_anonimizado)
        self.assertIn("VFG 72 mL/min", res.texto_anonimizado)
        self.assertEqual(detectar_pii_residual(res.texto_anonimizado, usar_ner=False), [])


if __name__ == "__main__":
    unittest.main()
