"""Prepara (o retira) las cuentas y los datos FICTICIOS para grabar el video de demostración en el servidor.

Todo queda en una delegación aparte, "Demostración", con un cargo propio: así ninguna pantalla mezcla
estos datos con los de los funcionarios reales (el ranking es por cargo y los tableros se filtran por delegación).

Uso (en el servidor):
    python manage.py preparar_demo --correo nombre@gmail.com     crea o actualiza; pide la contraseña dos veces
    python manage.py preparar_demo --limpiar                     desactiva las cuentas y la delegación al terminar

--correo: si el inicio de sesión pide un código por correo (MFA_ACTIVO=True), los códigos de las cuentas de
demostración llegan a ese correo con un alias (nombre+demo1@gmail.com, nombre+demo2@...). Gmail y Outlook entregan
esos alias en la misma bandeja.

Lo que no se puede deshacer: la auditoría guarda que estas cuentas existieron y lo que hicieron (no se edita por
diseño), y las actividades ficticias quedan en la base, de una delegación y un cargo desactivados.
"""
import getpass
import os
import random
from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from ActividadesApp.models import Actividad, Solicitante, Territorio
from IndicadoresApp.models import MetaDesempeno, Ponderacion, periodo_vigente
from UsuarioApp.models import Cargo, Catalogo, Delegacion, Rol, Usuario, UsuarioRol

DELEGACION = 'DEMO'
CARGO = 'DEMO'
# RUT ficticios (dígito verificador válido), fuera del rango de RUT asignados a personas
FUNCIONARIA = '31000001-9'
DELEGADO = '31000002-7'
OTROS = [('31000004-3', 'Pedro', 1.08), ('31000005-1', 'Ana', 0.70), ('31000006-K', 'Luis', 0.35)]
SOLICITANTE = ('31000100-7', 'Vecina Demostración', '+56 9 1111 2222')
CUENTAS = [  # rut, nombre, rol, alias de correo
    (FUNCIONARIA, 'Camila', 'Funcionario', 'demo1'),
    (DELEGADO, 'Patricia', 'Delegado', 'demo2'),
]
# Avance que ya tiene la funcionaria del video antes de grabar (proporción de lo esperado a la fecha)
AVANCE_FUNCIONARIA = 0.80
# Meta del trimestre del cargo de demostración por ítem (los dos primeros ítems de gestión activos): (meta, ponderador)
METAS = [(30, 60), (20, 40)]


def correo_alias(base, alias):
    if not base:
        return f'{alias}@demostracion.invalid'  # dominio reservado: no existe, ningún correo llega a nadie
    usuario, dominio = base.split('@', 1)
    return f'{usuario}+{alias}@{dominio}'


class Command(BaseCommand):
    help = 'Crea o retira las cuentas y datos ficticios del video de demostración (delegación aparte).'

    def add_arguments(self, parser):
        parser.add_argument('--correo', default='', help='Correo base para los códigos de verificación (alias +demoN)')
        parser.add_argument('--limpiar', action='store_true', help='Desactiva las cuentas, la delegación y el cargo')

    def handle(self, *args, **opciones):
        if opciones['limpiar']:
            return self.limpiar()
        periodo = periodo_vigente()
        if periodo is None:
            raise CommandError('No hay un periodo vigente: sin él no hay metas que mostrar.')
        clave = os.getenv('DEMO_CLAVE') or self.pedir_clave()
        with transaction.atomic():
            self.crear(periodo, clave, opciones['correo'])

    def pedir_clave(self):
        clave = getpass.getpass('Contraseña para las 2 cuentas de demostración: ')
        if len(clave) < 10 or clave != getpass.getpass('Repítala: '):
            raise CommandError('Las contraseñas no coinciden o tienen menos de 10 caracteres.')
        return clave

    def crear(self, periodo, clave, correo_base):
        delegacion, _ = Delegacion.objects.update_or_create(
            nombre=DELEGACION, defaults={'nombre_visible': 'Demostración', 'ambito': 'Urbano',
                                         'estado': 'ACTIVO'})
        territorio, _ = Territorio.objects.update_or_create(
            nombre='Sector Demostración', delegacion=delegacion, defaults={'estado': 'ACTIVO'})
        cargo, _ = Cargo.objects.update_or_create(
            codigo=CARGO, defaults={'nombre': 'Funcionario de demostración', 'estado': 'ACTIVO'})
        items = list(Catalogo.objects.filter(tipo='ITEM_GESTION', estado='ACTIVO').order_by('id')[:len(METAS)])
        if len(items) < len(METAS):
            raise CommandError('Se necesitan al menos dos ítems de gestión activos.')
        for item, (meta, ponderador) in zip(items, METAS):
            Ponderacion.objects.update_or_create(cargo=cargo, item=item, periodo=periodo,
                                                 defaults={'ponderador': ponderador})
            existente = MetaDesempeno.objects.filter(cargo=cargo, item=item, periodo=periodo, delegacion=None,
                                                     usuario=None).first()
            if existente:
                existente.valor_objetivo = meta
                existente.save()
            else:
                MetaDesempeno.objects.create(cargo=cargo, item=item, periodo=periodo, valor_objetivo=meta)

        def cuenta(rut, nombre, rol, alias, con_cargo):
            usuario = Usuario.objects.filter(username=rut).first() or Usuario(username=rut)
            usuario.first_name, usuario.last_name = nombre, 'Demostración'
            usuario.email = correo_alias(correo_base, alias)
            usuario.delegacion = delegacion
            usuario.cargo = cargo if con_cargo else None
            usuario.territorio = territorio if con_cargo else None
            usuario.is_active, usuario.debe_cambiar_clave = True, False
            if clave:
                usuario.set_password(clave)
            usuario.save()
            UsuarioRol.objects.get_or_create(usuario=usuario, rol=Rol.objects.get(codigo=rol))
            usuario.sincronizar_grupo()
            return usuario

        principales = {rut: cuenta(rut, nombre, rol, alias, rol == 'Funcionario') for rut, nombre, rol, alias in CUENTAS}
        # Otros funcionarios de la delegación, sin contraseña utilizable: solo para que el semáforo tenga colores
        otros = []
        for rut, nombre, proporcion in OTROS:
            usuario = cuenta(rut, nombre, 'Funcionario', 'demo' + rut[7], True)
            usuario.set_unusable_password()
            usuario.save()
            otros.append((usuario, proporcion))

        # Conversación con el asistente: cada ensayo parte con el chat vacío
        from ChatbotApp.models import MensajeChat
        MensajeChat.objects.filter(usuario__username__in=[rut for rut, *_ in CUENTAS]).delete()

        Solicitante.objects.update_or_create(rut=SOLICITANTE[0], defaults={'nombre': SOLICITANTE[1],
                                                                            'telefono': SOLICITANTE[2]})

        # Avance previo (validado) de cada funcionario. Se rehace en cada ejecución: se quitan TODAS las actividades
        # de las cuentas de demostración (son ficticias), también las registradas al ensayar el video, con sus fotos.
        # Así cada ensayo parte igual y no se llega al máximo de actividades diarias
        hoy = timezone.localdate()
        esperado = periodo.porcentaje_transcurrido(hoy) / 100
        azar = random.Random(7)
        Actividad.objects.filter(usuario__cargo=cargo).delete()
        dias = max((hoy - periodo.fecha_inicio).days, 1)
        for usuario, proporcion in [(principales[FUNCIONARIA], AVANCE_FUNCIONARIA)] + otros:
            for item, (meta, _) in zip(items, METAS):
                for _ in range(int(meta * float(esperado) * proporcion)):
                    fecha = periodo.fecha_inicio + timedelta(days=azar.randint(0, dias - 1))
                    Actividad.objects.create(
                        solicitud_problema='[Ejemplo] Atención registrada para la demostración', item=item,
                        periodo=periodo, usuario=usuario, estado='VALIDADA', fecha_realizacion=fecha,
                        fecha=timezone.make_aware(datetime.combine(fecha, time(10, 0))), territorio=territorio)

        self.stdout.write(self.style.SUCCESS('Datos de demostración listos.'))
        for rut, nombre, rol, _ in CUENTAS:
            self.stdout.write(f'  {rol:<12} {nombre} Demostración  RUT {rut}  correo {principales[rut].email}')
        self.stdout.write(f'  Solicitante de ejemplo: {SOLICITANTE[1]}, RUT {SOLICITANTE[0]}')
        self.stdout.write('Al terminar de grabar: python manage.py preparar_demo --limpiar')

    def limpiar(self):
        with transaction.atomic():
            cuentas = Usuario.objects.filter(cargo__codigo=CARGO) | Usuario.objects.filter(
                username__in=[rut for rut, *_ in CUENTAS])
            total = cuentas.update(is_active=False)
            Delegacion.objects.filter(nombre=DELEGACION).update(estado='INACTIVO')
            Territorio.objects.filter(delegacion__nombre=DELEGACION).update(estado='INACTIVO')
            Cargo.objects.filter(codigo=CARGO).update(estado='INACTIVO')
        self.stdout.write(self.style.SUCCESS(
            f'{total} cuentas de demostración desactivadas; delegación, territorio y cargo de demostración '
            'inactivos. La auditoría y las actividades ficticias quedan en la base (no se borran).'))
