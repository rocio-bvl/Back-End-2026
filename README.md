# SGR: Sistema de Gestión de Resultados, Municipalidad de La Serena

Aplicación web en Django para registrar y medir la gestión territorial de los funcionarios municipales: actividades con evidencia, compromisos con fecha, Tubo de Trabajo para lo que depende de terceros, atenciones sociales, verificación, metas trimestrales con semáforo y auditoría de cambios.

Todas las operaciones se hacen desde pantallas propias del sistema (Django Templates). Django Admin queda solo como herramienta técnica del superusuario.

Asignatura: Programación Back End (TI3041), INACAP La Serena.
Integrantes: Juliet Araya y Rocío Vásquez.

## Tecnologías

- Python 3.11 y Django 5.2.20
- MariaDB 10.11 en contenedor y `mysqlclient`
- Docker y Docker Compose: Gunicorn como servidor de aplicación y Nginx como proxy inverso con HTTPS
- Bootstrap 5.3, Bootstrap Icons, SweetAlert2 y framework visual de la Municipalidad de La Serena
- `python-dotenv` para las variables de entorno
- `openpyxl` para la carga de datos desde planillas

## Despliegue con Docker Compose

El proyecto se levanta con tres servicios definidos en `docker-compose.yml`:

| Servicio | Imagen / construcción | Función |
|---|---|---|
| `db` | `mariadb:10.11` | Base de datos; persiste en el volumen `mariadb_data` |
| `web` | `Dockerfile` (Python 3.11) | Django con Gunicorn en el puerto interno `8000` |
| `nginx` | `nginx:alpine` | Publica los puertos `80` y `443` y sirve los estáticos; la multimedia pasa por la vista protegida de Django |

### Despliegue automatizado (recomendado)

El script `scripts/desplegar.sh` automatiza la configuración y el despliegue. **No crea ni modifica `.env`**: si el archivo no existe, se detiene y muestra las instrucciones para crearlo.

```
cp .env.example .env
# Edite .env (SECRET_KEY, DB_HOST=db, MYSQL_ROOT_PASSWORD, ALLOWED_HOSTS, etc.)
bash scripts/desplegar.sh
```

El script pregunta el modo de HTTPS (Let's Encrypt, autofirmado o sin HTTPS), el dominio o IP y los puertos públicos. Con esas respuestas genera `docker-compose.deploy.yml` y `deploy/` (Nginx y override de Compose), levanta los servicios, espera a MariaDB, aplica migraciones, ofrece importar `datos_iniciales.sql` solo si la base está vacía, crea grupos y permisos, carga el conocimiento del chatbot, prepara los estáticos y verifica el sitio. También corrige el healthcheck para que funcione con HTTPS y permite puertos distintos de 80/443 (Let's Encrypt exige el puerto 80).

### Requisitos

- Docker Engine y Docker Compose v2 (`docker compose`)
- Git y OpenSSL
- Puertos `80` y `443` libres en el servidor

### 1. Clonar la rama de despliegue

Los archivos de Docker están versionados en la rama `produccion`:

```
git clone -b produccion https://github.com/rocio-bvl/Back-End-2026.git
cd Back-End-2026
```

> `main` no incluye `Dockerfile`, `docker-compose.yml` ni `nginx/`. Para desplegar con Docker se debe usar la rama `produccion`.

### 2. Certificado SSL

Hay dos alternativas. La recomendada es **Let's Encrypt** (paso 2b): `nginx/default.conf` ya viene preparado para el dominio `srg-laserena.ddns.net`. Si va a usar otro dominio, edite `server_name` y las rutas `ssl_certificate` y `ssl_certificate_key` de `nginx/default.conf` antes de levantar Nginx.

La alternativa es un **certificado autofirmado**. `docker-compose.yml` monta `./nginx/ssl` en `/etc/nginx/ssl`, pero `nginx/default.conf` no usa esa ruta por defecto: para usarla, cambie las rutas de los certificados a `/etc/nginx/ssl/selfsigned.crt` y `/etc/nginx/ssl/selfsigned.key`. Los certificados no se versionan porque `.gitignore` excluye `*.crt` y `*.key`:

```
mkdir -p nginx/ssl
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout nginx/ssl/selfsigned.key \
  -out nginx/ssl/selfsigned.crt \
  -subj "/CN=localhost"
```

Para un dominio o una IP pública, cambie `CN=localhost` por el nombre correspondiente. Al ser un certificado autofirmado, el navegador mostrará una advertencia que se debe aceptar. Si usa Let's Encrypt, no ejecute este paso.

### 2b. Certificado Let's Encrypt (HTTPS sin advertencias)

Para evitar la advertencia del navegador se puede usar un certificado gratuito de Let's Encrypt con el dominio del sitio. Requisitos:

- El dominio debe resolver a la IP pública del servidor (registro **A** en No-IP, por ejemplo `srg-laserena.ddns.net`).
- Los puertos **80** y **443** deben estar abiertos en el firewall/Security Group.

`docker-compose.yml` ya incluye el servicio `certbot` y los volúmenes `./certbot`. La primera vez, ejecute desde la raíz del repositorio:

```
sudo bash scripts/init-letsencrypt.sh
```

El script crea un certificado temporal para poder arrancar nginx, solicita el certificado real por el reto HTTP-01, recarga nginx y deja el contenedor `certbot` renovando automáticamente cada 12 horas. Para probar sin consumir el límite de Let's Encrypt use `sudo STAGING=1 bash scripts/init-letsencrypt.sh`.

Para otro dominio o correo:

```
sudo DOMAIN=otro.ddns.net EMAIL=correo@ejemplo.cl bash scripts/init-letsencrypt.sh
```

El script solo emite el certificado. Recuerde cambiar también `server_name` y las rutas `ssl_certificate`/`ssl_certificate_key` en `nginx/default.conf` para que Nginx use el nuevo dominio.

### 3. Configurar las variables de entorno

```
cp .env.example .env
```

Edite `.env`. Para Docker, como mínimo deben quedar así:

```
SECRET_KEY='una-clave-larga-y-aleatoria'
DEBUG=False
ALLOWED_HOSTS=localhost,127.0.0.1,IP_O_DOMINIO

DB_ENGINE=django.db.backends.mysql
DB_NAME=municipalidad
DB_USER=admin_muni
DB_PASSWORD='tu_clave'
DB_HOST=db
DB_PORT=3306

MYSQL_ROOT_PASSWORD='tu_clave_root'
```

Consideraciones importantes:

- `DB_HOST=db` es obligatorio dentro de Docker; no use `127.0.0.1`, porque dentro del contenedor `web` esa dirección apunta al propio contenedor.
- `MYSQL_ROOT_PASSWORD` lo usa el contenedor `db`. No aparece en `.env.example`, así que agréguelo al `.env`.
- `DB_PASSWORD` y `MYSQL_ROOT_PASSWORD` deben estar entre comillas si contienen caracteres especiales como `$`.
- Como Nginx redirige todo a HTTPS, conviene activar HTTPS en Django:

```
USAR_HTTPS=True
CSRF_TRUSTED_ORIGINS=https://localhost,https://IP_O_DOMINIO
AUDITORIA_CONFIAR_PROXY=True
```

- `AUDITORIA_CONFIAR_PROXY=True` permite que la auditoría registre la IP real del cliente a través de Nginx. Es obligatorio detrás de Nginx: el bloqueo de inicio de sesión de `django-axes` y la auditoría usan esa IP (`AuditoriaApp.origen.ip_de`). Sin esta opción todos parecen venir de la IP de Nginx y el bloqueo por IP afectaría a todos los usuarios por igual.
- `MFA_ACTIVO=False` mientras los correos de los usuarios sean de ejemplo. Si se activa sin correos reales, nadie podrá iniciar sesión.
- El archivo `.env` no se sube al repositorio.

### 4. Levantar los servicios

Si va a usar Let's Encrypt, ejecute primero el script del paso 2b (él arranca nginx). En caso contrario:

```
docker compose up -d --build
```

Compruebe que los contenedores estén activos:

```
docker compose ps
```

### 5. Preparar la base de datos y los estáticos

La primera vez, el contenedor `db` crea automáticamente la base de datos y el usuario a partir de `DB_NAME`, `DB_USER`, `DB_PASSWORD` y `MYSQL_ROOT_PASSWORD` del `.env`. No es necesario crearlos a mano si el volumen `mariadb_data` está vacío.

Si la base o el usuario no existen (por ejemplo, porque el volumen ya estaba creado o se cambiaron las credenciales), créelos desde el contenedor `db`:

```
docker compose exec db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD"'
```

Dentro de MySQL/MariaDB ejecute, usando los mismos valores del `.env`:

```
CREATE DATABASE IF NOT EXISTS municipalidad CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'admin_muni'@'%' IDENTIFIED BY 'tu_clave';
GRANT ALL PRIVILEGES ON municipalidad.* TO 'admin_muni'@'%';
FLUSH PRIVILEGES;
EXIT;
```

> El host `%` permite que el contenedor `web` se conecte a la base. Reemplace `municipalidad`, `admin_muni` y `tu_clave` por los valores reales de `DB_NAME`, `DB_USER` y `DB_PASSWORD`.

El `docker-compose.yml` no ejecuta migraciones, carga de datos, carga del conocimiento del chatbot ni `collectstatic` automáticamente. Ejecute estos comandos en orden, la primera vez:

```
docker compose exec web python manage.py migrate

docker compose exec -T db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' < datos_iniciales.sql

docker compose exec web python manage.py crear_grupos

docker compose exec web python manage.py cargar_conocimiento_chatbot

docker compose exec -u root web chown -R django_user:django_user /app/staticfiles /app/media

docker compose exec web python manage.py collectstatic --noinput
```

- `datos_iniciales.sql` se importa **una sola vez**, después de `migrate` y sobre una base vacía. Si se importa dos veces fallará por llaves duplicadas.
- El `chown` corrige los permisos de los volúmenes nuevos, que Docker crea como `root`; sin él, `collectstatic` falla con `PermissionError` sobre `/app/staticfiles`. Solo es necesario la primera vez o si se recrean los volúmenes.
- `collectstatic` llena el volumen `static_volume` que Nginx sirve en `/static/`.
- `crear_grupos` crea los cuatro grupos de Django, les asigna sus permisos y deja a cada usuario en el grupo de su rol. Se puede repetir después de cada `migrate` que agregue permisos.
- `cargar_conocimiento_chatbot` carga o actualiza los 12 documentos de conocimiento que alimentan el RAG del asistente. Es idempotente y requiere que las migraciones estén aplicadas.

### 6. Acceder al sistema

Abra `https://localhost` (o `https://IP_O_DOMINIO`) y acepte la advertencia del certificado autofirmado.

Usuarios de prueba, todos con la contraseña `Serena2026!`:

| RUT | Rol |
|---|---|
| 11111111-1 | Administrador |
| 22222222-2 | Coordinador (Supervisor) |
| 33333333-3 | Delegada de Las Compañías |
| 44444444-4 | Delegado de Rural |
| 14141414-3 | Delegada de La Pampa |
| 55555555-5 | Funcionaria de Las Compañías |
| 66666666-6 | Funcionario de Las Compañías |

`datos_iniciales.sql` incluye además otros funcionarios de ejemplo en Las Compañías, Rural, La Pampa, La Antena y Centro.

### Operación y actualización

```
docker compose logs -f web        # ver registros
docker compose down               # detener sin borrar datos
docker compose down -v            # detener y borrar base de datos, estáticos y multimedia
```

`down -v` elimina los volúmenes `mariadb_data`, `static_volume` y `media_volume`: se pierden la base de datos, las fotografías de evidencia y los estáticos generados.

Para actualizar un despliegue existente:

```
git pull
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py crear_grupos
docker compose exec web python manage.py cargar_conocimiento_chatbot
docker compose exec -u root web chown -R django_user:django_user /app/staticfiles /app/media
docker compose exec web python manage.py collectstatic --noinput
```

## Instalación local sin Docker (opcional)

1. Crear el entorno virtual e instalar dependencias:

   ```
   python -m venv venv
   source venv/bin/activate       (Linux o Mac)
   venv\Scripts\activate          (Windows)
   pip install -r requirements.txt
   ```

   `mysqlclient` requiere las bibliotecas de desarrollo de MySQL o MariaDB instaladas en el sistema.

2. Crear una base de datos vacía `municipalidad` (utf8mb4) en MySQL o MariaDB.

3. Copiar `.env.example` como `.env` y usar la conexión local:

   ```
   DB_HOST=127.0.0.1
   DB_PORT=3306
   DB_NAME=municipalidad
   DB_USER=admin_muni
   DB_PASSWORD='tu_clave'
   ```

4. Crear las tablas, importar los datos y crear los grupos:

   ```
   python manage.py migrate
   mysql -u root -p municipalidad < datos_iniciales.sql
   python manage.py crear_grupos
   python manage.py runserver
   ```

   También se puede importar `datos_iniciales.sql` desde phpMyAdmin. Debe ser una sola vez y en una base vacía.

5. Entrar en http://127.0.0.1:8000 con los mismos usuarios de prueba.

## Roles, grupos y permisos

Cada rol del negocio queda unido a un grupo de Django. Los permisos de cada grupo están en `PERMISOS_POR_GRUPO` (`UsuarioApp/choices.py`).

| Rol del SGR | Grupo de Django | Nivel |
|---|---|---|
| Admin | Administrador | Acceso total (superusuario) |
| Coordinador | Supervisor | Define metas y ponderaciones; supervisa todas las delegaciones |
| Delegado | Delegado | Gestiona su delegación |
| Funcionario | Administrativo | Solo lo propio |

Además de los permisos que Django crea por modelo (`add_`, `change_`, `delete_`, `view_`), hay dos permisos propios: `ActividadesApp.validar_evidencia` y `ActividadesApp.asignar_encargado`.

Las vistas se protegen con `@login_required` o con `@permiso_requerido(permiso, pantalla)` (`UsuarioApp/funciones.py`). Sin sesión, el usuario vuelve al login; sin permiso, vuelve a Mi Gestión con un mensaje y el intento queda en la auditoría como ACCESO_DENEGADO.

| Acción | Admin | Coordinador | Delegado | Funcionario |
|---|:-:|:-:|:-:|:-:|
| Ver actividades | Todas (filtra por delegación) | Todas (filtra por delegación) | Su delegación | Su delegación |
| Registrar actividades | Sí (para el Funcionario que elija; no se le asignan a él) | No | Sí (propias, sin puntaje) | Sí |
| Registrar atenciones sociales | Sí | No | No | Sí |
| Modificar y eliminar actividades | Sí | No | No | No |
| Validar o rechazar la ejecución | Sí | No | Sí (su delegación) | No |
| Elegir o cambiar el encargado de una actividad pendiente (las gestiones del Delegado no se asignan) | Sí (al registrarla, entre todos los Funcionarios; al modificarla o desde el detalle) | No | Sí (su delegación, desde el detalle) | No |
| Ver la pantalla de Administración | Sí | Sí | Sí (su delegación) | No |
| Crear, editar y desactivar usuarios | Sí (todos) | Sí (Delegados y Funcionarios) | Sí (Funcionarios de su delegación) | No |
| Eliminar usuarios (con confirmación) | Sí, si no tienen registros | No | No | No |
| Agregar, modificar y eliminar delegaciones y territorios | Sí | Sí | No | No |
| Ponderación de cada ítem por cargo (una para toda la municipalidad) | Agrega y edita | Agrega y edita | Visualiza | No |
| Metas generales de la municipalidad | Agrega y edita | Agrega y edita | Visualiza | No |
| Metas propias de una delegación (cambian el valor objetivo de un ítem) | Agrega y edita | Agrega y edita | Visualiza | No |
| Metas de un funcionario específico (reemplazan la de su cargo en un ítem) | Agrega y edita | Agrega y edita | Visualiza (su delegación) | Ve la suya en Mi Gestión |
| Ausencias (vacaciones, días administrativos y licencias) | Sí | Sí | Sí (su delegación) | No |
| Felicitaciones y reclamos | Sí | No | Sí (su delegación) | No |
| Auditoría (solo lectura) | Sí | Sí | No | No |
| Asistente de chat con IA | Sí | Sí | Sí | No |
| Entrar a Django Admin | Sí (superusuario) | No | No | No |

## Funcionalidades

- **Tablero por perfil:** cada grupo tiene su panel de inicio (`dashboard_admin`, `dashboard_coordinador`, `dashboard_delegado` y `dashboard_administrativo`).
- **Mantenedores con crear, buscar, listar, modificar y eliminar:** Usuarios (búsqueda por nombre, RUT o correo), Delegaciones con sus territorios (búsqueda por nombre, ámbito o territorio), Metas (búsqueda por cargo o ítem) y Registro de Atenciones (búsqueda por nombre o RUT). Eliminar siempre pide confirmación.
- **Selector de delegación** en la barra superior: filtra la información por delegación. En Metas, General muestra las metas de toda la municipalidad y una delegación muestra las suyas; el Delegado elige entre General y la suya. Un cargo cuya ponderación no suma 100% no se mide hasta completarla.
- **Transacciones:** registrar una actividad (con su ejecución, si corresponde) y validar o rechazar la ejecución.
- **Tubo de Trabajo:** actividades que dependen de factores externos y que se programan cuando aparece la fecha.
- **Semáforo de cumplimiento:** metas trimestrales, ponderaciones por cargo, resumen por delegación, atrasos de validación y exportación del semáforo.
- **Ausencias:** registro de vacaciones, días administrativos y licencias.
- **Felicitaciones y reclamos:** el Administrador gestiona los de todos los funcionarios y el Delegado los de su delegación; ambos pueden responder los reclamos de su alcance.
- **Auditoría de solo lectura**, con filtros por usuario, evento y fechas.
- **Perfil propio:** cada usuario edita su foto, teléfono y correo desde Editar perfil.

## Recuperación de contraseña y segundo factor

En el login, "¿Olvidaste tu contraseña?" envía un enlace con un token de un solo uso que vence en 2 horas. Se usan las vistas de recuperación de Django con plantillas propias (`templates/users/recuperar*`).

Para enviar correos reales con Gmail se usa una contraseña de aplicación (no la clave normal) en el `.env`:

```
EMAIL_HOST_USER=cuenta@gmail.com
EMAIL_HOST_PASSWORD='contraseña de aplicación'
EMAIL_PORT=587
```

`EMAIL_PORT=587` usa TLS. Si la red bloquea ese puerto, `EMAIL_PORT=465` usa SSL. Si `EMAIL_HOST_USER` queda vacío, el correo se muestra en la terminal en vez de enviarse.

El segundo factor por correo es opcional y se controla con `MFA_ACTIVO=True` en el `.env`. Debe activarse solo cuando los usuarios tengan correos reales y el envío de correo funcione.

Las contraseñas nuevas deben tener mayúscula, minúscula, número y símbolo (`ContrasenaSeguraValidator`, en `UsuarioApp/validators.py`).

## Flujo de una actividad

La **fecha de ingreso** se guarda sola; quien registra elige la **fecha de ejecución**, el **territorio** y, opcionalmente, la **solicitud social** a la que responde. El Funcionario y el Delegado registran a su propio nombre (no eligen encargado). El Administrador no registra actividades propias: al registrar (también en el Tubo) elige, entre todos los Funcionarios, quién la realizará, y la actividad queda a nombre de ese Funcionario (su delegación, su avance y la valida su Delegado); que la ingresó el Administrador queda en la auditoría. El territorio debe ser de la delegación del Funcionario elegido. Después, el encargado lo cambian el Administrador (al modificarla o desde el detalle) o el Delegado de esa delegación (desde el detalle). Las gestiones del Delegado no se asignan a otra persona.

| Caso | Estado inicial |
|---|---|
| Fecha de ejecución hoy o anterior | `REGISTRADA` (en revisión). Comentario obligatorio, foto opcional. |
| Fecha de ejecución posterior a hoy | `PROGRAMADA` (compromiso). |
| Depende de factores externos, sin fecha | `EN_TUBO`. La fecha se agrega después y pasa a `PROGRAMADA`. |
| Depende de factores externos, con fecha | `PROGRAMADA`, y sigue en el Tubo de Trabajo. |

Luego se registra la ejecución, el Delegado valida (`VALIDADA`) o rechaza con motivo (`RECHAZADA`), y se pueden agregar comentarios con fecha en la bitácora. El Administrador puede modificar una actividad no validada (el estado se recalcula) o eliminarla.

## Registro de Atenciones (Gestión Social)

Un funcionario registra la solicitud de una persona natural (fecha y funcionario automáticos). La persona (solicitante) se identifica por su RUT: si ya está registrada, el sistema completa nombre y teléfono; si no, pregunta "¿Desea agregar solicitante al sistema?" y la registra, opcionalmente como presidente, secretario o tesorero de una organización. Sus datos se guardan una sola vez, en la tabla `solicitante`, y las atenciones y actividades la referencian. Las acciones para atenderla son actividades vinculadas a ella. Estado de la solicitud: **Pendiente** (sin actividades), **En proceso** (con actividades) y **Atendida** (todas sus actividades vinculadas fueron validadas).

## Chatbot con IA

El sistema incluye un asistente de chat con IA en un widget flotante (abajo a la derecha), disponible para los roles **Admin, Coordinador y Delegado** y para el superusuario. El rol **Funcionario** no ve el widget y, si invoca los endpoints directamente, recibe `403` con el intento registrado en la auditoría (`ACCESO_DENEGADO`). Sin sesión, el usuario es enviado al login. El código vive en `ChatbotApp` y el historial se guarda por usuario en la tabla `mensaje_chat`; el botón **Nueva** del widget borra la conversación propia.

El asistente responde con **contexto real del SGR** (Fase 2): documentación interna y FAQ cargadas en la base (`DocumentoConocimiento`) más datos agregados de actividades, metas, atenciones, usuarios y ausencias, filtrados por el alcance del rol. Cada usuario tiene su **propia caché** y cada interacción queda registrada en `EventoChatbot` (prompt, contexto, mensajes, respuesta, modelo, origen, latencia, tokens, guardrails y documentos usados). El detalle técnico está en el código de `ChatbotApp` (`views.py`, `rag.py`, `guardrails.py` y `cliente_ia.py`).

La conversación se envía al proveedor **desde el servidor**: la ApiKey se lee del `.env`, nunca se incluye en plantillas, JavaScript ni respuestas, y los errores del proveedor se muestran con un mensaje genérico. El cliente HTTP usa solo la biblioteca estándar (`urllib.request`), por lo que no se agregaron dependencias.

Configuración en el `.env` (cualquier proveedor compatible con la API *OpenAI Chat Completions*):

```
CHATBOT_API_KEY='clave-del-proveedor'
CHATBOT_API_URL='https://api.openai.com/v1/chat/completions'
CHATBOT_MODEL='gpt-4o-mini'
CHATBOT_TIMEOUT=30

# Alternativa local (Ollama): se usa si CHATBOT_MODEL queda vacío
CHATBOT_LOCAL_API_URL='http://127.0.0.1:11434/v1/chat/completions'
CHATBOT_LOCAL_MODEL=''
CHATBOT_LOCAL_TIMEOUT=120
CHATBOT_LOCAL_REASONING_EFFORT='none'

# Fase 2: RAG, caché por usuario y observabilidad
CHATBOT_PROMPT_VERSION=2.2
CHATBOT_GUARDRAIL_MODO=completo
CHATBOT_CACHE_TTL=600
CHATBOT_CACHE_HISTORIAL_MENSAJES=4
CHATBOT_RATE_LIMIT=30
CHATBOT_RATE_VENTANA=3600
CHATBOT_RATE_BACKEND=db
CHATBOT_RAG_MAX_CARACTERES=4000
CHATBOT_MAX_RESPUESTA=4000
CHATBOT_CANARIOS=''
CHATBOT_MAX_HISTORIAL_MENSAJE=1000
CHATBOT_MAX_HISTORIAL_CARACTERES=4000
CHATBOT_MAX_PROMPT_CARACTERES=20000
CHATBOT_RETENCION_MENSAJES_DIAS=90
CHATBOT_RETENCION_EVENTOS_DIAS=365
CHATBOT_MAX_MENSAJES_POR_USUARIO=200
CHATBOT_LOG_LEVEL=INFO
```

| Proveedor | `CHATBOT_API_URL` | Ejemplo de `CHATBOT_MODEL` |
|---|---|----------------------------|
| OpenAI | `https://api.openai.com/v1/chat/completions` | `gpt-4o-mini`              |
| OpenRouter | `https://openrouter.ai/api/v1/chat/completions` | `openai/gpt-4o-mini`       |
| Groq | `https://api.groq.com/openai/v1/chat/completions` | `llama-3.3-70b-versatile`  |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions` | `gemini-2.0-flash`         |
| Ollama (local) | `http://127.0.0.1:11434/v1/chat/completions` | `Nombre del modelo`        |

El cliente elige el proveedor en este orden:

1. **API remota**: si `CHATBOT_API_KEY` y `CHATBOT_MODEL` tienen valor, se usa `CHATBOT_API_URL` con esa clave.
2. **Modelo local (Ollama)**: si `CHATBOT_MODEL` queda vacío y `CHATBOT_LOCAL_MODEL` tiene valor, se usa `CHATBOT_LOCAL_API_URL`, sin clave ni internet.
3. Si no hay ninguna de las dos configuraciones, el chatbot queda **desactivado** y el endpoint responde `503`.

En Docker, `127.0.0.1` dentro del contenedor `web` apunta al propio contenedor, no al host. Si Ollama corre en la máquina anfitriona, use una URL accesible desde el contenedor (por ejemplo, la IP del host o `host.docker.internal` si está configurado); para un despliegue con Docker se recomienda un proveedor remoto.

Para usar un **modelo local con Ollama** basta con tener Ollama corriendo (`ollama serve`, por defecto en `http://127.0.0.1:11434`) y el modelo descargado (`ollama pull qwen3.5_progra_128k:latest` o el que se prefiera). El nombre debe ser el ID exacto que muestra `ollama list`. Si el modelo es de **razonamiento** (por ejemplo las familias Qwen), `CHATBOT_LOCAL_REASONING_EFFORT='none'` hace que la respuesta llegue en `content` en lugar de quedarse en `reasoning`; dejar esa variable vacía si el servidor local no acepta el parámetro. Cambiar de proveedor solo requiere editar el `.env` y reiniciar el servidor; no hay que tocar código. Cada mensaje se limita a 2000 caracteres y al proveedor se le envían como contexto los últimos 12 mensajes del usuario.

Endpoints (JSON, solo usuarios autenticados con acceso):

| Ruta | Método | Uso |
|---|---|---|
| `/chatbot/mensaje/` | POST | Envía la pregunta y devuelve `{"respuesta", "fecha"}` (400/403/429/502/503 ante errores) |
| `/chatbot/historial/` | GET | Últimos 50 mensajes del usuario, en orden cronológico |
| `/chatbot/limpiar/` | POST | Borra la conversación del usuario autenticado |

### RAG, caché y observabilidad (Fase 2)

- **Documentación**: `python manage.py cargar_conocimiento_chatbot` carga 12 documentos iniciales
  (idempotente, se puede ejecutar varias veces). El Administrador los edita en Django Admin.
- **Datos por rol**: Admin, Coordinador y superusuario reciben datos de toda la municipalidad; el
  Delegado, solo de su delegación. El contexto no incluye nombres, RUT ni teléfonos.
- **Guardrails**: se rechazan los intentos claros de prompt injection, se aplica un rate limit por
  usuario (`429`) y se sanean secretos/truncado en la salida.
- **Caché por usuario**: clave `chatbot:respuesta:{usuario_id}:{sha256(...)}`; nunca se comparte
  entre usuarios. TTL configurable (`CHATBOT_CACHE_TTL`, 600 s por defecto).
- **Observabilidad**: cada interacción (incluidos bloqueos y errores) queda en `EventoChatbot` y en
  `logs/chatbot.log`. El evento es de solo lectura en Django Admin.
- **Limitación**: la caché de respuestas es `LocMemCache`, por proceso. Con varios workers cada uno
  tiene su propia caché; el rate limit usa la base de datos por defecto (`CHATBOT_RATE_BACKEND=db`),
  por lo que se comparte entre procesos.

## Pruebas automatizadas

Con Docker Compose, desde la raíz del repositorio:

```
docker compose exec web python manage.py test
```

Si se ejecuta sin Docker, con el entorno virtual activo:

```
python manage.py test
```

Son **609 pruebas con `django.test`**, sobre una base temporal, que cubren login y bloqueo, contraseña temporal, grupos y permisos, protección de vistas, recuperación de contraseña, tableros por perfil, mantenedores, reglas de la Municipalidad, Hitos, Tubo de Trabajo, tendencia semanal, transacciones y auditoría. Adicionalmente, `pruebas_selenium/` contiene **59 pruebas de interfaz con Selenium** que se ejecutan aparte: en total, el proyecto tiene **668 pruebas automatizadas**.

## Seguridad de login: `django-axes` (único mecanismo de bloqueo)

`requirements.txt` incluye `django-axes==9.1.0`, activo en todo el proyecto para el **login del SGR** y para **Django Admin** (`/admin/`). No existe otro bloqueo por intentos en la aplicación (`UsuarioApp/seguridad.py` solo conserva el segundo factor y el registro de fallos en la auditoría):

- Bloquea únicamente la **IP de origen** tras **5 intentos fallidos** (`AXES_FAILURE_LIMIT = LOGIN_MAX_INTENTOS`)
  durante **15 minutos** (`AXES_COOLOFF_TIME = timedelta(minutes=LOGIN_MINUTOS_BLOQUEO)`), sin importar qué RUT se
  ingrese. La petición bloqueada responde `429` con la pantalla `templates/users/login_bloqueado.html`.
- Un ingreso exitoso reinicia el contador (`AXES_RESET_ON_SUCCESS=True`) y los intentos vencidos dejan de contar
  (`AXES_USE_ATTEMPT_EXPIRATION=True`).
- Al ser por IP, los usuarios que comparten una misma salida a Internet (por ejemplo, la red de la Municipalidad)
  comparten el contador y el bloqueo: si esa IP acumula 5 fallos, nadie desde esa IP podrá ingresar durante 15 minutos.
- La IP se obtiene con `AuditoriaApp.origen.ip_de`, la misma que usa la auditoría (solo toma `X-Forwarded-For` con
  `AUDITORIA_CONFIAR_PROXY=True`).
- En despliegue hay que ejecutar `python manage.py migrate` para crear las tablas de axes (`axes_accessattempt`, etc.).

## Dependencias opcionales de seguridad

Estas dependencias **no están instaladas en `requirements.txt` ni activadas** en `settings.py`. Agrégalas y actívalas solo después de configurarlas y probarlas:

| Dependencia | Para qué sirve | Activación mínima |
|---|---|---|
| `argon2-cffi` | Hash de contraseñas con Argon2 | Agregar `PASSWORD_HASHERS` con `Argon2PasswordHasher` en primer lugar. |
| `sentry-sdk` | Reporte de errores en producción | Inicializar con `SENTRY_DSN`, sin enviar datos personales. |
| `django-cleanup` | Borrar archivos al eliminar o reemplazar un modelo | Agregar `django_cleanup.apps.CleanupConfig` después de las apps con archivos. |

## Estructura del proyecto

| App | Contenido |
|---|---|
| `UsuarioApp` | Usuarios, roles, delegaciones, cargos, catálogos, login, contraseña temporal, recuperación de contraseña, Administración y comando `crear_grupos` |
| `IndicadoresApp` | Periodos, metas, ponderaciones, semáforo, tendencia semanal, resumen por delegación, ausencias, felicitaciones y reclamos, y comandos `respaldar_bd` y `alerta_semaforo` |
| `ActividadesApp` | Actividades, compromisos, Hitos, Tubo de Trabajo, evidencias, verificación, territorios y gestión social: organizaciones, solicitantes, representantes y atenciones |
| `AuditoriaApp` | Bitácora de cambios y accesos denegados |
| `ChatbotApp` | Asistente de chat con IA: modelos `MensajeChat`, `DocumentoConocimiento` y `EventoChatbot`, cliente del proveedor, RAG, guardrails, caché por usuario, endpoints JSON, widget, JS y CSS |
| `config` | Configuración del proyecto (lee el `.env`) |
| `nginx` | Configuración del proxy inverso y ubicación de los certificados SSL |
| `Dockerfile` y `docker-compose.yml` | Imagen de la aplicación y orquestación de `db`, `web` y `nginx` |

