"""Flujo de registro: actividad realizada o programada (opción explícita) y Tubo de Trabajo con avances y cierre.
Se ejecutan con: python manage.py test ActividadesApp.test_flujo_registro"""
import shutil
import tempfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from ActividadesApp.models import Actividad, Evidencia
from ActividadesApp.tests import BaseActividades, foto
from IndicadoresApp.models import que_suman_puntaje

MEDIA = tempfile.mkdtemp(prefix='sgr_flujo_')


class RealizadaOProgramadaTest(BaseActividades):

    def test_realizada_sin_evidencia_queda_por_validar(self):
        self.entrar('55555555-5')
        self.registrar(modo='REALIZADA')
        actividad = Actividad.objects.get()
        self.assertEqual(actividad.estado, 'EVIDENCIA_INGRESADA')
        self.assertEqual(actividad.get_estado_display(), 'Por validar')

    def test_programar_con_fecha_futura(self):
        self.entrar('55555555-5')
        self.registrar(modo='PROGRAMAR', fecha_realizacion=(self.hoy + timedelta(days=4)).isoformat())
        actividad = Actividad.objects.get()
        self.assertEqual((actividad.estado, actividad.evidencias.count()), ('PROGRAMADA', 0))

    def test_programar_exige_una_fecha_futura(self):
        self.entrar('55555555-5')
        respuesta = self.registrar(modo='PROGRAMAR')  # fecha de hoy
        self.assertFalse(Actividad.objects.exists())
        self.assertContains(respuesta, 'elija una fecha posterior a hoy')

    def test_una_realizada_no_tiene_fecha_futura(self):
        self.entrar('55555555-5')
        respuesta = self.registrar(modo='REALIZADA', fecha_realizacion=(self.hoy + timedelta(days=2)).isoformat())
        self.assertFalse(Actividad.objects.exists())
        self.assertContains(respuesta, 'no puede tener una fecha futura')

    def test_el_formulario_ofrece_las_dos_opciones(self):
        self.entrar('55555555-5')
        respuesta = self.client.get(reverse('actividades:actividad_crear'))
        self.assertContains(respuesta, 'Actividad realizada')
        self.assertContains(respuesta, 'Programar para una fecha')
        self.assertNotContains(respuesta, 'Evidencia <span class="text-muted fw-normal">(opcional)</span>')


@override_settings(MEDIA_ROOT=MEDIA)
class TuboConAvancesTest(BaseActividades):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def avance(self, actividad, **datos):
        datos.setdefault('imagen', foto())
        return self.agregar_evidencia(actividad, **datos)

    def validar(self, evidencia, decision='APROBAR', **datos):
        return self.client.post(reverse('actividades:validar_evidencia', args=[evidencia.pk]),
                                {'decision': decision, **datos})

    def cerrar(self, actividad, puntaje='SI'):
        return self.client.post(reverse('actividades:cerrar_tubo', args=[actividad.pk]),
                                {'otorga_puntaje': puntaje, 'observacion': 'Se instaló la luminaria'})

    def test_varios_avances_y_la_actividad_sigue_en_el_tubo(self):
        actividad = self.crear(estado='EN_TUBO')
        self.entrar('55555555-5')
        self.avance(actividad, comentario='Se envió el oficio')
        self.avance(actividad, documento=SimpleUploadedFile('oficio.pdf', b'%PDF-1.4\n%%EOF\n'), imagen='')
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'EN_TUBO')
        self.assertEqual(actividad.estado_tubo, 'EN_PROCESO')
        self.assertEqual(actividad.avances().count(), 2)

    def test_un_avance_necesita_foto_o_documento(self):
        actividad = self.crear(estado='EN_TUBO')
        self.entrar('55555555-5')
        self.agregar_evidencia(actividad)
        self.assertFalse(Evidencia.objects.filter(actividad=actividad).exists())

    def test_aprobar_un_avance_no_cierra_ni_suma(self):
        actividad = self.crear(estado='EN_TUBO')
        self.entrar('55555555-5')
        self.avance(actividad)
        self.entrar('33333333-3')
        self.validar(actividad.avances().first())
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'EN_TUBO')
        self.assertEqual(actividad.avances().first().estado_revision, 'APROBADA')
        self.assertFalse(que_suman_puntaje(Actividad.objects.filter(pk=actividad.pk)).exists())

    def test_el_delegado_cierra_y_suma_una_vez(self):
        actividad = self.crear(estado='EN_TUBO')
        self.entrar('55555555-5')
        self.avance(actividad)
        self.avance(actividad)
        self.entrar('33333333-3')
        for evidencia in actividad.avances():
            self.validar(evidencia, 'RECHAZAR' if evidencia.version == 1 else 'APROBAR', observacion='Falta firma')
        self.cerrar(actividad)
        actividad.refresh_from_db()
        self.assertEqual((actividad.estado, actividad.estado_tubo), ('VALIDADA', 'REALIZADO'))
        self.assertEqual(que_suman_puntaje(Actividad.objects.filter(pk=actividad.pk)).count(), 1)

    def test_cierre_sin_puntaje(self):
        actividad = self.crear(estado='EN_TUBO')
        self.entrar('33333333-3')
        self.cerrar(actividad, 'NO')
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'VALIDADA')
        self.assertFalse(que_suman_puntaje(Actividad.objects.filter(pk=actividad.pk)).exists())

    def test_no_se_cierra_con_avances_sin_revisar(self):
        actividad = self.crear(estado='EN_TUBO')
        self.entrar('55555555-5')
        self.avance(actividad)
        self.entrar('33333333-3')
        self.cerrar(actividad)
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'EN_TUBO')

    def test_el_funcionario_y_otra_delegacion_no_cierran(self):
        actividad = self.crear(estado='EN_TUBO')
        for rut in ('55555555-5', '44444444-4'):
            self.entrar(rut)
            self.cerrar(actividad)
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'EN_TUBO')

    def test_un_compromiso_sigue_igual(self):
        """Fuera del Tubo, la evidencia sigue llevando la actividad a validación, como antes."""
        actividad = self.crear()
        self.entrar('55555555-5')
        self.agregar_evidencia(actividad)
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'EVIDENCIA_INGRESADA')
