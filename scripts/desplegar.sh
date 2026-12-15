#!/usr/bin/env bash
#
# Despliegue automatizado del SGR con Docker Compose.
#
# Este script NO crea ni modifica el archivo .env: debe existir antes de
# ejecutarlo. Solo pregunta los datos de despliegue (HTTPS, dominio y puertos),
# genera una configuración de Compose/Nginx para esa instalación, levanta los
# contenedores y ejecuta migraciones, datos iniciales, grupos, conocimiento del
# chatbot y archivos estáticos.
#
# Uso:
#   bash scripts/desplegar.sh
#   sudo bash scripts/desplegar.sh
#
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# El script puede estar en la raíz del proyecto o dentro de scripts/.
if [[ -f "$SCRIPT_DIR/docker-compose.yml" ]]; then
  ROOT_DIR="$SCRIPT_DIR"
else
  ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
fi
cd "$ROOT_DIR"

ENV_FILE="$ROOT_DIR/.env"
BASE_COMPOSE="$ROOT_DIR/docker-compose.yml"
DEPLOY_COMPOSE="$ROOT_DIR/docker-compose.deploy.yml"
DEPLOY_DIR="$ROOT_DIR/deploy"
OVERRIDE_COMPOSE="$DEPLOY_DIR/docker-compose.override.yml"
NGINX_CONF="$DEPLOY_DIR/nginx.conf"
INIT_LE="$ROOT_DIR/scripts/init-letsencrypt.sh"

if [[ -t 1 ]]; then
  C_BLUE=$'\033[1;34m'
  C_GREEN=$'\033[1;32m'
  C_YELLOW=$'\033[1;33m'
  C_RED=$'\033[1;31m'
  C_RESET=$'\033[0m'
else
  C_BLUE=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_RESET=""
fi

info()  { printf '%s[INFO]%s %s\n' "$C_BLUE" "$C_RESET" "$*"; }
ok()    { printf '%s[OK]%s %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn()  { printf '%s[AVISO]%s %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }
die()   { printf '%s[ERROR]%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; exit 1; }
on_error() {
  local code=$?
  printf '%s[ERROR]%s El despliegue falló en la línea %s.\n' "$C_RED" "$C_RESET" "$1" >&2
  exit "$code"
}
trap 'on_error "$LINENO"' ERR

usage() {
  cat <<'EOF'
Despliegue automatizado del SGR (Docker Compose).

  - Requiere que .env exista y esté completo. NO lo crea.
  - Pregunta modo HTTPS, dominio/IP y puertos públicos.
  - Genera docker-compose.deploy.yml y deploy/ (Nginx + override de Compose).
  - Levanta MariaDB, Django/Gunicorn y Nginx.
  - Aplica migraciones, datos iniciales opcionales, grupos, conocimiento
    del chatbot y collectstatic.

Uso:
  bash scripts/desplegar.sh
  sudo bash scripts/desplegar.sh
EOF
}

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  "") ;;
  *) die "Opción no reconocida: $1. Usa --help." ;;
esac

# Se comprueba antes que cualquier otra cosa para dar un mensaje claro.
if [[ ! -f "$ENV_FILE" ]]; then
  die "No existe .env. Primero se debe crear .env (por ejemplo: cp .env.example .env) y completar sus valores. Este script no lo crea."
fi

[[ -t 0 ]] || die "Este script es interactivo: ejecútalo desde una terminal."

for cmd in docker openssl curl sed grep awk; do
  command -v "$cmd" >/dev/null 2>&1 || die "Falta el comando '$cmd'."
done

[[ -f "$BASE_COMPOSE" ]] || die "No se encontró docker-compose.yml. Ejecuta el script desde el repositorio."
[[ -f "$ROOT_DIR/Dockerfile" ]] || die "No se encontró Dockerfile."
[[ -f "$INIT_LE" ]] || die "No se encontró scripts/init-letsencrypt.sh."

# ---------------------------------------------------------------------------
# .env: obligatorio y creado manualmente por el usuario
# ---------------------------------------------------------------------------
env_value() {
  local key="$1" line
  line="$(grep -E "^[[:space:]]*${key}=" "$ENV_FILE" | tail -n 1 || true)"
  [[ -n "$line" ]] || return 0
  printf '%s' "${line#*=}" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' | tr -d "\"'"
}

require_env() {
  local key="$1" value
  grep -qE "^[[:space:]]*${key}=" "$ENV_FILE" || die "Falta $key en .env."
  value="$(env_value "$key")"
  [[ -n "$value" ]] || die "$key está vacío en .env."
}

require_env SECRET_KEY
require_env DB_NAME
require_env DB_USER
require_env DB_PASSWORD
require_env MYSQL_ROOT_PASSWORD

[[ "$(env_value SECRET_KEY)" != *"escribe-aqui"* ]] || \
  die "SECRET_KEY sigue siendo el valor de ejemplo. Cámbiala en .env antes de desplegar."
[[ "$(env_value DB_HOST)" == "db" ]] || \
  die "DB_HOST debe ser 'db' dentro de Docker (no 127.0.0.1). Corrige .env."

# ---------------------------------------------------------------------------
# Docker / Compose
# ---------------------------------------------------------------------------
if docker info >/dev/null 2>&1; then
  DC=(docker compose)
else
  command -v sudo >/dev/null 2>&1 || die "Docker no está disponible y no existe sudo."
  info "Docker requiere sudo; se pedirá la contraseña si es necesario."
  sudo -v || die "No se pudo obtener sudo."
  DC=(sudo docker compose)
fi

"${DC[@]}" version >/dev/null 2>&1 || die "Docker Compose v2 no está disponible."

compose() {
  "${DC[@]}" -f "$DEPLOY_COMPOSE" -f "$OVERRIDE_COMPOSE" "$@"
}

# ---------------------------------------------------------------------------
# Preguntas
# ---------------------------------------------------------------------------
ask() {
  local prompt="$1" default="${2:-}" answer
  read -r -p "${prompt} [${default}]: " answer
  printf '%s' "${answer:-$default}"
}

ask_yes_no() {
  local prompt="$1" default="${2:-n}" answer
  while true; do
    read -r -p "${prompt} [${default}]: " answer
    answer="${answer:-$default}"
    case "${answer,,}" in
      s|si|sí|y|yes) printf 's'; return 0 ;;
      n|no) printf 'n'; return 0 ;;
      *) warn "Responde 's' o 'n'." ;;
    esac
  done
}

validate_port() {
  local p="$1"
  [[ "$p" =~ ^[0-9]+$ ]] || die "Puerto inválido: $p"
  (( 10#$p >= 1 && 10#$p <= 65535 )) || die "Puerto fuera de rango: $p"
}

validate_domain() {
  local d="$1"
  [[ ${#d} -gt 0 && ${#d} -le 253 ]] || die "Dominio/IP inválido."
  [[ "$d" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] || \
    die "Dominio/IP inválido: usa letras, números, puntos y guiones."
}

is_ip() {
  [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]
}

port_in_use() {
  command -v ss >/dev/null 2>&1 || return 1
  ss -ltn "sport = :$1" 2>/dev/null | grep -q LISTEN
}

DEFAULT_DOMAIN="$(env_value ALLOWED_HOSTS | tr ',' '\n' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' | grep -vE '^(localhost|127\.0\.0\.1|0\.0\.0\.0|web)$' | head -n 1 || true)"
DEFAULT_DOMAIN="${DEFAULT_DOMAIN:-localhost}"

echo
info "Configuración del despliegue"
echo "Modo de HTTPS:"
echo "  1) Let's Encrypt (recomendado; requiere dominio público y puerto 80)"
echo "  2) Certificado autofirmado (el navegador mostrará una advertencia)"
echo "  3) Sin HTTPS (solo HTTP)"
MODE_OPT="$(ask "Selecciona una opción" "1")"
case "$MODE_OPT" in
  1) HTTPS_MODE="letsencrypt" ;;
  2) HTTPS_MODE="selfsigned" ;;
  3) HTTPS_MODE="none" ;;
  *) die "Opción inválida: $MODE_OPT" ;;
esac

DOMAIN="$(ask "Dominio o IP del sitio" "$DEFAULT_DOMAIN")"
validate_domain "$DOMAIN"

HTTP_PORT="$(ask "Puerto HTTP público" "80")"
validate_port "$HTTP_PORT"
HTTP_PORT=$((10#$HTTP_PORT))
port_in_use "$HTTP_PORT" && warn "El puerto $HTTP_PORT ya está en uso; si pertenece a otro servicio, el despliegue fallará."

HTTPS_PORT=""
if [[ "$HTTPS_MODE" != "none" ]]; then
  HTTPS_PORT="$(ask "Puerto HTTPS público" "443")"
  validate_port "$HTTPS_PORT"
  HTTPS_PORT=$((10#$HTTPS_PORT))
  port_in_use "$HTTPS_PORT" && warn "El puerto $HTTPS_PORT ya está en uso; si pertenece a otro servicio, el despliegue fallará."
fi

LE_EMAIL=""
LE_STAGING=0
if [[ "$HTTPS_MODE" == "letsencrypt" ]]; then
  [[ "$HTTP_PORT" == "80" ]] || \
    die "Let's Encrypt requiere que el puerto HTTP público sea 80 (reto HTTP-01). Usa autofirmado o cambia el puerto."
  is_ip "$DOMAIN" && \
    die "Let's Encrypt no emite certificados para direcciones IP. Usa un dominio o el modo autofirmado."

  DEFAULT_EMAIL="$(env_value EMAIL_HOST_USER)"
  DEFAULT_EMAIL="${DEFAULT_EMAIL:-admin@$DOMAIN}"
  LE_EMAIL="$(ask "Correo para Let's Encrypt" "$DEFAULT_EMAIL")"
  [[ "$LE_EMAIL" =~ ^[^@]+@[^@]+\.[^@]+$ ]] || die "Correo inválido: $LE_EMAIL"
  if [[ "$(ask_yes_no "¿Usar staging de Let's Encrypt? (recomendado para pruebas)" "n")" == "s" ]]; then
    LE_STAGING=1
  fi
fi

REGEN_CERT="n"
if [[ "$HTTPS_MODE" == "selfsigned" && -f "$ROOT_DIR/nginx/ssl/selfsigned.crt" ]]; then
  REGEN_CERT="$(ask_yes_no "Ya existe un certificado autofirmado. ¿Regenerarlo?" "n")"
fi

if [[ "$HTTP_PORT" == "80" ]]; then
  HTTP_URL="http://$DOMAIN"
else
  HTTP_URL="http://$DOMAIN:$HTTP_PORT"
fi

if [[ "$HTTPS_MODE" != "none" ]]; then
  if [[ "$HTTPS_PORT" == "443" ]]; then
    HTTPS_URL="https://$DOMAIN"
  else
    HTTPS_URL="https://$DOMAIN:$HTTPS_PORT"
  fi
  PUBLIC_URL="$HTTPS_URL"
else
  HTTPS_URL=""
  PUBLIC_URL="$HTTP_URL"
fi

ALLOWED_HOSTS="$(printf '%s\n' localhost 127.0.0.1 "$DOMAIN" | awk '!seen[$0]++' | paste -sd, -)"
CSRF_ORIGINS="$HTTPS_URL"

echo
echo "Resumen:"
echo "  Dominio/IP : $DOMAIN"
case "$HTTPS_MODE" in
  letsencrypt)
    if [[ "$LE_STAGING" == "1" ]]; then
      echo "  HTTPS      : Let's Encrypt (staging)"
    else
      echo "  HTTPS      : Let's Encrypt"
    fi
    ;;
  selfsigned)  echo "  HTTPS      : certificado autofirmado" ;;
  none)        echo "  HTTPS      : desactivado (solo HTTP)" ;;
esac
echo "  HTTP       : puerto $HTTP_PORT -> 80"
[[ "$HTTPS_MODE" != "none" ]] && echo "  HTTPS      : puerto $HTTPS_PORT -> 443"
echo "  URL pública: $PUBLIC_URL"
echo "  .env       : existente (no se crea ni se modifica)"
echo

[[ "$(ask_yes_no "¿Continuar con el despliegue?" "s")" == "s" ]] || die "Despliegue cancelado."

# ---------------------------------------------------------------------------
# Archivos generados para esta instalación
# ---------------------------------------------------------------------------
info "Generando configuración de despliegue..."
mkdir -p "$DEPLOY_DIR" "$ROOT_DIR/certbot/conf" "$ROOT_DIR/certbot/www" "$ROOT_DIR/nginx/ssl"

sed -e "s|- \"80:80\"|- \"${HTTP_PORT}:80\"|" \
    -e "s|./nginx/default.conf:/etc/nginx/conf.d/default.conf:ro|./deploy/nginx.conf:/etc/nginx/conf.d/default.conf:ro|" \
    "$BASE_COMPOSE" > "$DEPLOY_COMPOSE"

grep -q "${HTTP_PORT}:80" "$DEPLOY_COMPOSE" || die "No se pudo ajustar el puerto HTTP en docker-compose.yml."
grep -q "./deploy/nginx.conf" "$DEPLOY_COMPOSE" || die "No se pudo ajustar la configuración de Nginx en Compose."

if [[ "$HTTPS_MODE" == "none" ]]; then
  sed -i '/- "443:443"/d' "$DEPLOY_COMPOSE"
else
  sed -i "s|- \"443:443\"|- \"${HTTPS_PORT}:443\"|" "$DEPLOY_COMPOSE"
  grep -q "${HTTPS_PORT}:443" "$DEPLOY_COMPOSE" || die "No se pudo ajustar el puerto HTTPS en docker-compose.yml."
fi

CERT_PATH=""
KEY_PATH=""
if [[ "$HTTPS_MODE" == "letsencrypt" ]]; then
  CERT_PATH="/etc/letsencrypt/live/$DOMAIN/fullchain.pem"
  KEY_PATH="/etc/letsencrypt/live/$DOMAIN/privkey.pem"
elif [[ "$HTTPS_MODE" == "selfsigned" ]]; then
  CERT_PATH="/etc/nginx/ssl/selfsigned.crt"
  KEY_PATH="/etc/nginx/ssl/selfsigned.key"
fi

if [[ "$HTTPS_MODE" != "none" ]]; then
  if [[ "$HTTPS_PORT" == "443" ]]; then
    REDIRECT_TARGET='https://$host$request_uri'
  else
    REDIRECT_TARGET="https://\$host:${HTTPS_PORT}\$request_uri"
  fi
fi

cat > "$NGINX_CONF" <<EOF
upstream django_backend {
    server web:8000;
}

server {
    listen 80;
    server_name $DOMAIN;
EOF

if [[ "$HTTPS_MODE" == "letsencrypt" ]]; then
  cat >> "$NGINX_CONF" <<'EOF'
    location /.well-known/acme-challenge/ {
        root /var/www/certbot;
    }
EOF
fi

if [[ "$HTTPS_MODE" != "none" ]]; then
  cat >> "$NGINX_CONF" <<EOF
    location / {
        return 301 $REDIRECT_TARGET;
    }
}

server {
    listen 443 ssl;
    server_name $DOMAIN;

    ssl_certificate $CERT_PATH;
    ssl_certificate_key $KEY_PATH;

    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers HIGH:!aNULL:!MD5;
    ssl_prefer_server_ciphers on;

    server_tokens off;
    client_max_body_size 10M;

    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options DENY always;
    add_header Referrer-Policy strict-origin-when-cross-origin always;

    location / {
        proxy_pass http://django_backend;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Host \$host;
        proxy_redirect off;
        proxy_read_timeout 660s;
        proxy_send_timeout 660s;
    }

    location /static/ {
        alias /app/staticfiles/;
    }
}
EOF
else
  cat >> "$NGINX_CONF" <<EOF
    server_tokens off;
    client_max_body_size 10M;

    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options DENY always;
    add_header Referrer-Policy strict-origin-when-cross-origin always;

    location / {
        proxy_pass http://django_backend;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Host \$host;
        proxy_redirect off;
        proxy_read_timeout 660s;
        proxy_send_timeout 660s;
    }

    location /static/ {
        alias /app/staticfiles/;
    }
}
EOF
fi

USAR_HTTPS_VALUE="False"
HEALTH_HEADERS="'Host': '$DOMAIN'"
if [[ "$HTTPS_MODE" != "none" ]]; then
  USAR_HTTPS_VALUE="True"
  HEALTH_HEADERS="'Host': '$DOMAIN', 'X-Forwarded-Proto': 'https'"
fi

cat > "$OVERRIDE_COMPOSE" <<EOF
services:
  web:
    environment:
      DEBUG: "False"
      USAR_HTTPS: "$USAR_HTTPS_VALUE"
      ALLOWED_HOSTS: "$ALLOWED_HOSTS"
      CSRF_TRUSTED_ORIGINS: "$CSRF_ORIGINS"
      AUDITORIA_CONFIAR_PROXY: "True"
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; req=urllib.request.Request('http://127.0.0.1:8000/usuarios/login/', headers={$HEALTH_HEADERS}); urllib.request.urlopen(req, timeout=5)"]
EOF

if [[ "$HTTPS_MODE" == "selfsigned" ]]; then
  if [[ ! -f "$ROOT_DIR/nginx/ssl/selfsigned.crt" || ! -f "$ROOT_DIR/nginx/ssl/selfsigned.key" || "$REGEN_CERT" == "s" ]]; then
    info "Generando certificado autofirmado para $DOMAIN..."
    SAN="DNS:$DOMAIN"
    is_ip "$DOMAIN" && SAN="IP:$DOMAIN"
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
      -keyout "$ROOT_DIR/nginx/ssl/selfsigned.key" \
      -out "$ROOT_DIR/nginx/ssl/selfsigned.crt" \
      -subj "/CN=$DOMAIN" \
      -addext "subjectAltName=$SAN"
    chmod 600 "$ROOT_DIR/nginx/ssl/selfsigned.key"
  else
    info "Usando el certificado autofirmado existente."
  fi
fi

"${DC[@]}" -f "$DEPLOY_COMPOSE" -f "$OVERRIDE_COMPOSE" config >/dev/null || \
  die "La configuración generada de Docker Compose no es válida."

# ---------------------------------------------------------------------------
# Levantar servicios
# ---------------------------------------------------------------------------
info "Construyendo y levantando servicios..."
if [[ "$HTTPS_MODE" == "letsencrypt" ]]; then
  # Nginx se inicia dentro de init-letsencrypt.sh, después de crear el
  # certificado temporal; si arrancara antes, fallaría por falta de certificado.
  compose up -d --build db web
else
  compose up -d --build db web nginx
fi

wait_for_db() {
  local i
  for i in $(seq 1 60); do
    if compose exec -T db sh -c \
      'mariadb-admin ping -h 127.0.0.1 -uroot -p"$MYSQL_ROOT_PASSWORD" --silent 2>/dev/null || mysqladmin ping -h 127.0.0.1 -uroot -p"$MYSQL_ROOT_PASSWORD" --silent 2>/dev/null' \
      >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  return 1
}

info "Esperando a que MariaDB esté lista..."
if ! wait_for_db; then
  compose logs --tail=50 db || true
  die "MariaDB no respondió. Revisa los logs con: ${DC[*]} -f docker-compose.deploy.yml logs db"
fi
ok "MariaDB está lista."

# Verificar que las credenciales de .env coinciden con el volumen existente.
# Es un error común reutilizar un volumen creado con otro .env: MariaDB conserva
# los usuarios y contraseñas de la primera inicialización.
if ! compose exec -T db sh -c \
  'mariadb -uroot -p"$MYSQL_ROOT_PASSWORD" -e "SELECT 1" >/dev/null 2>&1'; then
  die "MariaDB ya tiene datos en el volumen, pero MYSQL_ROOT_PASSWORD de .env no coincide con el usuario root existente. Use la contraseña anterior o restablezca las credenciales del volumen."
fi
if ! compose exec -T db sh -c \
  'mariadb -u"$MYSQL_USER" -p"$MYSQL_PASSWORD" "$MYSQL_DATABASE" -e "SELECT 1" >/dev/null 2>&1'; then
  die "MariaDB ya tiene datos en el volumen, pero DB_USER/DB_PASSWORD de .env no coinciden con el usuario de la aplicación. Use las credenciales anteriores o restablezca las credenciales del volumen."
fi

if [[ "$HTTPS_MODE" == "letsencrypt" ]]; then
  info "Solicitando certificado Let's Encrypt para $DOMAIN..."
  export COMPOSE_FILE="$DEPLOY_COMPOSE:$OVERRIDE_COMPOSE"
  if [[ "${DC[0]}" == "sudo" ]]; then
    sudo env DOMAIN="$DOMAIN" EMAIL="$LE_EMAIL" STAGING="$LE_STAGING" \
      COMPOSE_FILE="$COMPOSE_FILE" bash "$INIT_LE"
  else
    DOMAIN="$DOMAIN" EMAIL="$LE_EMAIL" STAGING="$LE_STAGING" bash "$INIT_LE"
  fi
  ok "Certificado Let's Encrypt emitido y Nginx iniciado."
fi

# ---------------------------------------------------------------------------
# Base de datos, datos iniciales y archivos estáticos
# ---------------------------------------------------------------------------
DB_TABLES=""
if ! DB_TABLES="$(compose exec -T db sh -c \
  'mariadb -N -B -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE" -e "SHOW TABLES"')"; then
  die "No se pudo consultar el estado de la base de datos con las credenciales de .env."
fi
DB_TABLES="$(printf '%s\n' "$DB_TABLES" | sed '/^[[:space:]]*$/d' | wc -l | tr -d ' ')"
DB_TABLES="${DB_TABLES:-0}"

IMPORT_DATA="n"
if [[ "$DB_TABLES" -eq 0 ]]; then
  if [[ -f "$ROOT_DIR/datos_iniciales.sql" ]]; then
    IMPORT_DATA="$(ask_yes_no "¿Importar datos_iniciales.sql? (solo instalación nueva)" "s")"
  else
    warn "No existe datos_iniciales.sql; se omite la carga inicial."
  fi
else
  info "La base ya contiene $DB_TABLES tablas; se omite datos_iniciales.sql."
fi

info "Aplicando migraciones..."
compose exec -T web python manage.py migrate --noinput

if [[ "$IMPORT_DATA" == "s" ]]; then
  info "Importando datos iniciales..."
  compose exec -T db sh -c \
    'mariadb -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' \
    < "$ROOT_DIR/datos_iniciales.sql"
fi

info "Creando grupos y permisos..."
compose exec -T web python manage.py crear_grupos

info "Cargando conocimiento del chatbot..."
compose exec -T web python manage.py cargar_conocimiento_chatbot

info "Preparando archivos estáticos y permisos..."
compose exec -T -u root web chown -R django_user:django_user /app/staticfiles /app/media
compose exec -T web python manage.py collectstatic --noinput

info "Verificando Django..."
compose exec -T web python manage.py check

# ---------------------------------------------------------------------------
# Nginx y verificación final
# ---------------------------------------------------------------------------
if [[ "$HTTPS_MODE" != "letsencrypt" ]]; then
  info "Verificando configuración de Nginx..."
  compose exec -T nginx nginx -t
  compose exec -T nginx nginx -s reload
  compose stop certbot >/dev/null 2>&1 || true
else
  compose exec -T nginx nginx -t
fi

sleep 3
if [[ "$HTTPS_MODE" == "none" ]]; then
  CHECK_URL="http://127.0.0.1:${HTTP_PORT}/usuarios/login/"
else
  CHECK_URL="https://127.0.0.1:${HTTPS_PORT}/usuarios/login/"
fi

info "Comprobando disponibilidad en $CHECK_URL ..."
if curl -kfsS --max-time 15 -H "Host: $DOMAIN" "$CHECK_URL" >/dev/null 2>&1; then
  ok "El sitio responde correctamente."
else
  warn "No se pudo verificar el sitio desde el servidor. Revisa: ${DC[*]} -f docker-compose.deploy.yml logs nginx web"
fi

echo
ok "Despliegue completado."
echo "  URL pública : $PUBLIC_URL"
echo "  Estado      : ${DC[*]} -f docker-compose.deploy.yml -f deploy/docker-compose.override.yml ps"
echo "  Logs        : ${DC[*]} -f docker-compose.deploy.yml -f deploy/docker-compose.override.yml logs -f web nginx"
echo "  Config      : docker-compose.deploy.yml, deploy/nginx.conf, deploy/docker-compose.override.yml"
echo "  .env        : no fue creado ni modificado por este script."

if [[ "$HTTPS_MODE" == "selfsigned" ]]; then
  warn "El certificado es autofirmado: el navegador mostrará una advertencia que debes aceptar."
fi
if [[ "$HTTPS_MODE" == "letsencrypt" && "$LE_STAGING" == "1" ]]; then
  warn "Se usó el entorno staging de Let's Encrypt: el certificado NO es de confianza pública."
fi
if [[ "$HTTPS_MODE" == "none" ]]; then
  warn "HTTPS está desactivado: el tráfico viaja sin cifrar. Actívalo cuando tengas dominio y certificado."
fi

if [[ "$HTTPS_MODE" == "letsencrypt" ]]; then
  echo "  Renovación  : el contenedor certbot renueva automáticamente cada 12 h."
fi
