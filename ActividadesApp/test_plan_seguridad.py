"""Plan de Pruebas de Seguridad (OWASP Top 10:2025): casos automatizables CP-SEG-006 a CP-SEG-018.
Se ejecutan con: python manage.py test ActividadesApp.test_plan_seguridad

Los casos que dependen del servidor desplegado o de herramientas externas (CP-SEG-008 check --deploy y ZAP,
CP-SEG-009 pip-audit, CP-SEG-010 consulta a MySQL, CP-SEG-013 bloqueo, CP-SEG-015 correo y CP-SEG-017
auditoría) se ejecutan de forma manual según el plan; el bloqueo por intentos y la recuperación de contraseña
ya tienen pruebas automatizadas en UsuarioApp (test_seguridad.py y tests.py)."""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse

from ActividadesApp.models import Actividad, Evidencia
from ActividadesApp.tests import BaseActividades, foto
from AuditoriaApp.models import Auditoria
from UsuarioApp.models import Usuario
from UsuarioApp.tests import CLAVE


@override_settings(MEDIA_ROOT='/tmp/sgr_test_media')
class PlanSeguridadTest(BaseActividades):

    # ------------------------------------------------------------------ A01: control de acceso roto
    def test_cp_seg_006_foto_de_evidencia_sin_sesion(self):
        """Una fotografía de evidencia no se entrega sin sesión ni a otra delegación; sí a quien la puede ver."""
        self.entrar('55555555-5')
        self.registrar(imagen=foto())
        url = '/media/' + Evidencia.objects.get().imagen.name
        self.assertEqual(self.client.get(url).status_code, 200)  # el propio funcionario la ve

        self.client.logout()
        sin_sesion = self.client.get(url)
        self.assertEqual(sin_sesion.status_code, 302)  # no entrega la imagen: redirige
        self.assertNotEqual(sin_sesion.get('Content-Type', ''), 'image/png')

        self.entrar('88888888-8')  # Funcionario de Rural
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_cp_seg_007_escalamiento_de_privilegios_por_url(self):
        """Un Funcionario no entra a la edición de actividades (solo Admin) escribiendo la URL."""
        actividad = self.crear()
        self.entrar('55555555-5')
        respuesta = self.client.get(reverse('actividades:actividad_editar', args=[actividad.pk]))
        self.assertRedirects(respuesta, reverse('actividades:mi_gestion'))
        self.assertTrue(Auditoria.objects.filter(evento='ACCESO_DENEGADO', usuario=self.func).exists())

    # ------------------------------------------------------------------ A05: inyección
    def test_cp_seg_011_inyeccion_sql_en_buscadores(self):
        """Un texto con sintaxis SQL se trata como dato: no hay error ni se devuelven todos los registros."""
        actividad = self.crear('EN_TUBO')
        self.entrar('11111111-1')
        ataque = "' OR '1'='1"
        respuesta = self.client.get(reverse('actividades:tubo_trabajo'), {'responsable': ataque, 'estado': 'TODOS'})
        self.assertEqual(respuesta.status_code, 200)
        # Ningún funcionario se llama así: la actividad no aparece (si se ejecutara como SQL, aparecerían todas)
        self.assertNotContains(respuesta, f'>{actividad.folio()}<')
        self.assertContains(self.client.get(reverse('actividades:tubo_trabajo'), {'estado': 'TODOS'}),
                            f'>{actividad.folio()}<')  # control: sin el filtro, la actividad sí aparece
        self.assertEqual(self.client.get(reverse('actividades:gestion_social'), {'q': ataque}).status_code, 200)

    def test_cp_seg_011_codigo_en_formularios_se_muestra_como_texto(self):
        """Un <script> guardado en la descripción se muestra escapado y no se ejecuta."""
        self.entrar('55555555-5')
        self.registrar(solicitud_problema='<script>alert(1)</script>')
        actividad = Actividad.objects.get()
        respuesta = self.client.get(reverse('actividades:actividad_detalle', args=[actividad.pk]))
        self.assertContains(respuesta, '&lt;script&gt;alert(1)&lt;/script&gt;')
        self.assertNotContains(respuesta, '<script>alert(1)</script>')

    # ------------------------------------------------------------------ A06: diseño inseguro
    def test_cp_seg_012_archivo_falsificado_como_imagen(self):
        """Un PDF renombrado como .jpg no pasa la validación de imagen y no se guarda."""
        actividad = self.crear()
        self.entrar('55555555-5')
        falso = SimpleUploadedFile('evidencia.jpg', b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\n', content_type='image/jpeg')
        self.agregar_evidencia(actividad, comentario='Visita', imagen=falso)
        self.assertEqual(Evidencia.objects.count(), 0)
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'PROGRAMADA')

    # ------------------------------------------------------------------ A07: fallas de autenticación
    @override_settings(CONTRASENA_TEMPORAL=True)
    def test_cp_seg_014_contrasenas_debiles_rechazadas(self):
        """En el cambio obligatorio de la contraseña temporal, las claves débiles se rechazan."""
        Usuario.objects.filter(pk=self.func.pk).update(debe_cambiar_clave=True)
        self.entrar('55555555-5')
        url = reverse('users:cambiar_clave')
        for debil in ['12345678', 'password', 'Serena2026']:
            respuesta = self.client.post(url, {'new_password1': debil, 'new_password2': debil})
            self.assertEqual(respuesta.status_code, 200, debil)  # vuelve al formulario con errores
            self.assertTrue(respuesta.context['form'].errors, debil)
        self.func.refresh_from_db()
        self.assertTrue(self.func.check_password(CLAVE))  # la contraseña no cambió
        self.assertTrue(self.func.debe_cambiar_clave)

    # ------------------------------------------------------------------ A08: integridad de datos
    def test_cp_seg_016_formulario_sin_token_csrf(self):
        """Un POST que no viene de un formulario del SGR (sin token CSRF) se rechaza con 403."""
        cliente = Client(enforce_csrf_checks=True)
        respuesta = cliente.post(reverse('users:login'), {'username': '11111111-1', 'password': CLAVE})
        self.assertEqual(respuesta.status_code, 403)
        self.assertNotIn('_auth_user_id', cliente.session)

    # ------------------------------------------------------------------ A10: condiciones excepcionales
    @override_settings(DEBUG=False)
    def test_cp_seg_018_error_sin_informacion_interna(self):
        """Un registro inexistente responde 404 con la página propia, sin rutas ni trazas."""
        self.entrar('11111111-1')
        respuesta = self.client.get(reverse('actividades:actividad_detalle', args=[999999]))
        self.assertEqual(respuesta.status_code, 404)
        self.assertTemplateUsed(respuesta, '404.html')
        contenido = respuesta.content.decode()
        for interno in ['Traceback', 'urlpatterns', 'URLconf', 'settings.py', 'DEBUG']:
            self.assertNotIn(interno, contenido)
