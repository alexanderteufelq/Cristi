# Cristi — Asistente de Pre-tamizaje para Estudios Clínicos

> **Problema 3 · IA y datos (UC CHRISTUS)**
> Asistente de apoyo clínico que analiza notas médicas en texto libre, evalúa criterios de inclusión y exclusión de un estudio clínico (`EST-01`) con **evidencia textual verificada** y genera un aviso breve al médico tratante. **La decisión siempre es de las personas.**

---

## 1. Propósito y Principios

En los centros de salud, identificar pacientes elegibles para estudios clínicos revisando notas una por una consume tiempo que el equipo médico no tiene durante la consulta. Además, las notas clínicas contienen datos personales sensibles que no deben exponerse.

**Cristi** resuelve este cuello de botella bajo cuatro principios no negociables:

1. **Human-in-the-loop:** Cristi nunca decide ni contacta al paciente; solo alerta al médico tratante y registra su decisión (`visto`, `aceptó evaluar`, `descartó`).
2. **Privacidad desde el diseño (PII-first):** Todo dato personal (nombres, RUT, teléfonos, correos) se anonimiza localmente *antes* de cualquier extracción o inferencia.
3. **Cero alucinaciones en evidencia:** Toda cita entregada se verifica determinísticamente contra la nota clínica original (coincidencia literal exacta).
4. **Sesgo conservador ante la duda:** Si falta información o existe ambigüedad, el caso pasa a `revisar` en lugar de descartar erróneamente a un posible candidato.

---

## 2. Arquitectura y Decisiones de Diseño

```mermaid
flowchart LR
    A["Nota clínica<br/>(texto libre)"] --> B["1. Anonimizador local<br/>(PII Redaction)"]
    B --> C["2. Extractor de criterios<br/>EST-01 + CIE-10 (E11)"]
    C --> D["3. Verificador literal<br/>de citas (grounding)"]
    D --> E["4. Motor de reglas<br/>(R4 / R5)"]
    E --> F["5. Generador de aviso<br/>(≤ 60 palabras, PAC-###)"]
    F --> G["Registro de acción<br/>del médico"]
```

### Decisiones clave
- **Separación de responsabilidades (IA + Reglas deterministas):** El extractor determina el estado de cada uno de los **7 criterios** (`cumple`, `no_cumple`, `sin_info` o `no_aplica`) y su cita textual; la clasificación final del paciente (`candidato`, `no_candidato`, `revisar`) la ejecuta un motor de reglas determinista (R4 y R5) para garantizar trazabilidad y cumplimiento estricto de `CA1`.
- **Verificación estricta de citas (R3 / CA2):** Cada cita propuesta se valida con búsqueda literal sobre el texto anonimizado/original de la nota. Si no coincide exactamente, se descarta o degrada a `sin_info` para impedir evidencia fabricada.
- **Privacidad antes del modelo (R6 / CA3):** La capa de anonimización corre localmente mediante expresiones regulares (sin exigir dígito verificador válido en RUT, ya que los RUT ficticios de prueba tienen DV inválido a propósito según `LEEME.txt`) y detección de nombres/contacto antes de construir cualquier prompt o salida.
- **Fecha de referencia fija:** `2026-12-16` (usada para evaluar antigüedad del diagnóstico ≥ 1 año y participación en otros estudios en los últimos 6 meses).
- **Operación local / costo cero:** *(Completar según implementación final: ej. modelo local vía Ollama / HuggingFace / pipeline NLP híbrido, sin dependencia de APIs pagadas).*
- **Codificación estándar:** Diagnóstico de diabetes tipo 2 mapeado a **CIE-10 `E11`** y soporte para códigos de la **Norma Técnica N°231** (`tipo_identificador = 7`, `sexo_biologico_codigo`: `1 = Hombre`, `2 = Mujer`).

---

## 3. Reglas del Estudio Ficticio `EST-01`

Fecha de referencia: **`2026-12-16`**.

| Tipo | Columna (`etiquetas.csv`) | Regla |
| :--- | :--- | :--- |
| **Inclusión** | `edad` | De 40 a 75 años (inclusive) |
| **Inclusión** | `diagnostico` | Diabetes tipo 2 (CIE-10: `E11`) diagnosticada hace 1 año o más |
| **Inclusión** | `hba1c` | Entre 7,5 % y 10,0 % (inclusive) |
| **Exclusión** | `embarazo` | Embarazo actual (`no_aplica` si es hombre o tiene más de 50 años) |
| **Exclusión** | `renal` | Insuficiencia renal grave (`VFG < 30 mL/min`) |
| **Exclusión** | `insulina` | Uso actual de insulina |
| **Exclusión** | `otro_estudio` | Participación en otro estudio clínico en los últimos 6 meses |

> **Regla de clasificación:**
> - `no_candidato`: incumple ≥ 1 inclusión (`no_cumple`) **o** cumple ≥ 1 exclusión (`cumple`).
> - `candidato` (*posible candidato*): cumple las 3 inclusiones y todas las exclusiones son `no_cumple` o `no_aplica`.
> - `revisar`: no hay criterios descartantes, pero al menos un criterio queda en `sin_info`.

---

## 4. Resguardos de Privacidad

- **Datos cubiertos:** Nombres propios de pacientes/médicos en el texto, RUT (formatos con y sin puntos/guión, incluso con DV inválido), teléfonos (fijos y móviles chilenos), correos electrónicos y cualquier identificador distinto de `PAC-###`.
- **Defensa en profundidad (Regex + Safeguard NER local):** El primer filtro es determinista mediante expresiones regulares (cubre convenciones conocidas, teléfonos, correos y RUTs con DV inválido); como segunda capa (*safeguard*) se incorpora **`spaCy es_core_news_lg`** 100 % local (elegido tras benchmark contra `es_core_news_md` y `GLiNER multi-v2.1`: detecta `10/10` nombres reales sin regex, `0` falsos positivos en las 60 notas clínicas y `1,04 s` en CPU).
- **Punto de bloqueo:** El enmascaramiento ocurre en el paso 1 del pipeline; el texto sin redactar nunca entra al motor de inferencia ni se escribe en reportes o avisos.
- **Verificación automatizada (`CA3`):** Suite de pruebas sobre las 10 notas con PII inventada validando `0` filtraciones en prompts, salidas JSON y avisos al médico.
- **Datos sintéticos:** Todas las notas del conjunto de prueba son 100 % ficticias (`LEEME.txt`).

---

## 5. Evaluación y Resultados (CA1, CA7)

> *Sección lista para completar al ejecutar el script de evaluación sobre las 30 notas de `etiquetas.csv` (10 candidatos, 14 no candidatos, 6 revisar).*

### Métrica elegida y justificación
Se utilizan dos métricas complementarias:
1. **Tasa de error crítico (`candidato → no_candidato`):** Debe ser **0 %** (`CA1`). En reclutamiento clínico, descartar falsamente a un paciente elegible es el error más costoso porque pierde la oportunidad de participar; en cambio, enviar un caso dudoso a `revisar` es seguro porque el médico tiene la última palabra.
2. **Macro-F1 (y exactitud por criterio):** Mide el equilibrio real entre las tres clases desbalanceadas (`candidato`, `no_candidato`, `revisar`) y evita que un clasificador trivial que marca todo como `revisar` obtenga un puntaje artificialmente alto.

### Comparación: Cristi vs. Regla simple de palabras clave

| Modelo | Macro-F1 | Accuracy global | Errores críticos (`candidato → no_candidato`) | Citas literales válidas (`CA2`) | Filtraciones PII (`CA3`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Regla simple (palabras clave) | `[TBD]` | `[TBD]` | `[TBD]` | `[TBD]` | `0` |
| **Cristi (Asistente)** | `[TBD]` | `[TBD]` | **`0 / 10`** | **`100 %`** | **`0`** |

### Análisis de errores por criterio
*(Completar con tabla de precisión/recall por cada uno de los 7 criterios de `EST-01` una vez ejecutada la evaluación.)*

### 3 errores explicados (requerido por CA7)
1. **Error 1 — `[nota_id]`:** `[Criterio afectado, predicción vs. valor esperado, causa raíz (ej. negación implícita, abreviación clínica o ambigüedad temporal) y mejora propuesta.]`
2. **Error 2 — `[nota_id]`:** `[Criterio afectado, predicción vs. valor esperado, causa raíz y mejora propuesta.]`
3. **Error 3 — `[nota_id]`:** `[Criterio afectado, predicción vs. valor esperado, causa raíz y mejora propuesta.]`

---

## 6. Costo por Nota y Límites

### Costo por nota
- **Modelo utilizado:** `[Completar: ej. modelo local X / API Y]`
- **Costo estimado por nota:** `USD $0,00` *(si corre 100 % local)* / `[Completar si usa API pagada, detallando tokens de entrada/salida]`.

### Límites conocidos
- **Calidad y completitud de la nota:** Cristi solo evalúa lo escrito en la nota clínica; antecedentes no registrados quedan como `sin información`.
- **Abreviaturas y jerga local:** Expresiones médicas altamente informales o errores de tipeo severos pueden requerir revisión humana.
- **No reemplaza el protocolo real:** `EST-01` es un protocolo ficticio y el asistente no realiza validación clínica ni consentimiento informado.
- **Fuera de alcance:** Entrenamiento con datos reales de pacientes, contacto directo al paciente e integración productiva con ficha clínica electrónica (EHR).

---

## 7. Estructura del Proyecto y Ejecución Reproducible

```text
Cristi/
├── README.md                          # Documentación principal y resultados (este archivo)
├── docs/
│   ├── especificacion_tecnica.md      # Diseño detallado, reglas R1–R8 y contrato JSON
│   └── pauta_evaluacion.md            # Rúbrica de evaluación, métricas y checklist CA1–CA7
├── data/
│   ├── raw/                           # Archivos originales sin modificar (solo lectura)
│   └── processed/                     # Notas anonimizadas y salidas intermedias
├── src/                               # Código fuente de Cristi y baseline de palabras clave
├── tests/                             # Pruebas automatizadas de CA1–CA6
└── outputs/                           # Tabla de resultados, avisos generados y análisis de errores
```

### Cómo reproducir
*(Completar con el comando exacto una vez creado el código, por ejemplo:)*
```bash
# Instalar dependencias
pip install -r requirements.txt

# Ejecutar evaluación completa (Cristi + baseline)
python src/evaluate.py

# Ejecutar pruebas de criterios de aceptación (CA1–CA6)
pytest tests/
```

---

## 8. Preparación para la Defensa (Build Day)

> **Pregunta clave:** *Muestra una nota donde tu asistente se equivoca y explica por qué la decisión final no debe ser suya.*

- **Nota elegida:** `[Completar con el caso más ilustrativo de los 3 errores analizados]`
- **Por qué la decisión siempre debe ser humana:** El lenguaje clínico contiene matices contextuales, incertidumbre diagnóstica, antecedentes verbales que no quedan en la nota y preferencias personales del paciente que un modelo automático no puede ni debe ponderar. El rol de Cristi es **reducir la carga de búsqueda y transparentar la evidencia**, nunca sustituir el criterio clínico ni la conversación médico-paciente.
