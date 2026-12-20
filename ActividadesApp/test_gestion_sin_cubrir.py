"""Plan de Pruebas: funciones que la medición de cobertura (coverage.py) mostró sin probar (CP-GES-001 a CP-GES-012).

Organizaciones (listado, edición, activar o desactivar, eliminar) y la eliminación de actividades y atenciones no
tenían pruebas de Django: solo algunas pantallas se recorrían con Selenium. Estas pruebas revisan, sobre todo, quién
puede hacer cada acción y que lo eliminado quede en la auditoría.
CP-GES-011 y 012: al eliminar una actividad, sus fotografías y documentos se borran también del servidor."""
import io
import os
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ActividadesApp.models import Actividad, AtencionSocial, Evidencia, Organizacion, Solicitante
from AuditoriaApp.models import Auditoria
from UsuarioApp.models import Catalogo, Delegacion
from UsuarioApp.tests import CLAVE, crear_datos_base, crear_usuario


class GestionSinCubrirTest(TestCase):
    def setUp(self):
        self.datos = crear_datos_base()
        self.compania = self.datos['delegacion']
        self.rural = Delegacion.objects.get(nombre='RURAL')
        self.admin = crear_usuario('11111111-1', 'Admin')
        self.coord = crear_usuario('22222222-2', 'Coordinador')
        self.delegado = crear_usuario('33333333-3', 'Delegado', self.compania)
        self.func = crear_usuario('55555555-5', 'Funcionario', self.compania, self.datos['cargo'])
        hoy = timezone.localdate()
        self.junta = Organizacion.objects.create(nombre='JJVV Villa Ejemplo', numero_registro_pj='100',
                                                 fecha_inscripcion=hoy, delegacion=self.compania)
        self.club = Organizacion.objects.create(nombre='Club Deportivo Rural', numero_registro_pj='200',
                                                fecha_inscripcion=hoy, delegacion=self.rural)

    def entrar(self, usuario):
        self.client.logout()
        self.client.login(username=usuario.username, password=CLAVE)

    def nombres_listados(self, **filtros):
        respuesta = self.client.get(reverse('actividades:organizaciones'), filtros)
        return [o.nombre for o in respuesta.context['page_obj']]

    # ----- Organizaciones -----
    def test_cp_ges_001_listado_segun_rol(self):
        self.entrar(self.delegado)
        self.assertEqual(self.nombres_listados(), ['JJVV Villa Ejemplo'])  # solo su delegación
        self.entrar(self.admin)
        self.assertEqual(self.nombres_listados(delegacion='GENERAL'), ['Club Deportivo Rural', 'JJVV Villa Ejemplo'])
        self.entrar(self.func)
        self.assertNotIn('page_obj', self.client.get(reverse('actividades:organizaciones')).context or {})

    def test_cp_ges_002_filtros_de_estado_y_busqueda(self):
        self.club.estado = 'INACTIVO'
        self.club.save()
        self.entrar(self.admin)
        self.assertEqual(self.nombres_listados(delegacion='GENERAL'), ['JJVV Villa Ejemplo'])  # por defecto, activas
        self.assertEqual(self.nombres_listados(delegacion='GENERAL', estado='inactivo'), ['Club Deportivo Rural'])
        self.assertEqual(self.nombres_listados(delegacion='GENERAL', estado='TODOS', q='200'),
                         ['Club Deportivo Rural'])  # busca también por N° de registro

    def datos_formulario(self, organizacion, **cambios):
        datos = {'nombre': organizacion.nombre, 'tipo': '', 'domicilio_legal': '', 'delegacion': organizacion.delegacion_id,
                 'socios_activos': '', 'fecha_constitucion': '', 'numero_registro_pj': organizacion.numero_registro_pj,
                 'fecha_inscripcion': organizacion.fecha_inscripcion.isoformat(), 'numero_registro_directorio': ''}
        datos.update(cambios)
        return datos

    def test_cp_ges_003_delegado_no_traslada_ni_edita_ajenas(self):
        self.entrar(self.delegado)
        url = reverse('actividades:organizacion_editar', args=[self.junta.pk])
        self.client.post(url, self.datos_formulario(self.junta, nombre='JJVV Villa Nueva', delegacion=self.rural.pk))
        self.junta.refresh_from_db()
        self.assertEqual((self.junta.nombre, self.junta.delegacion), ('JJVV Villa Nueva', self.compania))
        # La organización de otra delegación no la puede editar
        self.client.post(reverse('actividades:organizacion_editar', args=[self.club.pk]),
                         self.datos_formulario(self.club, nombre='Cambiado'))
        self.club.refresh_from_db()
        self.assertEqual(self.club.nombre, 'Club Deportivo Rural')
        self.assertTrue(Auditoria.objects.filter(entidad='Organizacion', id_entidad=str(self.junta.pk)).exists())

    def test_cp_ges_004_admin_traslada_organizacion(self):
        self.entrar(self.admin)
        self.client.post(reverse('actividades:organizacion_editar', args=[self.junta.pk]),
                         self.datos_formulario(self.junta, delegacion=self.rural.pk))
        self.junta.refresh_from_db()
        self.assertEqual(self.junta.delegacion, self.rural)

    def test_cp_ges_005_delegado_desactiva_pero_no_activa(self):
        self.entrar(self.delegado)
        url = reverse('actividades:organizacion_estado', args=[self.junta.pk])
        self.client.get(url)  # un enlace o una recarga no cambia el estado
        self.junta.refresh_from_db()
        self.assertEqual(self.junta.estado, 'ACTIVO')
        self.client.post(url)
        self.junta.refresh_from_db()
        self.assertEqual(self.junta.estado, 'INACTIVO')
        self.client.post(url)  # volver a activarla le corresponde al Admin o al Coordinador
        self.junta.refresh_from_db()
        self.assertEqual(self.junta.estado, 'INACTIVO')
        self.entrar(self.coord)
        self.client.post(url)
        self.junta.refresh_from_db()
        self.assertEqual(self.junta.estado, 'ACTIVO')

    def test_cp_ges_006_solo_admin_y_coordinador_eliminan_organizaciones(self):
        url = reverse('actividades:organizacion_eliminar', args=[self.junta.pk])
        self.entrar(self.delegado)
        self.client.post(url)
        self.assertTrue(Organizacion.objects.filter(pk=self.junta.pk).exists())
        self.entrar(self.admin)
        self.client.get(url)
        self.assertTrue(Organizacion.objects.filter(pk=self.junta.pk).exists())
        self.client.post(url)
        self.assertFalse(Organizacion.objects.filter(pk=self.junta.pk).exists())
        self.assertTrue(Auditoria.objects.filter(evento='ELIMINACION', entidad='Organizacion').exists())

    # ----- Eliminar actividades -----
    def actividad(self, **extra):
        return Actividad.objects.create(solicitud_problema='Poda de árboles', item=self.datos['item'],
                                        periodo=self.datos['periodo'], usuario=self.func, **extra)

    def test_cp_ges_007_solo_admin_elimina_actividades(self):
        actividad = self.actividad()
        url = reverse('actividades:actividad_eliminar', args=[actividad.pk])
        for usuario in (self.func, self.delegado, self.coord):
            self.entrar(usuario)
            self.client.post(url)
            self.assertTrue(Actividad.objects.filter(pk=actividad.pk).exists(), usuario)
        self.entrar(self.admin)
        self.client.get(url)  # sin confirmar (GET) no se borra
        self.assertTrue(Actividad.objects.filter(pk=actividad.pk).exists())
        self.client.post(url)
        self.assertFalse(Actividad.objects.filter(pk=actividad.pk).exists())
        self.assertTrue(Auditoria.objects.filter(evento='ELIMINACION', entidad='Actividad',
                                                 id_entidad=str(actividad.pk)).exists())

    def test_cp_ges_008_actividad_validada_no_se_elimina(self):
        actividad = self.actividad(estado='VALIDADA')
        self.entrar(self.admin)
        self.client.post(reverse('actividades:actividad_eliminar', args=[actividad.pk]))
        self.assertTrue(Actividad.objects.filter(pk=actividad.pk).exists())

    # ----- Eliminar atenciones sociales -----
    def test_cp_ges_009_eliminar_atencion_deja_la_actividad(self):
        tipo = Catalogo.objects.create(tipo='TIPO_ATENCION', nombre='Ayuda social')
        persona = Solicitante.objects.create(rut='11222333-9', nombre='Juan Ficticio', telefono='+56 9 8765 4321')
        atencion = AtencionSocial.objects.create(usuario=self.func, solicitante=persona, tipo_atencion=tipo)
        actividad = self.actividad(solicitud=atencion)
        url = reverse('actividades:atencion_eliminar', args=[atencion.pk])
        self.entrar(self.delegado)
        self.client.post(url)
        self.assertTrue(AtencionSocial.objects.filter(pk=atencion.pk).exists())
        self.entrar(self.admin)
        self.client.post(url)
        self.assertFalse(AtencionSocial.objects.filter(pk=atencion.pk).exists())
        actividad.refresh_from_db()  # la actividad sigue, sin solicitud vinculada
        self.assertIsNone(actividad.solicitud)
        self.assertTrue(Auditoria.objects.filter(evento='ELIMINACION', entidad='AtencionSocial').exists())

    def test_cp_ges_010_delegado_sin_delegacion_no_ve_organizaciones(self):
        sin_delegacion = crear_usuario('44444444-4', 'Delegado')
        self.entrar(sin_delegacion)
        self.assertEqual(self.nombres_listados(), [])


def foto_jpg(nombre='foto.jpg'):
    from PIL import Image
    contenido = io.BytesIO()
    Image.new('RGB', (40, 30), (200, 30, 40)).save(contenido, 'JPEG')
    return SimpleUploadedFile(nombre, contenido.getvalue(), content_type='image/jpeg')


class ArchivosDeEvidenciaTest(TestCase):
    """Los archivos se guardan en una carpeta temporal, que se borra al terminar: no toca media/."""

    def setUp(self):
        self.carpeta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.carpeta, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=self.carpeta)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        self.datos = crear_datos_base()
        self.admin = crear_usuario('11111111-1', 'Admin')
        self.func = crear_usuario('55555555-5', 'Funcionario', self.datos['delegacion'], self.datos['cargo'])
        self.client.login(username=self.admin.username, password=CLAVE)

    def evidencia(self):
        actividad = Actividad.objects.create(solicitud_problema='Poda', item=self.datos['item'],
                                             periodo=self.datos['periodo'], usuario=self.func)
        evidencia = Evidencia.objects.create(
            actividad=actividad, comentario='Hecho', imagen=foto_jpg(),
            documento=SimpleUploadedFile('acta.pdf', b'%PDF-1.4\n%%EOF\n', content_type='application/pdf'))
        return actividad, evidencia

    def existe(self, archivo):
        return os.path.exists(os.path.join(self.carpeta, archivo.name))

    def test_cp_ges_011_eliminar_actividad_borra_sus_archivos(self):
        actividad, evidencia = self.evidencia()
        self.assertTrue(self.existe(evidencia.imagen) and self.existe(evidencia.documento))
        with self.captureOnCommitCallbacks(execute=False) as pendientes:
            self.client.post(reverse('actividades:actividad_eliminar', args=[actividad.pk]))
        self.assertFalse(Actividad.objects.filter(pk=actividad.pk).exists())
        # Antes de que la base confirme, los archivos siguen: si la eliminación se deshiciera, no se pierden
        self.assertTrue(self.existe(evidencia.imagen) and self.existe(evidencia.documento))
        for borrar in pendientes:
            borrar()
        self.assertFalse(self.existe(evidencia.imagen))
        self.assertFalse(self.existe(evidencia.documento))

    def test_cp_ges_012_no_borra_un_archivo_que_otra_evidencia_usa(self):
        actividad, evidencia = self.evidencia()
        otra = Actividad.objects.create(solicitud_problema='Otra', item=self.datos['item'],
                                        periodo=self.datos['periodo'], usuario=self.func)
        Evidencia.objects.create(actividad=otra, comentario='Misma foto', imagen=evidencia.imagen.name)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('actividades:actividad_eliminar', args=[actividad.pk]))
        self.assertTrue(self.existe(evidencia.imagen))      # la usa la otra evidencia
        self.assertFalse(self.existe(evidencia.documento))  # el PDF era solo de la eliminada
