"""Protección del inicio de sesión (OWASP A07): límite de intentos y segundo factor por correo.

Límite de intentos: los fallos se guardan en la auditoría (evento LOGIN_FALLIDO, id_entidad = RUT, con la IP de
origen en su columna). Se bloquea por IP, no por cuenta: así nadie puede dejar sin acceso a otra persona (por
ejemplo, al Administrador) escribiendo mal su contraseña a propósito.
- RUT + IP: con LOGIN_MAX_INTENTOS fallos de un RUT desde una IP dentro de LOGIN_MINUTOS_BLOQUEO minutos, ese RUT
  queda bloqueado SOLO desde esa IP. Su dueño sigue entrando desde su propio equipo. Un ingreso exitoso desde esa
  IP (last_login) reinicia la cuenta.
- Tope por IP: con LOGIN_MAX_INTENTOS_IP fallos desde una IP (con cualquier RUT) en esos minutos, esa IP queda
  bloqueada para todos los RUT. Frena a quien prueba muchas cuentas. Este tope no se reinicia con un ingreso
  exitoso: si no, bastaría entrar con la cuenta propia para seguir probando otras.
Detrás de Nginx la IP real llega en X-Forwarded-For: el servidor debe tener AUDITORIA_CONFIAR_PROXY=True. Si no,
todas las peticiones parecen venir de la IP de Nginx y el tope por IP afectaría a todos.

Segundo factor: después de la contraseña correcta se envía un código de 6 dígitos al correo del usuario.
La sesión de Django recién se abre cuando el código es correcto. En la sesión solo se guarda un resumen (HMAC)
del código, nunca el código mismo.
"""
import secrets
import time
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from AuditoriaApp.models import Auditoria
from AuditoriaApp.origen import ip_de
from AuditoriaApp.registro import registrar_auditoria

CLAVE_SESION = 'mfa_pendiente'


# ---------------------------------------------------------------------------
# Límite de intentos
# ---------------------------------------------------------------------------
def inicio_ventana(usuario=None):
    """Desde cuándo se cuentan los fallos de un RUT: los últimos minutos del bloqueo, o desde su último ingreso
    exitoso."""
    desde = timezone.now() - timedelta(minutes=settings.LOGIN_MINUTOS_BLOQUEO)
    if usuario is not None and usuario.last_login and usuario.last_login > desde:
        desde = usuario.last_login
    return desde


def fallos_recientes(rut, ip, usuario=None):
    """Fallos de ese RUT desde esa IP (ip=None: equipos sin IP reconocible, que se cuentan juntos)."""
    return Auditoria.objects.filter(evento='LOGIN_FALLIDO', id_entidad=rut, ip=ip,
                                    fecha__gt=inicio_ventana(usuario)).order_by('fecha')


def fallos_de_la_ip(ip):
    """Fallos desde esa IP con cualquier RUT, en los últimos minutos del bloqueo."""
    desde = timezone.now() - timedelta(minutes=settings.LOGIN_MINUTOS_BLOQUEO)
    return Auditoria.objects.filter(evento='LOGIN_FALLIDO', ip=ip, fecha__gt=desde).order_by('fecha')


def minutos_restantes(fallos, maximo):
    """0 si los fallos no alcanzan el máximo; si no, los minutos que faltan para que el más antiguo que cuenta venza."""
    cantidad = fallos.count()
    if cantidad < maximo:
        return 0
    libera = fallos[cantidad - maximo].fecha + timedelta(minutes=settings.LOGIN_MINUTOS_BLOQUEO)
    segundos = (libera - timezone.now()).total_seconds()
    return max(1, int(segundos // 60) + 1) if segundos > 0 else 0


def minutos_bloqueo_restantes(request, rut, usuario=None):
    """0 si ese RUT puede intentar desde la IP de esta petición; si no, los minutos que faltan para que se libere."""
    ip = ip_de(request)
    return max(minutos_restantes(fallos_recientes(rut, ip, usuario), settings.LOGIN_MAX_INTENTOS),
               minutos_restantes(fallos_de_la_ip(ip), settings.LOGIN_MAX_INTENTOS_IP))


def registrar_fallo(request, rut, motivo):
    registrar_auditoria(None, 'LOGIN_FALLIDO', 'Inicio de sesión', rut, '', motivo)  # la IP queda en su columna


def registrar_bloqueo(request, rut):
    registrar_auditoria(None, 'LOGIN_BLOQUEADO', 'Inicio de sesión', rut, '', "Intento con el RUT bloqueado")


# ---------------------------------------------------------------------------
# Segundo factor por correo
# ---------------------------------------------------------------------------
def resumen_codigo(usuario_id, codigo):
    return salted_hmac('sgr-mfa', f"{usuario_id}:{codigo}").hexdigest()


def correo_oculto(correo):
    """b***@gmail.com: el usuario reconoce su correo sin que la pantalla lo muestre completo."""
    nombre, _, dominio = correo.partition('@')
    return f"{nombre[:1]}***@{dominio}" if dominio else correo


def enviar_codigo(request, usuario):
    """Genera el código, lo envía y deja la verificación pendiente en la sesión. Devuelve False si el correo falla."""
    codigo = f"{secrets.randbelow(1000000):06d}"
    minutos = settings.MFA_MINUTOS_VIGENCIA
    try:
        send_mail(
            'SGR: código de verificación',
            f"Su código para ingresar al SGR es: {codigo}\n\nVence en {minutos} minutos. "
            f"Si usted no intentó ingresar, cambie su contraseña y avise al Administrador.",
            None, [usuario.email])
    except Exception:
        return False
    request.session[CLAVE_SESION] = {
        'usuario_id': usuario.pk,
        'resumen': resumen_codigo(usuario.pk, codigo),
        'vence': time.time() + minutos * 60,
        'intentos': 0,
    }
    return True


def pendiente(request):
    return request.session.get(CLAVE_SESION)


def descartar(request):
    request.session.pop(CLAVE_SESION, None)


def revisar_codigo(request, codigo):
    """'ok', 'incorrecto', 'vencido' o 'agotado' (demasiados intentos con el mismo código)."""
    datos = pendiente(request)
    if not datos or time.time() > datos['vence']:
        return 'vencido'
    datos['intentos'] += 1
    request.session[CLAVE_SESION] = datos
    if constant_time_compare(resumen_codigo(datos['usuario_id'], codigo.strip()), datos['resumen']):
        return 'ok'
    if datos['intentos'] >= settings.MFA_MAX_INTENTOS:
        return 'agotado'
    return 'incorrecto'


def generar_clave_temporal(largo=12):
    """Contraseña temporal aleatoria (módulo secrets) que cumple ContrasenaSeguraValidator: al menos una mayúscula,
    una minúscula, un número y un símbolo. Se excluyen caracteres que se confunden al dictarla (O/0, l/1, I)."""
    import secrets
    grupos = ['ABCDEFGHJKLMNPQRSTUVWXYZ', 'abcdefghijkmnpqrstuvwxyz', '23456789', '#$%&*+?!@']
    clave = [secrets.choice(grupo) for grupo in grupos]
    todos = ''.join(grupos)
    clave += [secrets.choice(todos) for _ in range(largo - len(clave))]
    secrets.SystemRandom().shuffle(clave)
    return ''.join(clave)
