# Estudio ficticio EST-01 (no es un protocolo real)

Busca personas con diabetes tipo 2 para evaluar un tratamiento de ejemplo.

## Criterios de inclusión (deben cumplirse los tres)
1. Edad de 40 a 75 años.
2. Diabetes tipo 2 diagnosticada hace 1 año o más.
3. HbA1c entre 7,5 % y 10,0 %.

## Criterios de exclusión (no debe cumplirse ninguno)
1. Embarazo. Si la persona es hombre o tiene más de 50 años, este criterio no aplica.
2. Insuficiencia renal grave (velocidad de filtración glomerular, VFG, menor de 30 mL/min).
3. Uso de insulina.
4. Participación en otro estudio clínico en los últimos 6 meses.

## Cómo se decide
- posible candidato: cumple las tres inclusiones y ninguna exclusión.
- no candidato: incumple alguna inclusión o cumple alguna exclusión.
- revisar: falta información para decidir alguno de los criterios (y no hay otro motivo para descartar).
- Sin información no es lo mismo que no cumple: si el dato no está en la nota, el criterio queda «sin información».
- Para quien quiera codificar: diabetes mellitus tipo 2 es E11 en la CIE-10 (ver CODIGOS_N231.md).

## Cómo suelen aparecer en una nota (ejemplos)
- Edad: «paciente de 58 años».
- Diagnóstico: «diabetes mellitus tipo 2 diagnosticada en marzo de 2020».
- HbA1c: «HbA1c 8,4 %», también «hemoglobina glicosilada 8,4».
- Función renal: «VFG estimada 72 mL/min».
- Insulina: «No usa insulina», «sin insulina» o una lista de medicamentos con o sin insulina.
- Otro estudio: «No participa en otros estudios clínicos».

## Etiquetas (etiquetas.csv)
Para cada criterio: cumple, no_cumple, sin_info o no_aplica. En las exclusiones, «cumple» significa que la exclusión se da (por ejemplo, insulina = cumple quiere decir que usa insulina).
Fecha de referencia: 16-12-2026.
