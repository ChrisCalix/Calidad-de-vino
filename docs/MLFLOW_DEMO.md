# Guion de demo: UI de MLflow

Recorrido en vivo de unos 5 minutos. Las capturas se completan en la etapa 2, cuando ya
existan runs de entrenamiento reales y versiones en el Registry; hasta entonces cada
`[CAPTURA]` es un marcador.

## Antes de empezar

```bash
docker compose up -d --wait mlflow
curl -f http://localhost:5678/health
```

Abrir <http://localhost:5678>. Tener a mano el nombre del experimento (`wine-premium`),
el del modelo (`wine-premium-classifier`) y la métrica principal (`test_f1_premium`); los
tres salen de `src/wine/config.py`.

## 1. Abrir el experimento

1. En la barra lateral, **Experiments** → `wine-premium`.
2. Señalar que cada fila es un run: una ejecución de entrenamiento con sus parámetros,
   métricas y artefactos.

Qué decir: "todo lo que entrenamos queda aquí; nadie anota resultados a mano".

`[CAPTURA 01: docs/evidence/02_mlflow_01_experimento.png — lista de runs del experimento]`

## 2. Elegir columnas

1. Botón **Columns**.
2. Activar la métrica `test_f1_premium` y los parámetros que diferencian a los runs
   (tipo de modelo e hiperparámetros principales).
3. Quitar las columnas que no aportan (usuario, fuente) para que la tabla quepa en pantalla.

Qué decir: "la tabla se arma con lo que nos importa comparar".

`[CAPTURA 02: docs/evidence/02_mlflow_02_columnas.png — tabla con columnas elegidas]`

## 3. Ordenar y filtrar por test_f1_premium

1. Clic en la cabecera `test_f1_premium` para ordenar de mayor a menor.
2. En la caja de búsqueda, filtrar:

   ```
   metrics.test_f1_premium > 0.5
   ```

3. Combinar con un parámetro, por ejemplo:

   ```
   metrics.test_f1_premium > 0.5 and params.model_type = "random_forest"
   ```

Qué decir: "medimos F1 de la clase premium porque es la minoritaria; la exactitud sola
premiaría a un modelo que nunca dice premium".

`[CAPTURA 03: docs/evidence/02_mlflow_03_orden_filtro.png — runs ordenados y filtrados]`

## 4. Comparar runs

1. Marcar las casillas de dos o tres runs (el mejor y un par de alternativas).
2. Botón **Compare**.
3. Mostrar el gráfico de coordenadas paralelas y la tabla de diferencias de parámetros y
   métricas.

Qué decir: "aquí se ve qué hiperparámetro movió la métrica y cuánto".

`[CAPTURA 04: docs/evidence/02_mlflow_04_comparar.png — comparación de runs]`

## 5. Abrir artefactos

1. Volver a la lista y entrar al mejor run.
2. Pestaña **Artifacts**.
3. Abrir `figures/` (matriz de confusión, curva ROC y curva precisión-recall) y
   `baseline_stats.json` (estadísticas del train que usará el detector de drift).
4. Desde el mismo run, abrir el modelo registrado por el run para ver `MLmodel`, la firma
   de entrada y las dependencias.

Qué decir: "el run guarda el modelo y la evidencia de cómo se evaluó; los sirve el propio
servidor, el cliente no toca el disco".

`[CAPTURA 05: docs/evidence/02_mlflow_05_artefactos.png — artefactos del mejor run]`

## 6. Abrir el Registry

1. En la barra lateral, **Models** → `wine-premium-classifier`.
2. Mostrar la lista de versiones y los aliases (`champion`, `challenger`).

Qué decir: "la API no carga un archivo ni un número de versión: carga
`models:/wine-premium-classifier@champion`. Promover un modelo es mover el alias".

`[CAPTURA 06: docs/evidence/02_mlflow_06_registry.png — versiones y aliases del modelo]`

## 7. Seguir la traza versión → run

1. Entrar a la versión que tiene el alias `champion`.
2. Clic en el enlace **Source Run**.
3. Se abre el run exacto que produjo esa versión: mismos parámetros, métricas y artefactos
   vistos en el paso 5.

Qué decir: "de lo que está en producción podemos llegar, con un clic, a cómo se entrenó".

`[CAPTURA 07: docs/evidence/02_mlflow_07_traza.png — versión champion y su run de origen]`

## Cierre

Resumen en una frase: experimento → runs comparables → mejor run → versión registrada →
alias que consume la API, con trazabilidad en ambos sentidos.

## Si algo falla en vivo

- La UI no carga: `docker compose ps` y `docker compose logs --tail 50 mlflow`.
- El experimento está vacío: ejecutar
  `MLFLOW_TRACKING_URI=http://localhost:5678 python scripts/mlflow_smoke.py` para tener al
  menos un run que mostrar.
- Error "Invalid Host header": se está entrando por una dirección que no está en
  `--allowed-hosts`; usar `localhost:5678`.
