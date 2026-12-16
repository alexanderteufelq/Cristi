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
- **Operación abierta y desplegable en UC CHRISTUS:** El modelo ganador (**`baseten/mammoth-1`**, repositorio `baselabs/mammoth-1` basado en `Qwen3.5-27B`, licencia *open-weight* **Apache 2.0 + MIT**) corre en el prototipo vía OpenRouter `/api/v1/decisions` sobre texto ya anonimizado (`USD $0,000456/nota`, `0,61 s/nota`), y soporta despliegue local/*on-premise* sin API key mediante `MAMMOTH_BASE_URL` en infraestructura GPU de UC CHRISTUS con soberanía total de datos y costo marginal `$0`.
- **Codificación estándar:** Diagnóstico de diabetes mellitus tipo 2 mapeado a **CIE-10 `E11`** (independiente de la antigüedad ≥ 1 año exigida por `EST-01`) y lectura activa de las tablas oficiales de la **Norma Técnica N°231** (`data/raw/codigos_n231/`: `tipo_identificador = 7`, `sexo_biologico_codigo`: `1 = Hombre`, `2 = Mujer`).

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

Evaluación oficial ejecutada sobre las **30 notas de `data/raw/etiquetas.csv`** (`10 candidato`, `14 no_candidato`, `6 revisar`) y validada en un **test ciego estratificado** (`data/processed/test_holdout.csv`, `20` notas) para evitar sobreajuste. Rúbrica completa en [docs/pauta_evaluacion.md](docs/pauta_evaluacion.md).

### Métrica elegida y justificación
Se utilizan dos métricas complementarias:
1. **Tasa de error crítico (`candidato → no_candidato`):** Debe ser **0 %** (`CA1`). En reclutamiento clínico, descartar falsamente a un paciente elegible es el error más costoso porque pierde la oportunidad de participar; en cambio, enviar un caso dudoso a `revisar` es seguro porque el médico tiene la última palabra.
2. **Macro-F1 (y exactitud por criterio):** Mide el equilibrio real entre las tres clases desbalanceadas (`10 / 14 / 6`) y evita que un clasificador trivial que marca todo como `revisar` obtenga un puntaje artificialmente alto.

### Comparación oficial en `full30` (30 notas etiquetadas)

| Modelo | Gate `CA1–CA6` | Macro-F1 | Accuracy | Errores críticos (`CA1`) | Exactitud 7 criterios (`210`) | Estrés | Citas literales (`CA2`) | PII (`CA3`) | Latencia/nota | Costo real/nota | **Puntaje (100)** |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Regla simple (palabras clave)** | ❌ `NO APTO` | `0,2121` | `46,7 %` | `10 / 10` | `70,0 %` | `2/10` | `205/205` | `0` | `0,09 s` | `$0,000000` | **`46,92`** |
| **Qwen (`qwen/qwen3.7-flash`)** *(benchmark)* | ❌ `NO APTO` | `0,9299` | `93,3 %` | `1 / 10` | `97,1 %` | `6/8` | `204/204` | `0` | `2,43 s` | `$0,000046` | **`89,34`** |
| **ChatGPT (`openai/gpt-6-luna`)** *(benchmark)* | ✅ `APTO` | `1,0000` | `100,0 %` | `0 / 10` | `100,0 %` | `8/8` | `204/204` | `0` | `2,94 s` | `$0,000136` | **`91,00`** |
| **Cristi — Mammoth-1 (`baseten/mammoth-1`)** 🏆 | ✅ **`APTO`** | **`1,0000`** | **`100,0 %`** | **`0 / 10`** | **`100,0 %`** | **`10/10`** | **`204/204`** | **`0`** | **`0,61 s`** | **`$0,000456`** | **`98,00`** |

> En el **test ciego (`test_holdout`, `n=20`)**, **Mammoth-1** mantuvo **`98,00 / 100`** (`20/20`, `10/10` pruebas de estrés con negaciones, abreviaturas y frases ambiguas, `136/136` citas, `0,66 s/nota`) y en la **corrida completa de las 60 notas** (`outputs/resultados_60_notas.csv`) obtuvo `408/408` citas literales (`CA2`), `0` filtraciones PII (`CA3`) y `32/32` avisos válidos (`CA6`, promedio `USD $0,000457/nota`). Los 2 puntos restantes a `100/100` corresponden al costo de API en prototipo (`$0,000456/nota` vs. `$0` en despliegue *on-premise* vía `MAMMOTH_BASE_URL`).

### Análisis de errores por criterio (`full30`, 30 notas × 7 criterios)

| Criterio | Baseline (palabras clave) | Qwen 3.7 Flash | GPT-6 Luna | **Cristi (Mammoth-1)** |
| :--- | :---: | :---: | :---: | :---: |
| `edad` | `100,0 %` | `100,0 %` | `100,0 %` | **`100,0 %`** |
| `diagnostico` | `90,0 %` | `93,3 %` | `100,0 %` | **`100,0 %`** |
| `hba1c` | `100,0 %` | `100,0 %` | `100,0 %` | **`100,0 %`** |
| `embarazo` | `80,0 %` | `86,7 %` | `100,0 %` | **`100,0 %`** |
| `renal` | `100,0 %` | `100,0 %` | `100,0 %` | **`100,0 %`** |
| `insulina` | `10,0 %` | `100,0 %` | `100,0 %` | **`100,0 %`** |
| `otro_estudio` | `10,0 %` | `100,0 %` | `100,0 %` | **`100,0 %`** |

### 3 errores explicados (requerido por CA7)
Aunque la versión final con **Mammoth-1** obtuvo `30/30` en las notas etiquetadas, durante la evaluación comparativa de nuestros modelos detectamos 3 errores reales muy instructivos:

1. **Error 1 — `NOTA-006` (Error crítico `CA1` en `qwen/qwen3.7-flash` y `NOTA-010`/`NOTA-022` en `gpt-4o-mini`):**
   - *Criterio:* `diagnostico` (esperado `cumple` → predicho `no_cumple`, descartando erróneamente a un `candidato`).
   - *Evidencia:* `"Antecedentes: Diabetes mellitus tipo 2 diagnosticada en noviembre de 2024, hipertensión arterial."`
   - *Causa raíz:* Sesgo temporal del LLM (asumió mentalmente que el año actual era 2024/2025 pese a indicar `fecha_referencia = 2026-12-16` en el prompt).
   - *Mitigación:* Formular criterios explícitos con fecha de corte (`"en diciembre de 2025 o antes"`) y reforzar verificación determinista de fechas en `src/extractors/common.py`.
2. **Error 2 — `NOTA-019` (Error de sobre-inferencia en `gpt-4o-mini` en `dev`):**
   - *Criterio:* `insulina` (esperado `sin_info` → predicho `no_cumple`, clasificando como `candidato` un paciente que debía ir a `revisar`).
   - *Causa raíz:* La nota no mencionaba insulina; el LLM asumió ausencia de uso y apuntó a una oración no relacionada (`"No participa en otros estudios clínicos."`).
   - *Mitigación:* El enfoque probabilístico de **Mammoth-1** con umbral de confianza (`0,65`) + opción explícita `"Ninguna oración menciona..."` elimina esta sobre-inferencia y deriva a `sin_info` → `revisar`.
3. **Error 3 — `NOTA-003` / `NOTA-032` (Fallo de negaciones en el `baseline` de palabras clave y confusión `no_aplica` vs `no_cumple` en `qwen`):**
   - *Criterio:* `insulina` y `otro_estudio` en el baseline (`10 %` exactitud) y `embarazo` en `qwen` (`86,7 %`, marcando `no_aplica` en mujeres de 31–44 años con `"Test de embarazo negativo"`).
   - *Causa raíz:* Las reglas simples de palabras clave disparan falsos positivos al ver `"Sin insulina"` o `"No participa en otros estudios clínicos"`, y un LLM liviano confunde `no_aplica` (regla demográfica) con `no_cumple` (test negativo).
   - *Mitigación:* Separar la regla demográfica determinista N°231 (`sexo_biologico_codigo == 1` o `edad > 50`) de la inferencia semántica del modelo.

---

## 6. Costo por Nota y Límites

### Costo por nota (medido sobre `full30`)
- **Modelo ganador (Cristi):** `baseten/mammoth-1` (open-weight basado en `Qwen3.5-27B`) vía OpenRouter `/api/v1/decisions`.
- **Costo real por nota:** **`USD $0,000456`** (~`USD $0,014` por las 30 notas; `~$0,46` por 1.000 notas). En producción desplegado *on-premise* en UC CHRISTUS, el costo marginal de API externa pasa a **`USD $0,00`**.
- **Comparativa de costos:** `qwen/qwen3.7-flash` = `USD $0,000046/nota` | `openai/gpt-6-luna` = `USD $0,000136/nota` | `baseline` = `USD $0,000000/nota`.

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
```bash
# 1. Crear entorno Python 3.11 e instalar dependencias
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r requirements.txt
uv pip install --python .venv/bin/python https://github.com/explosion/spacy-models/releases/download/es_core_news_lg-3.8.0/es_core_news_lg-3.8.0-py3-none-any.whl

# 2. Copiar .env.example a .env y configurar OPENROUTER_API_KEY
#    (o MAMMOTH_BASE_URL para despliegue local/on-premise a $0 sin API key)
cp .env.example .env

# 3. Anonimizar notas (2 capas) y generar splits estratificados
.venv/bin/python -m src.anonymizer
.venv/bin/python -m src.split_data

# 4. Flujo principal de Cristi (baseline + Mammoth-1 + 60 notas + tests CA1–CA6)
.venv/bin/python -m src.evaluate --model baseline --split full30
.venv/bin/python -m src.evaluate --model mammoth --split full30
.venv/bin/python -m src.run_all
.venv/bin/python -m unittest discover -s tests -v

# 5. Bandeja CLI del médico tratante y registro de decisión (R7)
.venv/bin/python -m src.avisos --medico MED-06
.venv/bin/python -m src.avisos --nota NOTA-025 --estado acepto_evaluar --comentario "Solicitar HbA1c"

# (Opcional) Benchmarks comparativos con otros LLMs:
# .venv/bin/python -m src.evaluate --model qwen --split full30
# .venv/bin/python -m src.evaluate --model chatgpt_6_luna --split full30
```

### Despliegue local / *on-premise* (`USD $0,00/nota`)
- **En cualquier PC/notebook (100 % local y reproducible hoy con Ollama a `$0`):** [src/extractors/llm_extractor.py](src/extractors/llm_extractor.py) detecta `localhost`, omite la API key y corre directo contra el endpoint `/v1/chat/completions` de Ollama:
  ```bash
  ollama pull qwen2.5:7b
  QWEN_BASE_URL=http://localhost:11434/v1 .venv/bin/python -m src.evaluate --model qwen --model-id qwen2.5:7b --split full30
  ```
- **En servidor GPU de UC CHRISTUS (`baselabs/mammoth-1`, Apache 2.0 + MIT):** al ser un modelo de decisión de 27B parámetros, requiere GPU CUDA con ~68–80 GB VRAM (ej. A100/H100 80 GB, imagen `pytorch/pytorch:2.8.0-cuda12.8-cudnn9-devel`) y su runtime nativo `OneJev`/`qev`:
  ```bash
  hf download baselabs/mammoth-1 --local-dir mammoth-1
  cd mammoth-1 && bash setup.sh
  # Exponer un wrapper HTTP compatible con POST /v1/decisions sobre qev.engine.DecisionEngine y apuntar Cristi sin API key:
  MAMMOTH_BASE_URL=http://localhost:8000/v1 .venv/bin/python -m src.evaluate --model mammoth --split full30
  ```

---

## 8. Preparación para la Defensa (Build Day)

> **Pregunta clave:** *Muestra una nota donde tu asistente se equivoca y explica por qué la decisión final no debe ser suya.*

- **Nota elegida:** **`NOTA-006`** (`PAC-306`, mujer de 70 años con DM2 diagnosticada en *noviembre de 2024*, HbA1c `7,8 %`, VFG `75 mL/min`, no usa insulina) junto al caso de estrés ambiguo **`STRESS-AMBIGUA-INS`** (*"Se evalúa iniciar insulina en próximo control si persiste descompensado"*). En nuestra evaluación comparativa, `qwen/qwen3.7-flash` descartó erróneamente a `PAC-306` como `no_candidato` (error crítico `CA1`) por un sesgo temporal al interpretar *"noviembre de 2024"* frente a `2026-12-16`; y en notas reales con lenguaje ambiguo o planes terapéuticos en evaluación (`STRESS-AMBIGUA-INS`), incluso el modelo ganador requiere derivar a `revisar` cuando la evidencia no es categórica.
- **Por qué la decisión siempre debe ser humana:** Incluso cuando un modelo alcanza `30/30` en notas sintéticas y `10/10` en pruebas de estrés, la práctica clínica real contiene omisiones, planes terapéuticos condicionales, diagnósticos en evolución y factores humanos (consentimiento informado, adherencia, preferencias del paciente y comorbilidades no escritas en la nota) que ningún sistema automático puede ni debe juzgar. El rol de **Cristi** es **ahorrar tiempo de búsqueda, transparentar la evidencia literal exacta y registrar la decisión del médico (`visto`, `acepto_evaluar`, `descarto`)**, nunca reemplazar el criterio clínico ni la conversación con el paciente.
