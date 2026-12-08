# Preguntas de defensa — Etapa 1

Respuestas cortas, pensadas para decirse en voz alta.

## Esqueleto y contratos

**¿Por qué existe `src/wine/config.py`?**
Es la única fuente de verdad para la semilla, las features, los nombres de experimento y
modelo, los aliases y `MODEL_URI`. Entrenamiento, API y despliegue importan de ahí; si un
nombre cambia, cambia en un solo sitio y no hay piezas desalineadas.

**¿Por qué la API carga `models:/wine-premium-classifier@champion` y no una versión fija?**
Porque así promover un modelo es mover un alias en el Registry, sin tocar ni redesplegar
código. Volver atrás es mover el alias a la versión anterior.

**¿Por qué fijar `SEED`?**
Para que la partición de datos y el entrenamiento sean reproducibles: dos ejecuciones con
el mismo código y los mismos datos dan las mismas métricas, y las diferencias entre runs
se deben a lo que cambiamos, no al azar.

**¿Por qué todas las dependencias llevan `==`?**
Para que el entorno sea el mismo en mi máquina, en el contenedor y en la de quien evalúa.
Las versiones salen de `pip freeze` sobre un entorno virtual real; ninguna está escrita de
memoria.

**¿Por qué dos archivos de requisitos?**
`requirements.txt` es lo que necesita el código para ejecutarse; `requirements-dev.txt`
añade lo que solo se usa al desarrollar (pytest, ruff, httpx). La imagen de producción no
carga herramientas de desarrollo.

**¿Por qué `data/raw/` y `mlruns/` están en `.gitignore`?**
Git versiona código, no datos ni resultados. Los datos crudos se descargan con un script y
los resultados viven en MLflow.

## Servidor MLflow

**¿Por qué un servidor y no la carpeta local `mlruns/`?**
Porque el entrenamiento, la API y los pods deben ver los mismos runs y el mismo Registry.
Una carpeta local solo la ve quien la tiene en su disco.

**¿Dónde se guardan los datos y por qué sobreviven a un reinicio?**
Los metadatos (experimentos, runs, métricas, Registry) en una base SQLite y los artefactos
en una carpeta, ambos dentro del volumen con nombre `mlflow_data`. El volumen es
independiente del contenedor: reiniciarlo o recrearlo no lo borra. Solo
`docker compose down -v` lo elimina.

**¿Qué hace `--artifacts-destination`?**
Hace que el servidor reciba y entregue los artefactos por HTTP. El cliente solo necesita
la URL de MLflow; no necesita acceso al disco ni credenciales de almacenamiento. Sin eso,
un pod intentaría escribir en una ruta que solo existe dentro del contenedor del servidor.

**¿Por qué el puerto 5678 fuera y 5000 dentro?**
5000 es el puerto por defecto de MLflow y en macOS suele estar ocupado por AirPlay. Se
publica en 5678 en el host y se deja 5000 dentro de la red de contenedores.

**¿Para qué sirve `--allowed-hosts`?**
MLflow valida la cabecera `Host` de cada petición para protegerse de ataques de DNS
rebinding y rechaza las que no están en la lista. Cada cliente llega con un nombre
distinto: `localhost:5678` y `127.0.0.1:5678` desde el host, `mlflow:5000` desde otros
contenedores de compose y `host.docker.internal:5678` desde los pods. Si falta uno, ese
cliente recibe un rechazo aunque el servidor esté sano.

**¿Qué comprueba el healthcheck y por qué tiene `start_period`?**
Pide `/health` dentro del contenedor. La primera vez el contenedor instala mlflow antes de
arrancar, y eso tarda; `start_period` evita que Docker lo marque como no sano durante esa
instalación.

**¿Cómo garantizas que el servidor y el cliente usan la misma versión de MLflow?**
El compose instala exactamente la versión que figura en `requirements.txt` y usa ese mismo
archivo como constraints, así que también coinciden las dependencias transitivas.

**¿Qué demuestra el script de humo?**
Que el ciclo completo funciona de punta a punta: crear el experimento, escribir un
parámetro, una métrica y un artefacto, y leerlos de vuelta desde el servidor. Repetir la
lectura tras `docker compose restart` demuestra la persistencia.

**¿Por qué SQLite y no PostgreSQL?**
Para un solo servidor con poca concurrencia es suficiente y no añade otro servicio que
mantener. El límite es la escritura concurrente; en un entorno con varios equipos se
cambiaría el `--backend-store-uri` por PostgreSQL sin tocar el código cliente.

## Límites conocidos

- SQLite no escala a muchos escritores simultáneos.
- El servidor no tiene autenticación: sirve para desarrollo local, no para exponerlo.
- El primer arranque depende de la red, porque instala mlflow al iniciar.

# Preguntas de defensa — Etapa 2

Cifras tomadas de `docs/evidence/02_1_etl.txt`, `02_2_sweep.txt` y `02_3_registry.txt`.

## Datos

**¿Por qué se entrena solo con tintos?**
Porque los blancos se reservan como lote de drift real: tienen otra distribución
fisicoquímica y otra tasa de premium (20,83 % frente a 13,54 % en tintos). Si se entrenara
con ambos no quedaría un lote legítimo "de otro origen" para probar el detector de la
etapa 6.

**¿Por qué deduplicar antes de dividir?**
El CSV de tintos trae 240 filas repetidas de 1.599. Si se divide primero, la misma fila
puede caer en train y en test, y el modelo se evalúa con ejemplos que ya vio: la métrica
sale inflada. Deduplicando antes, el solapamiento entre train, test y `monitor_green` es 0,
y una prueba lo verifica.

**¿Cómo sabes que los datos son los mismos en cada máquina?**
`make data` compara el SHA-256 de cada CSV descargado con `data/processed/checksums.json`,
que está versionado. Si UCI cambia un archivo, la descarga falla en vez de entrenar con
otros datos. La partición usa `SEED = 42`, así que los cuatro conjuntos salen idénticos.

**¿Qué pasa si llegan datos sucios?**
El ETL falla con un error que dice qué columna y por qué: columnas faltantes o sobrantes,
tipos no numéricos, nulos, valores fuera de rango o una nota no entera. No corrige ni
descarta en silencio.

## Entrenamiento

**¿Por qué F1 de la clase premium y no accuracy?**
Solo el 13,5 % de los tintos es premium. Un modelo que siempre responda "no premium"
tendría cerca de 86,5 % de accuracy y no serviría para nada. F1 de la clase premium combina
precisión y recall de la clase que interesa y castiga ese atajo.

**¿Por qué los 9 runs son comparables?**
Todos usan los mismos `train.csv` y `test.csv`, la misma semilla, los mismos 5 folds
estratificados y el mismo umbral 0,5. Lo único que cambia es la familia y sus
hiperparámetros, que quedan registrados como parámetros del run.

**¿Cómo demuestras que el entrenamiento es reproducible?**
Ejecutando dos veces la misma configuración y comparando las 18 métricas con `diff`: salen
idénticas. Además hay una prueba que lo comprueba para las tres familias.

**¿Qué guarda cada run además de las métricas?**
Los parámetros, el commit de git y el responsable como tags, los datasets de train y test
con su huella (`log_input`), la matriz de confusión y las curvas ROC y PR,
`baseline_stats.json` con las estadísticas del train, y el modelo con su firma y un ejemplo
de entrada.

**¿Por qué el modelo no se guarda con pickle?**
Un archivo pickle puede ejecutar código al cargarse. El modelo se guarda con
`mlflow.sklearn.log_model` en formato skops, que solo reconstruye tipos declarados como
confiables. La lista de tipos queda escrita en los metadatos del modelo, así que quien lo
carga no tiene que configurar nada.

## Registry

**¿Qué diferencia hay entre run, versión y alias?**
Un run es una ejecución de entrenamiento con sus parámetros, métricas y artefactos. Una
versión es un modelo de un run concreto inscrito en el Registry con un número que no
cambia. Un alias (`champion`, `challenger`) es una etiqueta movible que apunta a una
versión. La API pide el alias, no el número.

**¿Cómo se eligió el champion?**
Se registró el mejor run de cada variante según `test_f1_premium`: versión 1 regresión
logística (0,4948), versión 2 Random Forest (0,5238) y versión 3 HistGradientBoosting
(0,5195). El alias `champion` apunta a la mayor, la versión 2, y `challenger` a la segunda,
la versión 3.

**¿Cómo se promueve un modelo y cómo se vuelve atrás?**
Con `make promote`: el alias `champion` pasa a la versión challenger y el champion anterior
queda como challenger. No se toca código ni se reconstruye nada. Volver atrás es ejecutar
el mismo comando otra vez.

## Límites conocidos de la etapa 2

- Test tiene 31 vinos premium: la diferencia entre el champion (0,5238) y el challenger
  (0,5195) es menor que el ruido esperable con tan pocos casos.
- El umbral de decisión es 0,5 fijo; no se ajustó.
- Los runs se entrenaron con cambios sin commitear: el tag `git_dirty` vale `true` y
  `git_commit` apunta al último commit de `main`, no al código exacto que entrenó.
