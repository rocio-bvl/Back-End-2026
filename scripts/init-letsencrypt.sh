#!/usr/bin/env bash
#
# Emite un certificado Let's Encrypt para el dominio del sitio y deja nginx
# sirviendo HTTPS sin advertencias. Se puede ejecutar varias veces: si el
# certificado ya existe, solo reinicia los servicios.
#
# Uso normal (en el servidor, desde la raíz del repositorio):
#   sudo bash scripts/init-letsencrypt.sh
#
# Otro dominio o correo:
#   sudo DOMAIN=otro.ddns.net EMAIL=otro@correo.cl bash scripts/init-letsencrypt.sh
#
# Probar primero contra el entorno de pruebas de Let's Encrypt:
#   sudo STAGING=1 bash scripts/init-letsencrypt.sh
#
set -euo pipefail

DOMAIN="${DOMAIN:-srg-laserena.ddns.net}"
EMAIL="${EMAIL:-sgr.laserena@gmail.com}"
STAGING="${STAGING:-0}"

cd "$(dirname "$0")/.."

if [ ! -f docker-compose.yml ]; then
  echo "ERROR: ejecuta este script desde el repositorio (no se encontró docker-compose.yml)." >&2
  exit 1
fi

# En el servidor Docker suele requerir sudo; en local no.
if docker info >/dev/null 2>&1; then
  DC="docker compose"
else
  DC="sudo docker compose"
fi

echo "Dominio: $DOMAIN"
echo "Correo:  $EMAIL"

mkdir -p certbot/conf certbot/www

# Si ya hay un certificado emitido, no se vuelve a pedir.
if [ -f "certbot/conf/renewal/$DOMAIN.conf" ]; then
  echo "Ya existe un certificado para $DOMAIN. Reiniciando servicios..."
  $DC up -d
  $DC exec nginx nginx -s reload
  echo "Listo."
  exit 0
fi

# 1) Certificado temporal para que nginx pueda arrancar mientras se emite el real.
echo "Creando certificado temporal..."
mkdir -p "certbot/conf/live/$DOMAIN"
openssl req -x509 -nodes -days 1 -newkey rsa:2048 \
  -keyout "certbot/conf/live/$DOMAIN/privkey.pem" \
  -out "certbot/conf/live/$DOMAIN/fullchain.pem" \
  -subj "/CN=$DOMAIN" >/dev/null 2>&1

# 2) Arrancar nginx; sirve el reto ACME por HTTP en /.well-known/acme-challenge/.
echo "Iniciando nginx..."
$DC up -d nginx

# 3) Quitar el temporal y solicitar el certificado real.
rm -rf "certbot/conf/live/$DOMAIN" \
       "certbot/conf/archive/$DOMAIN" \
       "certbot/conf/renewal/$DOMAIN.conf"

STAGING_ARGS=()
if [ "$STAGING" = "1" ]; then
  STAGING_ARGS=(--staging)
  echo "Modo staging activado (certificado de prueba, el navegador seguirá advirtiendo)."
fi

echo "Solicitando certificado a Let's Encrypt..."
$DC run --rm --entrypoint certbot certbot certonly \
  --webroot -w /var/www/certbot \
  -d "$DOMAIN" \
  --email "$EMAIL" \
  --agree-tos --no-eff-email --non-interactive \
  "${STAGING_ARGS[@]}"

# 4) Recargar nginx con el certificado real y activar la renovación automática.
echo "Recargando nginx..."
$DC exec nginx nginx -s reload
$DC up -d certbot

echo
echo "Listo. Verifica con:"
echo "  curl -I https://$DOMAIN"
