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

### Estándares Norma Técnica N°231 (MINSAL / DEIS v4.0)
Aunque su uso es opcional, **Cristi** incorpora estas tablas oficiales desde `data/raw/codigos_n231/` (listas `v1.0.0`) para sumar interoperabilidad y puntos extra:
- **Formato técnico de las listas oficiales:** `UTF-8 con BOM` (`utf-8-sig`), separador `;`, columnas `Código;Valor` (a diferencia de los CSV del desafío, que usan `,` y fechas `AAAA-MM-DD`).
- **Tipo de identificador (`tipo_identificador_v1.0.0.csv`):** `7` = *Número de Historia Clínica*.
- **Sexo biológico (`sexo_biologico_v1.0.0.csv`):** `1` = *Hombre*, `2` = *Mujer* (usado además junto con la edad para marcar `embarazo = no_aplica`).
- **Codificación diagnóstica (CIE-10):** `E11` = *Diabetes mellitus tipo 2*.
- **Nota de datos ficticios:** Cualquier código DEIS de establecimiento `999001` en adelante es inventado.

---

## 3. Reglas de Negocio (R1–R8) y Diseño Técnico

### R1 — Criterios del estudio `EST-01`
Fecha de referencia oficial: **`2026-12-16`**. Cada nota se evalúa sobre **7 criterios independientes** (3 de inclusión y 4 de exclusión), alineados exactamente con las columnas de `data/raw/etiquetas.csv`:

| Columna | Tipo | Criterio | Condición de `cumple` | Casos borde a contemplar |
| :--- | :--- | :--- | :--- | :--- |
| `edad` | Inclusión | Edad 40–75 años | `40 <= edad <= 75`. | Límites exactos (40 y 75 cumplen; 39 y 76 no cumplen). |
| `diagnostico` | Inclusión | DM2 (`CIE-10: E11`) ≥ 1 año | Diabetes mellitus tipo 2 diagnosticada hace 1 año o más (respecto a `2026-12-16`). | Distinguir DM1 (*"Diabetes mellitus tipo 1"* → `no_cumple`), diagnóstico reciente (< 1 año, ej. *"octubre de 2026"* → `no_cumple`) o falta de fecha/confirmación (`sin_info`). |
| `hba1c` | Inclusión | HbA1c 7,5 %–10,0 % | `7.5 <= hba1c <= 10.0`. | Coma vs. punto decimal (`7,8 %` vs `7.8%`), *"hemoglobina glicosilada"*, ausencia de valor (`sin_info` → `NOTA-025`, `CA4`). |
| `embarazo` | Exclusión | Embarazo | Gestación / embarazo en curso. | Si `sexo_biologico_codigo == 1` (hombre) **o** `edad > 50` → **`no_aplica`**. Negaciones (*"Test de embarazo negativo"*, *"niega embarazo"*) → `no_cumple`. Mujer ≤ 50 sin mención → `sin_info`. |
| `renal` | Exclusión | Insuficiencia renal grave | `VFG < 30 mL/min` o diagnóstico explícito de insuficiencia renal grave/severa. | `VFG >= 30 mL/min` → `no_cumple`. Ausencia de dato renal → `sin_info`. |
| `insulina` | Exclusión | Uso de insulina | Uso actual de insulina en medicamentos/tratamiento (`NOTA-028`, `CA5`). | Negaciones (*"No usa insulina"*, *"Sin insulina"*) → `no_cumple`. Lista de medicamentos sin mencionar ni negar insulina → evaluar si corresponde `sin_info` o `no_cumple` según `etiquetas.csv`. |
| `otro_estudio` | Exclusión | Otro estudio (últimos 6 meses) | Participación actual o finalizada hace ≤ 6 meses (desde `2026-06-16` en adelante). | Participación antigua (*"terminó en enero de 2025"* → `no_cumple`), *"No participa en otros estudios clínicos"* → `no_cumple`, sin mención → `sin_info`. |

### R2 y R3 — Salida por criterio y verificación literal de citas
- Valores permitidos por criterio (según `etiquetas.csv`): `cumple`, `no_cumple`, `sin_info`, `no_aplica`.
- Si el estado es `cumple` o `no_cumple`, debe incluir `evidencia` (cita textual literal de la nota). Si es `sin_info`, `evidencia` es `null`. Si es `no_aplica` (embarazo por sexo/edad), puede citar la edad/sexo de la nota o marcar regla demográfica N°231.
- **Verificador determinista (`CA2`):**
  ```python
  assert cita in texto_nota_anonimizada  # Coincidencia literal exacta (substring)
  ```
  Si el extractor devuelve una cita con parafraseo o alteración, el verificador la rechaza automáticamente (reintento acotado o degradación segura a `sin_info`).

### R4 y R5 — Motor de decisión conservador
Regla determinista aplicada sobre los 7 criterios ya validados:

1. Si **alguna inclusión** (`edad`, `diagnostico`, `hba1c`) es `no_cumple` **O** **alguna exclusión** (`embarazo`, `renal`, `insulina`, `otro_estudio`) es `cumple` → **`no_candidato`**.
2. Si **las 3 inclusiones** son `cumple` **Y** **las 4 exclusiones** son `no_cumple` o `no_aplica` → **`candidato`** (*posible candidato*).
3. En cualquier otro caso (al menos un criterio en `sin_info` sin criterios descartantes) → **`revisar`**.

> **Nota sobre R5 (`CA1`):** Ante ambigüedad en un criterio (por ejemplo, una abreviación confusa o negación incierta), el extractor debe preferir `sin_info` antes que afirmar un criterio descartante sin evidencia sólida. Así se protege la restricción estricta de `0` falsos negativos graves (`candidato → no_candidato`).

### R6 — Capa de anonimización en dos niveles (PII Redaction + Safeguard NER)
Se ejecuta **siempre antes** del extractor y antes de cualquier log o llamada a modelo, combinando dos capas 100 % locales (defensa en profundidad):
1. **Capa 1 — Filtro determinista (Regex local):**
   - **RUT chilenos:** regex para `XX.XXX.XXX-K`, `XXXXXXXX-K`, con puntos/espacios opcionales **sin exigir dígito verificador válido** (según `LEEME.txt`, los RUT ficticios tienen DV inválido a propósito) → `[RUT_OCULTO]`.
   - **Correos electrónicos:** regex estándar → `[EMAIL_OCULTO]`.
   - **Teléfonos:** formatos `+56 9 XXXX XXXX`, `9XXXXXXXX`, `+56 2 ...`, guiones/espacios → `[TELEFONO_OCULTO]`.
   - **Bloques de contacto:** patrones como `Datos de contacto: ...`, `Nombre: ...`, `Paciente: ...`, `Sr./Sra.` → `[NOMBRE_OCULTO]`.
2. **Capa 2 — Safeguard con modelo NER local (`spaCy es_core_news_lg`, CPU, sin salir a internet):**
   - Se añade un modelo NER local como respaldo para capturar datos personales (por ejemplo, nombres sueltos sin encabezado) que puedan saltarse las convenciones cubiertas por las regex.
   - **Resultado del benchmark comparativo (sin regex, 60 notas reales + estrés, `outputs/benchmark_ner_results.json`):**

| Modelo NER local (sin regex) | Nombres reales | Teléfonos | Emails | Falsos positivos (60 notas) | Tiempo (60 notas, CPU) | Conclusión |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `spaCy es_core_news_md` | `10/10` | `0/4` | `0/6` | `163` en `60/60` (`Diabetes`, `Paciente`, `Peso`) | `1,04 s` | Descartado: rompe citas clínicas (`CA2`). |
| **`spaCy es_core_news_lg`** | **`10/10`** | `0/4` | `0/6` | **`0` en `0/60` notas** | **`1,04 s`** | **Elegido como Capa 2 (safeguard de nombres).** |
| `GLiNER multi-v2.1` | `10/10` | `4/4` | `0/6` | `54` en `44/60` (`Paciente hombre/mujer`) | `15,71 s` | Descartado: 15× más lento y daña texto clínico. |

   - **Decisión final:** Se combina **Capa 1 (Regex)** para RUTs (incluso DV inválido), teléfonos (`4/4`), correos (`6/6`) y encabezados de contacto, con **Capa 2 (`spaCy es_core_news_lg`)** como *safeguard* para nombres sueltos sin encabezado (captura `10/10` reales y `3/3` nombres sueltos de estrés con `0` falsos positivos clínicos en las 60 notas).
   - **Auditoría por capa sobre las 60 notas (`outputs/anonimizacion_auditoria.json`):**
     - **Capa 1 (Regex):** `20` entidades ocultas en `10/60` notas (`10` nombres, `6` correos, `4` teléfonos, `0` RUT en este paquete).
     - **Capa 2 (`spaCy es_core_news_lg` sobre texto post-regex):** `0` entidades residuales (confirma que no quedaron nombres sueltos tras Capa 1; en pruebas unitarias de estrés con nombres sin encabezado, Capa 1 = `0` y Capa 2 atrapa `2/2` preservando `HbA1c 8,1 %`).
     - **Comparativa aislada (solo NER, sin regex):** `10/10` nombres reales detectados en `10/60` notas (`0` falsos positivos clínicos).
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
  "nota_id": "NOTA-025",
  "paciente_id": "PAC-325",
  "medico_id": "MED-01",
  "codigo_cie10": "E11",
  "resultado": "revisar",
  "criterios": {
    "edad": {
      "estado": "cumple",
      "evidencia": "Paciente hombre de 58 años"
    },
    "diagnostico": {
      "estado": "cumple",
      "evidencia": "Diabetes mellitus tipo 2 diagnosticada en abril de 2018"
    },
    "hba1c": {
      "estado": "sin_info",
      "evidencia": null
    },
    "embarazo": {
      "estado": "no_aplica",
      "evidencia": "Paciente hombre de 58 años"
    },
    "renal": {
      "estado": "no_cumple",
      "evidencia": "VFG estimada 71 mL/min"
    },
    "insulina": {
      "estado": "no_cumple",
      "evidencia": "No usa insulina"
    },
    "otro_estudio": {
      "estado": "no_cumple",
      "evidencia": "No participa en otros estudios clínicos"
    }
  },
  "aviso_medico": "PAC-325 requiere revisión para EST-01 (E11). Cumple edad y diagnóstico DM2; sin exclusiones (VFG 71, no usa insulina, sin otros estudios). Falta verificar: HbA1c. Decisión sujeta a criterio médico.",
  "aviso_palabras": 31,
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
| **CA4** | Nota sin valor de HbA1c (`NOTA-025`) → `hba1c = sin_info` y resultado `revisar`. | Test unitario con `NOTA-025` de `ejemplos_aceptacion.json`. |
| **CA5** | Nota con uso de insulina (`NOTA-028`) → `insulina = cumple` con cita literal y resultado `no_candidato`. | Test unitario con `NOTA-028` de `ejemplos_aceptacion.json`. |
| **CA6** | Todo aviso tiene ≤ 60 palabras y cero datos personales. | `assert len(aviso.split()) <= 60` y escaneo PII negativo sobre cada aviso generado. |
| **CA7** | `README.md` muestra métrica de Cristi, métrica de la regla simple y 3 errores explicados. | Revisión final de `README.md` sincronizada con la salida de `src/evaluate.py`. |

---

## 6. Diferenciadores ("Suma si…")

1. **Codificación CIE-10 (`E11`):** Incluir `codigo_cie10: "E11"` cuando se detecta diabetes tipo 2 y mapear códigos de Norma Técnica N°231 (`CODIGOS_N231.md`).
2. **Análisis de errores por criterio:** Matriz de confusión global + tabla de aciertos/errores desglosada por cada uno de los 7 criterios.
3. **Suite de estrés lingüístico:** Casos de prueba dedicados a negaciones (*"no usa insulina"*, *"descarta embarazo"*), abreviaciones (*"DM2"*, *"IRC"*, *"HbA1c"*), y frases ambiguas (*"evaluar inicio de insulina"*).
4. **Ruta a cero servicios pagados:** En prototipo corre vía OpenRouter (`USD $0,000456/nota` sobre texto anonimizado); al ser *open-weight* (Apache 2.0), soporta despliegue local/*on-premise* sin API key mediante `MAMMOTH_BASE_URL` con costo marginal `USD $0,00` por nota.
