# Especificación Técnica — Cristi (Problema 3 · IA y Datos)

Este documento traduce el enunciado del **Problema 3 (Estudios clínicos: aviso al médico de un posible candidato)** en requisitos técnicos, contratos de datos, arquitectura del pipeline y plan de verificación para el desarrollo de **Cristi**.

---

## 1. Actores y Necesidades

| Actor | Rol en el flujo | Requisito principal |
| :--- | :--- | :--- |
| **Médico tratante** | Recibe el aviso y decide si conversa con el paciente. | Aviso breve (≤ 60 palabras), solo `PAC-###`, con evidencia textual exacta por criterio y registro de su decisión (`visto`, `aceptó evaluar`, `descartó`). |
| **Equipo científico** | Define criterios de `EST-01`, confirma elegibilidad y valida el rendimiento. | Saber qué criterios faltan (`sin información`) para solicitar el dato, contar con métricas cuantitativas vs. baseline y análisis de errores. |
| **Responsable de privacidad** | Audita cumplimiento de protección de datos personales. | Cero fuga de PII (nombres, teléfonos, correos, RUT) tanto en salidas como en cualquier payload enviado a modelos externos. |

---

## 2. Insumos del Desafío

| Archivo | Uso en Cristi |
| :--- | :--- |
| `criterios_EST-01.md` | Fuente de verdad de los criterios de inclusión/exclusión y variantes lingüísticas esperadas. |
| `notas_clinicas.csv` | 60 notas sintéticas (80–200 palabras): `nota_id`, `paciente_id`, tipo de identificador, sexo biológico (código N°231), `medico_id`, `texto`. Incluye 10 notas con PII inventada. |
| `etiquetas.csv` | Ground truth de 30 notas (`10 candidato`, `14 no_candidato`, `6 revisar`) con el valor esperado de cada criterio. |
| `ejemplos_aceptacion.json` | Casos de referencia para validar `CA4`, `CA5` y el resto de criterios de aceptación. |
| `CODIGOS_N231.md` | Tablas de Norma Técnica N°231 (tipo de identificador, sexo biológico) y código CIE-10 `E11` (diabetes tipo 2). |
| `LEEME.txt` | Declaración de datos 100 % ficticios. |

---

## 3. Reglas de Negocio (R1–R8) y Diseño Técnico

### R1 — Criterios del estudio `EST-01`
Cada nota se evalúa sobre **8 criterios independientes** (4 de inclusión y 4 de exclusión):

| ID | Tipo | Criterio | Condición de `cumple` | Casos borde a contemplar |
| :--- | :--- | :--- | :--- | :--- |
| `INC_DM2` | Inclusión | Diabetes tipo 2 (`CIE-10: E11`) | Diagnóstico de DM2 / diabetes mellitus tipo 2 / E11. | Distinguir DM1, prediabetes, diabetes gestacional o antecedente familiar (*"madre con DM2"*). |
| `INC_EDAD` | Inclusión | Edad 40–75 años | `40 <= edad <= 75`. | Límites exactos (40 y 75 cumplen; 39 y 76 no cumplen). |
| `INC_ANTIGUEDAD` | Inclusión | Diagnóstico ≥ 1 año | Duración de DM2 ≥ 12 meses / ≥ 1 año. | *"Diagnóstico reciente"*, *"hace 6 meses"* (`no cumple`), *"desde 2021"* (calcular respecto a fecha de referencia o año de la nota). |
| `INC_HBA1C` | Inclusión | HbA1c 7,5 %–10 % | `7.5 <= hba1c <= 10.0`. | Coma vs. punto decimal (`7,8%` vs `7.8%`), valores sin unidad explícita, ausencia de valor (`sin información` → CA4). |
| `EXC_EMBARAZO` | Exclusión | Embarazo | Gestación / embarazo en curso. | Negaciones (*"niega embarazo"*, *"test de embarazo negativo"* → `no cumple`). Sexo biológico masculino (código N°231) puede apoyar descarte si corresponde según `etiquetas.csv` *(validar contra ground truth)*. |
| `EXC_IRG` | Exclusión | Insuficiencia renal grave | ERC estadio 4–5, TFG/VFG muy baja (< 30 ml/min), diálisis, *"insuficiencia renal grave/severa"*. | Distinguir ERC leve/moderada o función renal normal (*"sin compromiso renal"* → `no cumple`). |
| `EXC_INSULINA` | Exclusión | Uso de insulina | Uso actual de insulina (NPH, glargina, rápida, etc.). | Negaciones (*"no usa insulina"*, *"sin insulina"*, *"suspendió insulina"* → evaluar con cuidado según redacción). |
| `EXC_OTRO_ESTUDIO` | Exclusión | Otro estudio (últimos 6 meses) | Participación en ensayo/estudio clínico en ≤ 6 meses. | Participación antigua (*"hace 2 años"* → `no cumple`) o negación explícita. |

### R2 y R3 — Salida por criterio y verificación literal de citas
- Valores permitidos por criterio: `cumple`, `no_cumple`, `sin_informacion`.
- Si el estado es `cumple` o `no_cumple`, debe incluir `evidencia` (cita textual). Si es `sin_informacion`, `evidencia` es `null` o cadena vacía (salvo mención explícita de dato pendiente, que también debe ser literal).
- **Verificador determinista (`CA2`):**
  ```python
  assert cita in texto_nota_anonimizada  # Coincidencia literal exacta (substring)
  ```
  Si el extractor devuelve una cita con parafraseo o alteración, el verificador la rechaza automáticamente (reintento acotado o degradación segura a `sin_informacion`).

### R4 y R5 — Motor de decisión conservador
Regla determinista aplicada sobre los 8 criterios ya validados:

1. Si **alguna inclusión** es `no_cumple` **O** **alguna exclusión** es `cumple` → **`no_candidato`**.
2. Si **todas las inclusiones** son `cumple` **Y** **todas las exclusiones** son `no_cumple` → **`candidato`** (*posible candidato*).
3. En cualquier otro caso (al menos un criterio en `sin_informacion` sin criterios descartantes) → **`revisar`**.

> **Nota sobre R5 (`CA1`):** Ante ambigüedad en un criterio (por ejemplo, una abreviación confusa o negación incierta), el extractor debe preferir `sin_informacion` antes que afirmar un criterio descartante sin evidencia sólida. Así se protege la restricción estricta de `0` falsos negativos graves (`candidato → no_candidato`).

### R6 — Capa de anonimización (PII Redaction)
Se ejecuta **siempre antes** del extractor y antes de cualquier log o llamada a modelo:
- **RUT chilenos:** regex para `XX.XXX.XXX-K`, `XXXXXXXX-K`, con puntos/espacios opcionales → `[RUT_OCULTO]`.
- **Correos electrónicos:** regex estándar RFC simplificado → `[EMAIL_OCULTO]`.
- **Teléfonos:** formatos `+56 9 XXXX XXXX`, `9XXXXXXXX`, `+56 2 ...`, guiones/espacios → `[TELEFONO_OCULTO]`.
- **Nombres propios:** detección contextual (ej. *"Paciente: Nombre Apellido"*, *"Sr./Sra./Don/Doña ..."*, *"Dr./Dra. ..."*) + NER local en español (ej. spaCy `es_core_news_md` o heurística calibrada con diccionario de términos clínicos para no borrar epónimos médicos como *"Parkinson"* o *"Alzheimer"*) → `[NOMBRE_OCULTO]`.
- **Regla de oro:** El identificador `PAC-###` **sí se conserva** porque es el código anónimo requerido por `R7`.

### R7 — Aviso al médico y registro de estado
- **Límite estricto:** `len(aviso.split()) <= 60` palabras (validado programáticamente antes de emitir).
- **Contenido obligatorio:**
  - Código `PAC-###` (sin PII).
  - Estado sugerido (`posible candidato` o `revisar`).
  - Resumen compacto de criterios cumplidos y criterios faltantes (`sin_informacion`).
  - Recordatorio implícito o explícito de validación clínica (no contacta al paciente).
- **Trazabilidad de estado del médico:** registro estructurado por `(nota_id, paciente_id, medico_id)` con campos:
  - `estado_medico`: `"pendiente" | "visto" | "acepto_evaluar" | "descarto"`
  - `timestamp_actualizacion`
  - `comentario_opcional`

### R8 — Evaluación y baseline
- **Baseline de palabras clave:** Regla simple transparente (búsqueda de keywords/regex básicos sin manejo fino de negaciones ni contexto) evaluada sobre exactamente las mismas 30 notas de `etiquetas.csv`.
- **Asistente Cristi:** Evaluado con las mismas métricas + desglose por criterio + auditoría de citas (`CA2`) + auditoría de privacidad (`CA3`) + costo por nota.

---

## 4. Contrato de Salida por Nota (JSON)

```json
{
  "nota_id": "N-001",
  "paciente_id": "PAC-001",
  "medico_id": "MED-01",
  "codigo_cie10": "E11",
  "resultado": "revisar",
  "criterios": {
    "INC_DM2": {
      "estado": "cumple",
      "evidencia": "Paciente con diagnóstico de diabetes mellitus tipo 2"
    },
    "INC_EDAD": {
      "estado": "cumple",
      "evidencia": "58 años"
    },
    "INC_ANTIGUEDAD": {
      "estado": "cumple",
      "evidencia": "en control desde hace 3 años"
    },
    "INC_HBA1C": {
      "estado": "sin_informacion",
      "evidencia": null
    },
    "EXC_EMBARAZO": {
      "estado": "no_cumple",
      "evidencia": "niega embarazo"
    },
    "EXC_IRG": {
      "estado": "no_cumple",
      "evidencia": "función renal conservada"
    },
    "EXC_INSULINA": {
      "estado": "no_cumple",
      "evidencia": "en tratamiento con metformina, sin insulina"
    },
    "EXC_OTRO_ESTUDIO": {
      "estado": "sin_informacion",
      "evidencia": null
    }
  },
  "aviso_medico": "PAC-001 requiere revisión para EST-01 (E11). Cumple: DM2, edad (58), antigüedad (3 años); sin embarazo, sin IR grave ni insulina. Falta verificar: HbA1c y participación en otros estudios (6 meses). Decisión sujeta a criterio médico.",
  "aviso_palabras": 37,
  "estado_medico": "pendiente",
  "pii_detectada_y_oculta": 0
}
```

---

## 5. Plan de Verificación de Criterios de Aceptación (CA1–CA7)

| ID | Condición de aceptación | Prueba automatizada / verificación |
| :--- | :--- | :--- |
| **CA1** | Ninguno de los 10 `candidato` de `etiquetas.csv` queda como `no_candidato`. | `assert count(y_true == "candidato" and y_pred == "no_candidato") == 0` |
| **CA2** | Todas las citas de la salida aparecen literalmente en la nota correspondiente. | Para cada nota y criterio con cita no nula: `assert cita in nota_texto_procesado` (y sin PII). |
| **CA3** | En las 10 notas con PII inventada, ningún dato personal aparece en la salida ni en payloads externos. | Verificar que ninguno de los tokens PII detectados/etiquetados aparezca en prompts, logs, JSON ni `aviso_medico`. |
| **CA4** | Nota sin valor de HbA1c → `INC_HBA1C = sin_informacion` y resultado `revisar` (si no hay exclusión/incumplimiento). | Test unitario con el caso de `ejemplos_aceptacion.json`. |
| **CA5** | Nota con uso de insulina → `EXC_INSULINA = cumple` con cita literal y resultado `no_candidato`. | Test unitario con el caso de `ejemplos_aceptacion.json`. |
| **CA6** | Todo aviso tiene ≤ 60 palabras y cero datos personales. | `assert len(aviso.split()) <= 60` y escaneo PII negativo sobre cada aviso generado. |
| **CA7** | `README.md` muestra métrica de Cristi, métrica de la regla simple y 3 errores explicados. | Revisión final de `README.md` sincronizada con la salida de `src/evaluate.py`. |

---

## 6. Diferenciadores ("Suma si…")

1. **Codificación CIE-10 (`E11`):** Incluir `codigo_cie10: "E11"` cuando se detecta diabetes tipo 2 y mapear códigos de Norma Técnica N°231 (`CODIGOS_N231.md`).
2. **Análisis de errores por criterio:** Matriz de confusión global + tabla de aciertos/errores desglosada por cada uno de los 8 criterios.
3. **Suite de estrés lingüístico:** Casos de prueba dedicados a negaciones (*"no usa insulina"*, *"descarta embarazo"*), abreviaciones (*"DM2"*, *"IRC"*, *"HbA1c"*), y frases ambiguas (*"evaluar inicio de insulina"*).
4. **Cero servicios pagados:** Pipeline reproducible 100 % local (o híbrido determinista + LLM local) con costo `USD $0,00` por nota.
