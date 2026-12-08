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
