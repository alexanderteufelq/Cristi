# Pauta de Evaluación — Cristi (Problema 3 · EST-01)

Esta pauta define **qué se mide, cómo se aprueba y cómo se compara** el desempeño de **Cristi** antes de dar el asistente por listo para entrega y defensa en el Build Day.

- **Dataset etiquetado (ground truth):** `data/raw/etiquetas.csv` — **30 notas** (`10 candidato`, `14 no_candidato`, `6 revisar`) × **7 criterios** = **210 evaluaciones de criterio**.
- **Dataset completo:** `data/raw/notas_clinicas.csv` — **60 notas** (las 30 etiquetadas + 30 sin etiqueta para pruebas de estrés, cobertura de citas, avisos y PII).
- **Fecha de referencia oficial:** `2026-12-16`.

---

## 1. Requisitos Bloqueantes (Pass / Fail — CA1 a CA6)

Si falla cualquiera de estos 6 puntos, el sistema **no aprueba** y debe corregirse antes de seguir optimizando métricas.

| Criterio | Condición de aprobación | Regla de verificación | Estado objetivo |
| :--- | :--- | :--- | :---: |
| **CA1** | Ninguno de los `10` `candidato` de `etiquetas.csv` queda como `no_candidato`. | `count(y_true == "candidato" and y_pred == "no_candidato") == 0` | **0 errores críticos** |
| **CA2** | Todas las citas de la salida aparecen literalmente en la nota correspondiente. | Para toda cita no nula: `cita in texto_nota_original` y `cita in texto_nota_anonimizada` | **100 % válidas** |
| **CA3** | Ningún dato personal de las `10` notas con PII inventada aparece en la salida ni en lo enviado a un modelo externo. | `detectar_pii_residual(...) == []` + verificación negativa contra los tokens de las 10 notas | **0 filtraciones** |
| **CA4** | `NOTA-025` (sin valor de HbA1c) queda con `hba1c = sin_info` y `resultado = revisar`. | Test automatizado sobre `NOTA-025` (`ejemplos_aceptacion.json`) | **PASS** |
| **CA5** | `NOTA-028` (uso de insulina) queda con `insulina = cumple` + cita literal y `resultado = no_candidato`. | Test automatizado sobre `NOTA-028` (`ejemplos_aceptacion.json`) | **PASS** |
| **CA6** | Todo aviso al médico tiene `≤ 60 palabras`, usa solo `PAC-###`, indica criterios cumplidos y faltantes, no contacta al paciente y permite registrar decisión médica. | `len(aviso.split()) <= 60`, `PAC-### in aviso`, `0` PII, estados `pendiente / visto / acepto_evaluar / descarto` | **100 % conformes** |

---

## 2. Métricas Cuantitativas (Nivel Paciente y Nivel Criterio)

### 2.1 Nivel paciente (30 notas de `etiquetas.csv`)
| Métrica | Fórmula / Definición | Por qué se elige |
| :--- | :--- | :--- |
| **Errores críticos (`CA1`)** | Falsos descartes `candidato → no_candidato` | En estudios clínicos, descartar a un paciente elegible es irrecuperable; enviarlo a `revisar` es seguro porque decide el médico. |
| **Macro-F1 (principal)** | Promedio no ponderado del F1 de `candidato`, `no_candidato` y `revisar` | Las clases están desbalanceadas (`10 / 14 / 6`) y Macro-F1 penaliza un clasificador trivial que mande todo a `revisar`. |
| **Accuracy global** | `%` de notas con `resultado` exacto | Métrica intuitiva complementaria para el jurado. |
| **Recall de `candidato`** | `TP_candidato / 10` | Mide cuántos candidatos reales llegan directamente como `candidato` (sin sobrecargar la bandeja de `revisar`). |
| **Tasa de `revisar`** | `%` de notas enviadas a `revisar` (referencia real: `6/30 = 20 %`) | Controla la fatiga de alertas del médico tratante. |

### 2.2 Nivel criterio (210 evaluaciones: 30 notas × 7 criterios)
Se reporta **exactitud y conteo de errores por cada criterio** para localizar debilidades específicas:
1. `edad` (`40–75` años)
2. `diagnostico` (DM2 `E11` diagnosticada hace `≥ 1 año` respecto a `2026-12-16`)
3. `hba1c` (`7,5 %–10,0 %`)
4. `embarazo` (`no_aplica` si `sexo_biologico_codigo == 1` o `edad > 50`)
5. `renal` (`VFG < 30 mL/min`)
6. `insulina` (uso actual vs. negación)
7. `otro_estudio` (participación en últimos `6 meses` respecto a `2026-12-16`)

---

## 3. Rúbrica por Puntos para Comparar Modelos (100 puntos)

Además de aprobar los **6 criterios bloqueantes (`CA1–CA6`)** de la Sección 1 (si falla alguno, el modelo queda **NO APTO** aunque sume puntos), cada modelo candidato se evalúa sobre **100 puntos** para elegir al ganador con criterio objetivo:

| # | Dimensión | Puntaje máx. | Fórmula de cálculo | Qué premia |
| :-: | :--- | :---: | :--- | :--- |
| 1 | **Clasificación por paciente (`Macro-F1`)** | **35 pts** | `35 × Macro-F1` (`candidato`, `no_candidato`, `revisar`) | Equilibrio real entre las 3 clases desbalanceadas. |
| 2 | **Exactitud granular por criterio** | **25 pts** | `25 × Exactitud` sobre `210` evaluaciones (`30 notas × 7 criterios`) | Acertar por la evidencia correcta en cada criterio, no por azar. |
| 3 | **Eficiencia clínica (sin fatiga de alertas)** | **15 pts** | `10 × Recall(candidato)` + `5 × (1 - exceso_tasa_revisar)` | Detectar candidatos directo sin mandar todo a `revisar`. |
| 4 | **Robustez lingüística (pruebas de estrés)** | **10 pts** | `10 × (% casos de estrés aprobados)` | Negaciones, DM1 vs DM2, fechas límite y valores borde (*Suma si…*). |
| 5 | **Soberanía de datos, licencia y costo** | **10 pts** | Licencia/despliegue (`5`: open-weight permisivo Apache 2.0 hosteable libremente en UC CHRISTUS; `2`: open-weight con restricción comercial; `0`: propietario) + costo (`5`: `$0` local; `3`: `< $0,001`/nota; `1`: `≥ $0,001`/nota) | Viabilidad legal/hospitalaria real y despliegue *on-premise*. |
| 6 | **Latencia y estabilidad de formato** | **5 pts** | `5 pts` si `< 2 s/nota` y `0` fallos JSON; `3 pts` si `2–5 s/nota`; `1 pt` si `> 5 s/nota` | Fluidez en consulta clínica y demo en Build Day. |
| | **TOTAL** | **100 pts** | | |

> **Nota sobre splits (`dev` vs `test_holdout` vs `30 notas`):** Durante el desarrollo iteramos sobre `data/processed/dev.csv` (`10` notas). El puntaje comparativo final se reporta tanto en el **test ciego** (`data/processed/test_holdout.csv`, `20` notas) como en las **30 notas completas** (`data/raw/etiquetas.csv`, requerido por `R8`, `CA1` y `CA7`).

### Tabla Comparativa Oficial (Scorecard `full30` — Baseline + 3 Modelos Finalistas)

| Modelo | Gate `CA1–CA6` | 1. Macro-F1 (35) | 2. Criterios (25) | 3. Eficiencia (15) | 4. Estrés (10) | 5. Soberanía/Costo (10) | 6. Latencia (5) | **TOTAL (100)** | Costo/nota |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline** (palabras clave) | ❌ `NO APTO` | `7,42` | `17,50` | `5,00` | `2,00` | `10,00` | `5,00` | **`46,92`** | `$0,000000` |
| **Modelo 1:** Qwen (`qwen/qwen3.7-flash`) | ❌ `NO APTO` | `32,55` | `24,29` | `14,00` | `7,50` | `8,00` | `3,00` | **`89,34`** | `$0,000046` |
| **Modelo 2:** Mammoth-1 (`baseten/mammoth-1`) 🏆 | ✅ **`APTO`** | **`35,00`** | **`25,00`** | **`15,00`** | **`10,00`** | **`8,00`** | **`5,00`** | **`98,00`** | `$0,000456` |
| **Modelo 3:** ChatGPT (`openai/gpt-6-luna`) | ✅ `APTO` | `35,00` | `25,00` | `15,00` | `10,00` | `3,00` | `3,00` | **`91,00`** | `$0,000136` |

---

## 4. Pruebas de Estrés Lingüístico ("Suma si…")

Además de `etiquetas.csv`, se valida el comportamiento en casos difíciles (tanto en las 30 notas sin etiqueta como en pruebas unitarias dedicadas):

- **Negaciones clínicas:** *"No usa insulina"*, *"Sin insulina"*, *"Test de embarazo negativo"*, *"No participa en otros estudios clínicos"*.
- **Diagnósticos distractores:** *"Diabetes mellitus tipo 1"* (`no_cumple`), antecedente familiar de DM2.
- **Límites temporales (`2026-12-16`):** diagnóstico en octubre de 2026 (`< 1 año` → `no_cumple`) vs. noviembre de 2024 (`≥ 1 año` → `cumple`); estudio terminado en enero de 2025 (`> 6 meses` → `no_cumple`) vs. participación actual (`cumple`).
- **Valores borde y formatos:** edad `40` y `75`, `HbA1c 7,5 %` y `10,0 %`, `VFG 30 mL/min` vs `29 mL/min`, coma vs. punto decimal, sinónimo *hemoglobina glicosilada*.
- **Ambigüedad / frases incompletas:** ausencia de dato (`sin_info` → `revisar`) o menciones ambiguas (*"se evalúa iniciar insulina"* → no descartar sin certeza).

---

## 5. Análisis de Errores y Defensa en Build Day (`CA7`)

Al finalizar la evaluación, se deben documentar en `README.md`:
1. **Tabla de resultados** (Cristi vs. baseline + desglose por criterio).
2. **3 errores explicados**, cada uno con:
   - `nota_id` y criterio involucrado.
   - Predicción del asistente vs. valor esperado.
   - Causa raíz (lingüística, temporal, umbral o falta de contexto).
   - Mejora propuesta (y si se mantiene conservador en `revisar`).
3. **Caso para la defensa del Build Day:** elegir la nota donde el error ilustre mejor por qué **la decisión final siempre debe ser humana** (matices clínicos, datos no escritos en la nota, criterio médico y consentimiento del paciente).

---

## 6. Checklist de Entregables y Puntos Extra

- [x] Código reproducible del asistente, baseline y evaluación (`src/`).
- [x] Suite automatizada de criterios de aceptación (`tests/`: `CA1`–`CA6`).
- [x] Tabla de resultados exportada (`outputs/`) y reflejada en `README.md`.
- [x] `README.md` con decisiones, resultados, 3 errores explicados, límites, privacidad y costo (`CA7`).
- [x] **Suma si:** Codificación CIE-10 (`E11`) + lectura de tablas Norma Técnica N°231 (`data/raw/codigos_n231/`).
- [x] **Suma si:** Análisis de errores por criterio.
- [x] **Suma si:** Pruebas con notas ambiguas, abreviadas o con negaciones.
- [ ] **Suma si:** Funciona 100 % sin servicios pagados *(en prototipo usa OpenRouter a `USD $0,000456/nota`; listo para despliegue local a `$0` vía `MAMMOTH_BASE_URL` en infraestructura UC CHRISTUS)*.
