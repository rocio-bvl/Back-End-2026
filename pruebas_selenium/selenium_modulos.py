"""Pruebas de sistema con Selenium del resto de los módulos del SGR: actividades (edición, bitácora, fechas, Tubo,
puntaje, Hitos), Gestión Social, Organizaciones, Administración (usuarios, delegaciones, periodos, ponderaciones,
metas), Seguimiento (Semáforo, ausencias, Resumen, atrasos, exportación), Felicitaciones y Reclamos, cuenta de usuario
y Auditoría. Se ejecutan junto con selenium_sgr.py:
    python manage.py test pruebas_selenium --pattern="selenium_*.py"
"""
import time
from datetime import timedelta

from django.core import mail
from django.test import override_settings
from django.urls import reverse
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC

from ActividadesApp.models import (Actividad, AtencionSocial, ComentarioActividad, Evidencia, Organizacion, Validacion)
from AuditoriaApp.models import Auditoria
from IndicadoresApp.models import (AjusteDesempeno, Ausencia, Felicitacion, MetaDesempeno, Periodo, Ponderacion,
                                   Reclamo)
from pruebas_selenium.base import PruebaSelenium, caso
from UsuarioApp.models import Catalogo, Delegacion, Usuario


class ActividadesAvanzadoTest(PruebaSelenium):
    """Lo que se hace sobre una actividad ya registrada."""

    def validada(self, usuario=None):
        actividad = self.base.crear(dias=0, usuario=usuario)
        evidencia = Evidencia.objects.create(actividad=actividad, comentario='Hecho', version=1)
        Validacion.objects.create(evidencia=evidencia, decision='APROBAR', verificador=self.base.delegado,
                                  otorga_puntaje=True)
        evidencia.estado_revision = 'APROBADA'
        evidencia.save()
        actividad.sincronizar_estado()
        return actividad

    @caso('CP-SEL-023', 'Administrador modifica una actividad', 'Funcional')
    def test_cp_sel_023_admin_modifica(self):
        actividad = self.base.crear(dias=3)
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('actividades:actividad_editar', args=[actividad.pk]))
        self.esperar(EC.presence_of_element_located((By.ID, 'id_solicitud_problema')))
        self.escribir('id_solicitud_problema', 'Coordinación con empresa de alumbrado')
        self.valor('id_rut_solicitante', self.solicitante.rut)
        self.valor('id_nombre_solicitante', self.solicitante.nombre)
        self.valor('id_telefono_solicitante', self.solicitante.telefono)
        self.clic_boton('Guardar cambios')
        self.esperar_texto('Actividad actualizada correctamente')
        actividad.refresh_from_db()
        self.assertEqual(actividad.solicitud_problema, 'Coordinación con empresa de alumbrado')

    @caso('CP-SEL-024', 'Administrador elimina una actividad pendiente (con confirmación)', 'Funcional')
    def test_cp_sel_024_admin_elimina(self):
        actividad = self.base.crear(estado='EN_TUBO')
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('actividades:tubo_trabajo'))
        self.esperar_texto(actividad.folio())
        self.enviar(f'form[action$="/{actividad.pk}/eliminar/"]', confirmar=True)
        self.esperar_texto('Actividad eliminada correctamente')
        self.assertFalse(Actividad.objects.filter(pk=actividad.pk).exists())

    @caso('CP-SEL-025', 'Funcionario agrega una actualización a la bitácora', 'Funcional')
    def test_cp_sel_025_bitacora(self):
        actividad = self.base.crear(dias=3)
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_detalle', args=[actividad.pk]))
        self.llenar({'texto': 'Se coordinó la visita con la junta de vecinos'},
                    dentro='form[action$="/comentar/"]')
        self.enviar('form[action$="/comentar/"]')
        self.esperar_texto('Actualización agregada a la bitácora')
        self.esperar_texto('Se coordinó la visita con la junta de vecinos')
        self.assertTrue(ComentarioActividad.objects.filter(actividad=actividad).exists())

    @caso('CP-SEL-026', 'Funcionario cambia la fecha de realización de un compromiso', 'Funcional')
    def test_cp_sel_026_cambiar_fecha(self):
        actividad = self.base.crear(dias=3)
        nueva = self.base.hoy + timedelta(days=7)
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_detalle', args=[actividad.pk]))
        self.llenar({'fecha_realizacion': nueva.isoformat()}, dentro='form[action$="/fecha/"]')
        self.enviar('form[action$="/fecha/"]')
        self.esperar_texto(f'{nueva:%d/%m/%Y}')
        actividad.refresh_from_db()
        self.assertEqual(actividad.fecha_realizacion, nueva)

    @caso('CP-SEL-027', 'Actualizar el seguimiento de una actividad del Tubo', 'Funcional')
    def test_cp_sel_027_seguimiento_tubo(self):
        actividad = self.base.crear(estado='EN_TUBO')
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_detalle', args=[actividad.pk]))
        formulario = 'form[action$="/estado-tubo/"]'
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, formulario)))
        opciones = self.navegador.find_elements(By.CSS_SELECTOR, f'{formulario} select option')
        nuevo = next(o.get_attribute('value') for o in opciones if o.get_attribute('value')
                     and o.get_attribute('value') != actividad.estado_tubo)
        self.llenar({'estado_tubo': nuevo, 'observacion': 'Empresa confirmó la visita'}, dentro=formulario)
        self.enviar(formulario)
        self.esperar_texto('seguimiento')
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado_tubo, nuevo)

    @caso('CP-SEL-028', 'Delegado cambia si una actividad validada suma puntaje', 'Funcional')
    def test_cp_sel_028_cambiar_puntaje(self):
        actividad = self.validada()
        self.entrar_y_esperar('33333333-3')
        self.ir(reverse('actividades:actividad_detalle', args=[actividad.pk]))
        self.enviar('form[action$="/puntaje/"]')
        self.esperar(lambda n: not Validacion.objects.get(evidencia__actividad=actividad).otorga_puntaje)
        self.assertFalse(Actividad.objects.get(pk=actividad.pk).otorga_puntaje())

    @caso('CP-SEL-029', 'Los compromisos aparecen en Hitos', 'Funcional')
    def test_cp_sel_029_hitos(self):
        actividad = self.base.crear(dias=4)
        self.entrar_y_esperar('33333333-3')
        self.ir(reverse('actividades:hitos'))
        self.esperar_texto(actividad.folio())


    @caso('CP-SEL-057', 'La descripción de la evidencia se habilita solo al elegir una fotografía', 'Funcional')
    def test_cp_sel_057_descripcion_requiere_foto(self):
        actividad = self.base.crear(dias=2)
        self.entrar_y_esperar('55555555-5')
        for ruta in (reverse('actividades:actividad_crear'), reverse('actividades:actividad_detalle', args=[actividad.pk])):
            self.ir(ruta)
            descripcion = self.esperar(EC.presence_of_element_located((By.ID, 'id_comentario')))
            self.assertFalse(descripcion.is_enabled())  # sin fotografía no se puede describir
            self.navegador.find_element(By.ID, 'id_imagen').send_keys(self.foto())
            self.esperar(lambda n: n.find_element(By.ID, 'id_comentario').is_enabled())
        self.escribir('id_comentario', 'Foto de la reunión con vecinos')
        self.clic_boton('Marcar como realizada')
        self.esperar_texto('espera la validación del Delegado')
        evidencia = Evidencia.objects.get(actividad=actividad)
        self.assertTrue(evidencia.imagen)
        self.assertEqual(evidencia.comentario, 'Foto de la reunión con vecinos')


class GestionSocialTest(PruebaSelenium):
    """Registro de Atenciones (solicitudes sociales) y Organizaciones."""

    def setUp(self):
        super().setUp()
        self.tipo = Catalogo.objects.create(tipo='TIPO_ATENCION', nombre='Ayuda social', estado='ACTIVO')

    def atencion(self):
        return AtencionSocial.objects.create(usuario=self.base.func, solicitante=self.solicitante,
                                             tipo_atencion=self.tipo, detalle_solicitud='Solicita ayuda con techumbre')

    @caso('CP-SEL-030', 'Funcionario registra una atención social', 'Funcional')
    def test_cp_sel_030_registrar_atencion(self):
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:atencion_crear'))
        self.esperar(EC.presence_of_element_located((By.ID, 'id_detalle_solicitud')))
        self.llenar({'tipo_atencion': str(self.tipo.pk), 'detalle_solicitud': 'Solicita poda de árbol frente a su casa',
                     'rut_solicitante': self.solicitante.rut, 'nombre_solicitante': self.solicitante.nombre,
                     'telefono_solicitante': self.solicitante.telefono}, dentro='main form[method="post"]')
        self.enviar('main form[method="post"]')
        self.esperar(lambda n: AtencionSocial.objects.exists())
        atencion = AtencionSocial.objects.get()
        self.assertEqual((atencion.usuario, atencion.solicitante), (self.base.func, self.solicitante))

    @caso('CP-SEL-031', 'Funcionario modifica una atención social', 'Funcional')
    def test_cp_sel_031_modificar_atencion(self):
        atencion = self.atencion()
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:atencion_editar', args=[atencion.pk]))
        self.esperar(EC.presence_of_element_located((By.ID, 'id_detalle_solicitud')))
        self.llenar({'detalle_solicitud': 'Solicita ayuda con techumbre y canaletas'}, dentro='main form[method="post"]')
        self.enviar('main form[method="post"]')
        self.esperar(lambda n: AtencionSocial.objects.get(pk=atencion.pk).detalle_solicitud.endswith('canaletas'))

    @caso('CP-SEL-032', 'Delegado vincula una actividad a una atención social', 'Funcional')
    def test_cp_sel_032_vincular(self):
        atencion = self.atencion()
        actividad = self.base.crear(dias=2)
        self.entrar_y_esperar('33333333-3')
        # Busca la actividad por su folio en "Vincular actividad existente" y presiona Vincular
        self.ir(reverse('actividades:atencion_detalle', args=[atencion.pk]) + f'?q={actividad.folio()}#vincular')
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, 'form[action$="/vincular/"]')))
        self.enviar('form[action$="/vincular/"]')
        self.esperar_texto(f'Actividad {actividad.folio()} vinculada')
        actividad.refresh_from_db()
        self.assertEqual(actividad.solicitud, atencion)

    @caso('CP-SEL-033', 'Administrador elimina una atención social (con confirmación)', 'Funcional')
    def test_cp_sel_033_eliminar_atencion(self):
        atencion = self.atencion()
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('actividades:atencion_detalle', args=[atencion.pk]))
        self.enviar('form[action$="/eliminar/"]', confirmar=True)
        self.esperar(lambda n: not AtencionSocial.objects.filter(pk=atencion.pk).exists())

    def organizacion(self):
        return Organizacion.objects.create(nombre='Junta de Vecinos Los Pinos', delegacion=self.datos['delegacion'],
                                           numero_registro_pj='123', fecha_inscripcion=self.base.hoy)

    @caso('CP-SEL-034', 'Administrador modifica una organización', 'Funcional')
    def test_cp_sel_034_modificar_organizacion(self):
        organizacion = self.organizacion()
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('actividades:organizacion_editar', args=[organizacion.pk]))
        self.esperar(EC.presence_of_element_located((By.NAME, 'nombre')))
        self.llenar({'domicilio_legal': 'Calle Los Pinos 123'}, dentro='main form[method="post"]')
        self.enviar('main form[method="post"]')
        self.esperar(lambda n: Organizacion.objects.get(pk=organizacion.pk).domicilio_legal == 'Calle Los Pinos 123')

    @caso('CP-SEL-035', 'Administrador desactiva una organización (con confirmación)', 'Funcional')
    def test_cp_sel_035_desactivar_organizacion(self):
        organizacion = self.organizacion()
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('actividades:organizaciones'))
        self.esperar_texto('Junta de Vecinos Los Pinos')
        self.enviar(f'form[action$="/organizaciones/{organizacion.pk}/estado/"]', confirmar=True)
        self.esperar(lambda n: Organizacion.objects.get(pk=organizacion.pk).estado == 'INACTIVO')


class AdministracionTest(PruebaSelenium):
    """Pantalla de Administración: usuarios, delegaciones, periodos, ponderaciones y metas."""

    @caso('CP-SEL-036', 'Administrador crea un usuario con contraseña temporal', 'Funcional')
    @override_settings(CONTRASENA_TEMPORAL=True)
    def test_cp_sel_036_crear_usuario(self):
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('users:administracion') + '?pestana=usuarios')
        formulario = 'form[action$="/usuarios/crear/"]'
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, formulario)))
        self.llenar({'rut': '19876543-0', 'email': 'nueva.funcionaria@laserena.cl', 'first_name': 'María',
                     'last_name': 'González', 'rol': 'Funcionario', 'delegacion': self.datos['delegacion'].nombre},
                    dentro=formulario)
        self.enviar(formulario)
        self.esperar(lambda n: Usuario.objects.filter(username='19876543-0').exists())
        nuevo = Usuario.objects.get(username='19876543-0')
        self.assertEqual(nuevo.rol(), 'Funcionario')
        self.assertTrue(nuevo.debe_cambiar_clave)
        self.esperar_texto('Contraseña temporal')

    @caso('CP-SEL-037', 'Usuario nuevo debe cambiar la contraseña temporal en su primer ingreso', 'Seguridad')
    def test_cp_sel_037_cambio_clave_temporal(self):
        with override_settings(CONTRASENA_TEMPORAL=True):
            self.base.func.debe_cambiar_clave = True
            self.base.func.save()
            self.entrar('55555555-5')
            self.esperar(EC.url_contains('/cambiar-clave/'))
            self.ir(reverse('actividades:mi_gestion'))  # intenta saltarse el cambio
            self.esperar(EC.url_contains('/cambiar-clave/'))
            self.llenar({'new_password1': 'NuevaClave2026!', 'new_password2': 'NuevaClave2026!'}, dentro='form[novalidate]')
            self.enviar('form[novalidate]')
            self.esperar(lambda n: not Usuario.objects.get(pk=self.base.func.pk).debe_cambiar_clave)

    @caso('CP-SEL-038', 'Administrador modifica los datos de un usuario', 'Funcional')
    def test_cp_sel_038_modificar_usuario(self):
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('users:usuario_editar', args=[self.base.func.pk]))
        self.esperar(EC.presence_of_element_located((By.NAME, 'telefono')))
        self.llenar({'telefono': '987654321'}, dentro='main form[method="post"]')
        self.enviar('main form[method="post"]')
        self.esperar(lambda n: '987654321' in (Usuario.objects.get(pk=self.base.func.pk).telefono or '').replace(' ', ''))

    @caso('CP-SEL-039', 'Usuario desactivado no puede iniciar sesión', 'Seguridad')
    def test_cp_sel_039_desactivar_usuario(self):
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('users:administracion') + '?pestana=usuarios')
        self.enviar(f'form[action$="/usuarios/{self.base.func.pk}/estado/"]')
        self.esperar(lambda n: not Usuario.objects.get(pk=self.base.func.pk).is_active)
        self.entrar('55555555-5')
        self.esperar_texto('Rut o contraseña incorrectos')

    @caso('CP-SEL-040', 'Administrador crea una delegación', 'Funcional')
    def test_cp_sel_040_crear_delegacion(self):
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('users:delegacion_crear'))
        self.esperar(EC.presence_of_element_located((By.ID, 'id_nombre_visible')))
        self.escribir('id_nombre_visible', 'Delegación Antena')
        self.enviar('main form[method="post"]')
        self.esperar(lambda n: Delegacion.objects.filter(nombre_visible='Delegación Antena').exists())

    @caso('CP-SEL-041', 'Coordinador crea un periodo de medición', 'Funcional')
    def test_cp_sel_041_crear_periodo(self):
        actual = self.datos['periodo']
        inicio = actual.fecha_termino + timedelta(days=1)
        self.entrar_y_esperar('22222222-2')
        self.ir(reverse('users:administracion') + '?pestana=periodos')
        formulario = 'form[action$="/periodos/nuevo/"]'
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, formulario)))
        self.llenar({'nombre': 'Periodo siguiente', 'fecha_inicio': inicio.isoformat(),
                     'fecha_termino': (inicio + timedelta(days=89)).isoformat(), 'dias_computables': '60',
                     'umbral_verde': '90', 'umbral_ambar': '70', 'umbral_colectivo': '80',
                     'tope_cumplimiento': '120', 'puntos_felicitacion': '1'}, dentro=formulario)
        self.enviar(formulario)
        self.esperar(lambda n: Periodo.objects.filter(nombre='Periodo siguiente').exists())

    @caso('CP-SEL-042', 'Coordinador agrega la ponderación de un ítem a un cargo', 'Funcional')
    def test_cp_sel_042_ponderacion(self):
        Ponderacion.objects.filter(item_id=1).update(ponderador=60)
        self.entrar_y_esperar('22222222-2')
        self.ir(reverse('users:administracion') + '?pestana=metas')
        formulario = 'form[action$="/ponderaciones/guardar/"]'
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, formulario)))
        self.llenar({'cargo': str(self.datos['cargo'].pk), 'item': '2', 'ponderador': '40'}, dentro=formulario)
        self.enviar(formulario)
        self.esperar(lambda n: Ponderacion.objects.filter(cargo=self.datos['cargo'], item_id=2, ponderador=40).exists())

    @caso('CP-SEL-043', 'Administrador elimina una meta (con confirmación)', 'Funcional')
    def test_cp_sel_043_eliminar_meta(self):
        meta = MetaDesempeno.objects.get()
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('users:administracion') + '?pestana=metas')
        self.enviar(f'form[action$="/metas/{meta.pk}/eliminar/"]', confirmar=True)
        self.esperar(lambda n: not MetaDesempeno.objects.filter(pk=meta.pk).exists())


class SeguimientoTest(PruebaSelenium):
    """Semáforo, ausencias, Resumen de delegación, atrasos de validación, exportación y Felicitaciones y Reclamos."""

    def persona(self, usuario):
        return f"{usuario.get_full_name()} · {usuario.username}"

    @caso('CP-SEL-044', 'Delegado registra una ausencia de un funcionario', 'Funcional')
    def test_cp_sel_044_ausencia(self):
        self.entrar_y_esperar('33333333-3')
        self.ir(reverse('indicadores:semaforo'))
        formulario = 'form[action$="/ausencias/nueva/"]'
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, formulario)))
        self.llenar({'persona': self.base.func.username, 'tipo': 'VACACIONES',
                     'desde': self.base.hoy.isoformat(), 'hasta': (self.base.hoy + timedelta(days=4)).isoformat()},
                    dentro=formulario)
        self.enviar(formulario)
        self.esperar(lambda n: Ausencia.objects.filter(usuario=self.base.func).exists())

    @caso('CP-SEL-045', 'Resumen de delegación muestra las comisiones del equipo', 'Funcional')
    def test_cp_sel_045_resumen(self):
        self.entrar_y_esperar('33333333-3')
        self.ir(reverse('indicadores:resumen_delegacion'))
        self.esperar_texto(self.datos['item'].nombre)

    @caso('CP-SEL-046', 'Atrasos de validación por delegación', 'Funcional')
    def test_cp_sel_046_atrasos(self):
        actividad = self.base.crear(dias=0)
        Evidencia.objects.create(actividad=actividad, comentario='Hecho', version=1)
        actividad.sincronizar_estado()
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('indicadores:atrasos_validacion'))
        self.esperar_texto(str(self.datos['delegacion']))

    @caso('CP-SEL-047', 'Exportar el Semáforo a CSV', 'Funcional')
    def test_cp_sel_047_exportar(self):
        import urllib.request
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('indicadores:semaforo'))
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, f'a[href*="{reverse("indicadores:semaforo_exportar")}"]')))
        sesion = self.navegador.get_cookie('sessionid')['value']
        peticion = urllib.request.Request(self.live_server_url + reverse('indicadores:semaforo_exportar'),
                                          headers={'Cookie': f'sessionid={sesion}'})
        with urllib.request.urlopen(peticion) as respuesta:
            contenido = respuesta.read().decode('utf-8-sig')
            self.assertIn('csv', respuesta.headers['Content-Type'])
        self.assertIn(self.base.func.get_full_name(), contenido)
        self.assertTrue(Auditoria.objects.filter(usuario=self.base.admin).exists())

    @caso('CP-SEL-048', 'Delegado registra una felicitación y suma puntos', 'Funcional')
    def test_cp_sel_048_felicitacion(self):
        self.entrar_y_esperar('33333333-3')
        self.ir(reverse('indicadores:felicitaciones_reclamos'))
        formulario = 'form[action$="/felicitaciones/nueva/"]'
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, formulario)))
        self.llenar({'felicitacion-persona': self.base.func.username, 'felicitacion-fecha': self.base.hoy.isoformat(),
                     'felicitacion-motivo': 'Destacada atención a vecinos'}, dentro=formulario)
        self.enviar(formulario)
        self.esperar(lambda n: Felicitacion.objects.filter(funcionario=self.base.func).exists())
        self.assertTrue(AjusteDesempeno.objects.filter(usuario=self.base.func).exists())

    @caso('CP-SEL-049', 'Delegado registra un reclamo y el Administrador lo responde', 'Funcional')
    def test_cp_sel_049_reclamo(self):
        self.entrar_y_esperar('33333333-3')
        self.ir(reverse('indicadores:felicitaciones_reclamos'))
        formulario = 'form[action$="/reclamos/nuevo/"]'
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, formulario)))
        self.llenar({'reclamo-persona': self.base.func.username, 'reclamo-fecha': self.base.hoy.isoformat(),
                     'reclamo-motivo': 'Vecino reclama demora en la respuesta'}, dentro=formulario)
        self.enviar(formulario)
        self.esperar(lambda n: Reclamo.objects.filter(funcionario=self.base.func).exists())
        reclamo = Reclamo.objects.get()
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('indicadores:felicitaciones_reclamos'))
        respuesta = f'form[action$="/reclamos/{reclamo.pk}/responder/"]'
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, respuesta)))
        self.llenar({'respuesta': 'Se contactó al vecino y se reprogramó la visita'}, dentro=respuesta)
        self.enviar(respuesta)
        self.esperar(lambda n: (Reclamo.objects.get(pk=reclamo.pk).respuesta or '') != '')

    @caso('CP-SEL-050', 'Tablero de indicadores del Administrador', 'Funcional')
    def test_cp_sel_050_tablero(self):
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('indicadores:dashboard'))
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, 'main')))
        self.assertNotIn('No tienes permisos', self.texto_pantalla())


class CuentaYAuditoriaTest(PruebaSelenium):
    """Perfil, recuperación de contraseña, Auditoría y permisos de los demás perfiles."""

    @caso('CP-SEL-051', 'Usuario actualiza su teléfono en su perfil', 'Funcional')
    def test_cp_sel_051_perfil(self):
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('users:perfil_editar'))
        self.esperar(EC.presence_of_element_located((By.NAME, 'telefono')))
        self.llenar({'telefono': '911112222'}, dentro='main form[method="post"]')
        self.enviar('main form[method="post"]')
        self.esperar(lambda n: '911112222' in (Usuario.objects.get(pk=self.base.func.pk).telefono or '').replace(' ', ''))

    @caso('CP-SEL-052', 'Recuperar contraseña envía el correo con el enlace', 'Funcional')
    def test_cp_sel_052_recuperar(self):
        self.ir(reverse('users:recuperar'))
        self.esperar(EC.presence_of_element_located((By.NAME, 'email')))
        self.llenar({'email': self.base.func.email}, dentro='form[method="post"]')
        self.enviar('form[method="post"]')
        self.esperar(EC.url_contains('/recuperar/enviado/'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('/usuarios/recuperar/', mail.outbox[0].body)

    @caso('CP-SEL-053', 'Administrador consulta la Auditoría', 'Funcional')
    def test_cp_sel_053_auditoria(self):
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_crear'))
        self.completar_actividad('Poda solicitada por vecinos', fecha=self.base.hoy + timedelta(days=2))
        self.clic_boton('Programar actividad')
        self.esperar_texto('programada para el')
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('auditoria:logs'))
        self.esperar_texto('Creación')
        self.esperar_texto('Actividad')

    @caso('CP-SEL-054', 'Coordinador no puede registrar actividades', 'Seguridad')
    def test_cp_sel_054_coordinador_sin_registro(self):
        self.entrar_y_esperar('22222222-2')
        self.ir(reverse('actividades:actividad_crear'))
        self.esperar_texto('No tienes permisos para acceder')

    @caso('CP-SEL-055', 'Funcionario no puede abrir la Auditoría ni Verificación', 'Seguridad')
    def test_cp_sel_055_funcionario_sin_auditoria(self):
        self.entrar_y_esperar('55555555-5')
        for ruta in (reverse('auditoria:logs'), reverse('actividades:verificacion')):
            self.ir(ruta)
            self.esperar_texto('No tienes permisos para acceder')

    @caso('CP-SEL-056', 'Delegado no puede validar evidencias de otra delegación', 'Seguridad')
    def test_cp_sel_056_delegado_otra_delegacion(self):
        ajena = self.base.crear(dias=0, usuario=self.base.otro, territorio=self.base.territorio_rural)
        evidencia = Evidencia.objects.create(actividad=ajena, comentario='Hecho', version=1)
        ajena.sincronizar_estado()
        self.entrar_y_esperar('33333333-3')
        self.ir(reverse('actividades:verificacion'))
        self.esperar_texto('Verificación de Evidencias')
        self.assertNotIn(ajena.folio(), self.texto_pantalla())
        self.ir(reverse('actividades:verificacion') + f'?evidencia_id={evidencia.pk}')
        self.assertEqual(self.navegador.find_elements(By.CSS_SELECTOR, 'button[name="decision"]'), [])
