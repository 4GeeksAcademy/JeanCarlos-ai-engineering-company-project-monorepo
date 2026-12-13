# Analizador de incidencias (script + API + backoffice)

Resumen fiable del fichero CSV de incidencias de pacientes que exporta Patient Experience, según `incidents-analysis/healthcore-BRIEFING.md`. Los datos **no se envían a ninguna IA**: el análisis ocurre en el script o en la API de HealthCore.

## Una sola lógica

[`packages/shared/incidents/analysis.py`](../../../packages/shared/incidents/analysis.py) valida y cuenta. Las reglas son `csv_row_errors`, las mismas que usa el seed del gestor de incidencias. La usan tal cual:

| Dónde | Qué hace |
| --- | --- |
| [`scripts/analyze.py`](../../../scripts/analyze.py) | Informe en consola y pregunta si exportar a `results.csv` |
| `POST /api/incidents/analyze` ([router](../../../services/api/routers/incident_analysis.py)) | CSV en `multipart/form-data` (campo `file`) → resumen JSON |
| `GET /api/incidents/results/export` | Último análisis como CSV descargable |
| Backoffice `/incidents/analysis` | Carga (arrastrar o seleccionar), resumen y descarga |

## Fase 1: script

```bash
cd scripts
python analyze.py incidents-healthcore.csv            # pregunta: ¿Deseas exportar los resultados a CSV? [s / n]
python analyze.py incidents-healthcore.csv --export s # sin preguntar (automatización)
```

Solo necesita la biblioteca estándar. Lee el fichero fila a fila, así que el histórico completo (hasta un millón de líneas) solo ocupa memoria para los contadores.

![Salida de consola](01-script-console.png)

### Valores esperados del BRIEFING

Todos coinciden y lo comprueba `services/api/tests/test_incident_analysis.py`:

| Métrica | Valor |
| --- | --- |
| Registros | 100 · 94 válidos · 6 inválidos |
| Inválidos | 1 por regla: `clinic_id`, país/clínica, categoría, descripción, `patient_id`, `CLOSED` sin puntuación |
| Categoría | APPOINTMENT 30 · BILLING 20 · CLINICAL_CARE 14 · ACCESSIBILITY 17 · ADMINISTRATIVE 13 |
| Estado | OPEN 28 · CLOSED 52 · DISCARDED 14 |
| País (recomendado) | US 61 · UK 33 |
| Satisfacción | 52 de 52 con puntuación · media **3.58** · 3/5/12/23/9 |

### Registros inválidos

Se detectan, se cuentan **por regla** y se excluyen de los desgloses; nunca se ignoran en silencio. Las 7 reglas del BRIEFING aparecen siempre, aunque estén a 0. Los otros campos obligatorios (`incident_id` con formato `HC-XXXXXX`, `date`, `status`) y las filas con un número de columnas distinto de la cabecera se informan solo cuando aparecen. Un registro que rompe varias reglas cuenta una vez en cada una.

## Fase 2: API y backoffice

![Análisis en el backoffice](02-web-analysis.png)

**Errores de entrada:**

| Caso | Respuesta |
| --- | --- |
| Fichero vacío, solo cabecera, faltan columnas, no es UTF-8 o falta el campo `file` | `400` con un mensaje descriptivo |
| El fichero no es `.csv` | `415` |
| Supera `INCIDENT_ANALYSIS_MAX_MB` (200 MB por defecto) | `413` |
| Sin sesión | `401` |
| Export antes de ningún análisis | `404` |

**El «último análisis»** es del departamento: se guarda solo con los contadores, quién lo ejecutó (su id) y cuándo, y sobrevive a un reinicio de la API. La página lo vuelve a mostrar al recargar.

## Datos de pacientes (HIPAA / UK GDPR)

`patient_id` solo se comprueba (que exista y tenga el formato `PAT-XXXXXX`). Ningún valor de una fila llega a la consola, al JSON, al CSV exportado, a los logs ni al almacenamiento, porque el resultado solo contiene contadores. Las pruebas lo verifican buscando `PAT-` en todas las salidas. El fichero subido se lee en streaming y no se guarda.
