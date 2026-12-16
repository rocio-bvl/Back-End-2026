"""Requerimientos que estaban pendientes o parciales al cierre del informe:
RF-007 y RF-038 (parámetros por periodo, versionados y congelados al cerrar), RF-008 y RF-028 (periodos anteriores),
RF-012 (documento PDF en la evidencia), RF-030 (actividad reciente), RF-033 (informes exportables) y RF-037
(alerta por ausencia de registros).
Se ejecutan con: python manage.py test IndicadoresApp.test_requerimientos_rf"""
import shutil
import tempfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from ActividadesApp.models import Actividad, Evidencia
from ActividadesApp.tests import BaseActividades, foto
from AuditoriaApp.models import Auditoria
from IndicadoresApp.models import MetaDesempeno, Periodo, Ponderacion
from IndicadoresApp.views import filas_actividad_reciente

PDF = b'%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n'
MEDIA = tempfile.mkdtemp(prefix='sgr_rf_')


class BaseRequerimientos(BaseActividades):

    def actividad(self, usuario, dias_atras=0, estado='VALIDADA', periodo=None):
        """Actividad ingresada hace dias_atras días (la fecha de ingreso es la que mide RF-030)."""
        actividad = Actividad.objects.create(
            solicitud_problema='Visita', accion='Visita', item=self.datos['item'],
            periodo=periodo or self.datos['periodo'], usuario=usuario, estado=estado,
            fecha_realizacion=self.hoy - timedelta(days=dias_atras), territorio=self.territorio)
        Actividad.objects.filter(pk=actividad.pk).update(fecha=timezone.now() - timedelta(days=dias_atras))
        return actividad

    def periodo_anterior(self, cerrado=True):
        """Periodo que terminó antes del de prueba, con su ponderación y meta."""
        inicio = self.datos['periodo'].fecha_inicio
        periodo = Periodo.objects.create(nombre='Anterior', fecha_inicio=inicio - timedelta(days=30),
                                         fecha_termino=inicio - timedelta(days=1), dias_computables=30,
                                         estado='CERRADO' if cerrado else 'ACTIVO')
        Ponderacion.objects.create(ponderador=100, cargo=self.datos['cargo'], item=self.datos['item'], periodo=periodo)
        MetaDesempeno.objects.create(valor_objetivo=4, cargo=self.datos['cargo'], item=self.datos['item'], periodo=periodo)
        return periodo


# ---------------------------------------------------------------------------
# RF-030 y RF-037
# ---------------------------------------------------------------------------
class ActividadRecienteTest(BaseRequerimientos):

    def fila(self, usuario, delegacion=None):
        filas = filas_actividad_reciente(delegacion or self.datos['delegacion'], self.datos['periodo'])
        return next(f for f in filas if f['id'] == usuario.pk)

    def test_muestra_ultimo_registro_dias_sin_ingreso_cantidad_y_promedio(self):
        self.actividad(self.func, dias_atras=6)
        self.actividad(self.func, dias_atras=2)
        fila = self.fila(self.func)
        self.assertEqual(fila['ultimo_registro'], self.hoy - timedelta(days=2))
        self.assertEqual(fila['dias_sin_registro'], 2)
        self.assertEqual(fila['cantidad'], 2)
        dias = self.datos['periodo'].calcular_dias_transcurridos(self.hoy)  # 10 días en el periodo de prueba
        self.assertEqual(fila['promedio_diario'], round(2 / __import__('decimal').Decimal(dias), 2))
        self.assertFalse(fila['alerta'])

    def test_se_recalcula_al_registrar_una_actividad(self):
        self.actividad(self.func, dias_atras=7)
        self.assertTrue(self.fila(self.func)['alerta'])  # 7 días: supera el umbral de 5
        self.actividad(self.func, dias_atras=0)
        fila = self.fila(self.func)
        self.assertEqual((fila['dias_sin_registro'], fila['cantidad'], fila['alerta']), (0, 2, False))

    def test_las_rechazadas_no_cuentan_como_registro_valido(self):
        self.actividad(self.func, dias_atras=1, estado='RECHAZADA')
        fila = self.fila(self.func)
        self.assertIsNone(fila['ultimo_registro'])
        self.assertEqual(fila['cantidad'], 0)

    def test_sin_registros_se_alerta_desde_el_inicio_del_periodo(self):
        fila = self.fila(self.companero)
        self.assertEqual(fila['dias_sin_registro'], 10)  # el periodo de prueba comenzó hace 9 días
        self.assertTrue(fila['alerta'])

    def test_el_umbral_se_configura_por_periodo(self):
        self.actividad(self.func, dias_atras=7)
        Periodo.objects.filter(pk=self.datos['periodo'].pk).update(dias_sin_registro_alerta=10)
        self.datos['periodo'].refresh_from_db()
        self.assertFalse(self.fila(self.func)['alerta'])

    def test_el_delegado_ve_solo_su_delegacion(self):
        self.entrar('33333333-3')
        respuesta = self.client.get(reverse('indicadores:actividad_reciente') + '?delegacion=RURAL')
        self.assertEqual(respuesta.status_code, 200)
        ids = [f['id'] for f in respuesta.context['filas']]
        self.assertIn(self.func.pk, ids)
        self.assertNotIn(self.otro.pk, ids)

    def test_el_funcionario_no_entra(self):
        self.entrar('55555555-5')
        respuesta = self.client.get(reverse('indicadores:actividad_reciente'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(Auditoria.objects.filter(evento='ACCESO_DENEGADO').exists())

    def test_alerta_en_mi_gestion_del_delegado(self):
        """RF-037: la alerta identifica el motivo, el responsable, la fecha y enlaza a la pantalla de detalle."""
        self.actividad(self.func, dias_atras=8)
        self.entrar('33333333-3')
        respuesta = self.client.get(reverse('actividades:mi_gestion'))
        self.assertContains(respuesta, 'Sin registros recientes')
        self.assertContains(respuesta, self.func.get_full_name())
        self.assertContains(respuesta, (self.hoy - timedelta(days=8)).strftime('%d/%m/%Y'))
        self.assertContains(respuesta, reverse('indicadores:actividad_reciente'))

    def test_exportar_actividad_reciente(self):
        self.actividad(self.func, dias_atras=1)
        self.entrar('22222222-2')
        respuesta = self.client.get(reverse('indicadores:actividad_reciente_exportar'))
        texto = respuesta.content.decode('utf-8-sig')
        self.assertEqual(respuesta['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('Fecha de generación', texto)
        self.assertIn('Responsable;RUT;Delegación;Área;Último registro;Días sin registrar', texto)
        self.assertIn('55555555-5', texto)
        self.assertTrue(Auditoria.objects.filter(entidad='Exportación').exists())


# ---------------------------------------------------------------------------
# RF-008, RF-028 y RF-033
# ---------------------------------------------------------------------------
class PeriodosAnterioresTest(BaseRequerimientos):

    def test_mi_gestion_muestra_el_resultado_final_de_un_periodo_anterior(self):
        anterior = self.periodo_anterior()
        for _ in range(2):
            self.actividad(self.func, periodo=anterior)  # 2 de 4 en el periodo anterior
        self.entrar('55555555-5')
        respuesta = self.client.get(reverse('actividades:mi_gestion') + f'?periodo={anterior.pk}')
        self.assertEqual(respuesta.context['periodo'], anterior)
        meta = respuesta.context['metas'][0]
        self.assertEqual((meta['meta_trimestre'], meta['avance_actual'], meta['porcentaje_cumplimiento']), (4, 2, 50))
        self.assertContains(respuesta, 'resultado final')
        # Sin elegir, el vigente
        self.assertEqual(self.client.get(reverse('actividades:mi_gestion')).context['periodo'], self.datos['periodo'])

    def test_no_se_consulta_un_periodo_que_no_ha_comenzado(self):
        inicio = self.datos['periodo'].fecha_termino + timedelta(days=1)
        futuro = Periodo.objects.create(nombre='Futuro', fecha_inicio=inicio, fecha_termino=inicio + timedelta(days=30))
        self.entrar('55555555-5')
        respuesta = self.client.get(reverse('actividades:mi_gestion') + f'?periodo={futuro.pk}')
        self.assertEqual(respuesta.context['periodo'], self.datos['periodo'])

    def test_resumen_de_periodo_anterior_y_su_exportacion(self):
        anterior = self.periodo_anterior()
        self.actividad(self.func, periodo=anterior)
        self.entrar('33333333-3')
        respuesta = self.client.get(reverse('indicadores:resumen_delegacion') + f'?periodo={anterior.pk}')
        self.assertEqual(respuesta.context['periodo'], anterior)
        self.assertEqual(respuesta.context['comisiones'][0]['avance'], 1)
        archivo = self.client.get(reverse('indicadores:resumen_delegacion_exportar') + f'?periodo={anterior.pk}')
        texto = archivo.content.decode('utf-8-sig')
        self.assertIn(f'Periodo;{anterior}', texto)
        self.assertIn('Cargo;Ítem de gestión;Ponderación (%);Meta del equipo;Avance;Cumplimiento (%)', texto)
        self.assertIn('Fecha de generación', texto)


# ---------------------------------------------------------------------------
# RF-007 y RF-038
# ---------------------------------------------------------------------------
class ParametrosVersionadosTest(BaseRequerimientos):

    def test_una_meta_se_define_para_el_periodo_seleccionado(self):
        inicio = self.datos['periodo'].fecha_termino + timedelta(days=1)
        siguiente = Periodo.objects.create(nombre='Siguiente', fecha_inicio=inicio, fecha_termino=inicio + timedelta(days=30))
        self.entrar('11111111-1')
        self.client.post(reverse('indicadores:guardar_ponderacion'),
                         {'periodo': siguiente.pk, 'cargo': self.datos['cargo'].pk, 'item': self.datos['item'].pk,
                          'ponderador': 100})
        self.client.post(reverse('indicadores:guardar_metas'),
                         {'periodo': siguiente.pk, 'alcance': 'GENERAL', 'cargo': self.datos['cargo'].pk,
                          'item': self.datos['item'].pk, 'valor_objetivo': 25})
        self.assertTrue(MetaDesempeno.objects.filter(periodo=siguiente, valor_objetivo=25).exists())
        # La meta del periodo vigente no cambió: el cambio rige desde el periodo seleccionado
        self.assertEqual(MetaDesempeno.objects.get(periodo=self.datos['periodo'], usuario__isnull=True).valor_objetivo, 10)

    def test_los_parametros_de_un_periodo_cerrado_no_cambian(self):
        anterior = self.periodo_anterior(cerrado=True)
        meta = MetaDesempeno.objects.get(periodo=anterior)
        ponderacion = Ponderacion.objects.get(periodo=anterior)
        self.entrar('11111111-1')
        self.client.post(reverse('indicadores:meta_editar', args=[meta.pk]),
                         {'alcance': 'GENERAL', 'cargo': meta.cargo_id, 'item': meta.item_id, 'valor_objetivo': 99})
        self.client.post(reverse('indicadores:meta_eliminar', args=[meta.pk]))
        self.client.post(reverse('indicadores:ponderacion_editar', args=[ponderacion.pk]), {'ponderador': 50})
        self.client.post(reverse('indicadores:guardar_metas'),
                         {'periodo': anterior.pk, 'alcance': 'GENERAL', 'cargo': meta.cargo_id,
                          'item': meta.item_id, 'valor_objetivo': 99})
        respuesta = self.client.post(reverse('indicadores:periodo_editar', args=[anterior.pk]),
                                     {'nombre': 'Otro', 'umbral_verde': 90}, follow=True)
        meta.refresh_from_db()
        ponderacion.refresh_from_db()
        anterior.refresh_from_db()
        self.assertEqual((meta.valor_objetivo, ponderacion.ponderador, anterior.nombre), (4, 100, 'Anterior'))
        self.assertContains(respuesta, 'está cerrado')

    def test_no_se_valida_en_un_periodo_cerrado(self):
        actividad, evidencia = self.con_evidencia()
        Periodo.objects.filter(pk=self.datos['periodo'].pk).update(estado='CERRADO')
        self.entrar('33333333-3')
        self.client.post(reverse('actividades:validar_evidencia', args=[evidencia.pk]),
                         {'decision': 'APROBAR', 'otorga_puntaje': 'SI'})
        actividad.refresh_from_db()
        self.assertNotEqual(actividad.estado, 'VALIDADA')

    def test_historial_de_parametros(self):
        self.entrar('11111111-1')
        self.client.post(reverse('indicadores:guardar_metas'),
                         {'alcance': 'GENERAL', 'cargo': self.datos['cargo'].pk, 'item': self.datos['item'].pk,
                          'valor_objetivo': 12})
        respuesta = self.client.get(reverse('indicadores:historial_parametros') + f"?periodo={self.datos['periodo'].pk}")
        self.assertEqual(respuesta.status_code, 200)
        registros = list(respuesta.context['pagina'])
        self.assertTrue(any(r.entidad == 'MetaDesempeno' and '= 12' in r.valor_nuevo for r in registros))
        # El Funcionario no lo ve
        self.entrar('55555555-5')
        self.assertEqual(self.client.get(reverse('indicadores:historial_parametros')).status_code, 302)


# ---------------------------------------------------------------------------
# RF-012
# ---------------------------------------------------------------------------
@override_settings(MEDIA_ROOT=MEDIA)
class DocumentoEvidenciaTest(BaseRequerimientos):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def test_se_adjunta_un_pdf_junto_a_la_fotografia(self):
        actividad = self.crear()
        self.entrar('55555555-5')
        self.agregar_evidencia(actividad, imagen=foto(), comentario='Taller',
                               documento=SimpleUploadedFile('acta.pdf', PDF, content_type='application/pdf'))
        evidencia = Evidencia.objects.get(actividad=actividad)
        self.assertTrue(evidencia.documento.name.endswith('.pdf'))
        self.assertTrue(evidencia.imagen)
        # Conserva fecha y autor de carga (auditoría)
        self.assertTrue(Auditoria.objects.filter(entidad='Evidencia', id_entidad=str(evidencia.pk),
                                                 usuario=self.func).exists())
        self.assertContains(self.client.get(reverse('actividades:actividad_detalle', args=[actividad.pk])),
                            'Descargar documento')

    def test_se_rechaza_un_archivo_que_no_es_pdf(self):
        actividad = self.crear()
        self.entrar('55555555-5')
        self.agregar_evidencia(actividad, documento=SimpleUploadedFile('acta.pdf', b'MZ ejecutable'))
        self.agregar_evidencia(actividad, documento=SimpleUploadedFile('acta.docx', PDF))
        self.assertFalse(Evidencia.objects.filter(actividad=actividad).exists())

    def test_el_documento_solo_lo_descarga_quien_puede_ver_la_actividad(self):
        actividad = self.crear()
        self.entrar('55555555-5')
        self.agregar_evidencia(actividad, documento=SimpleUploadedFile('acta.pdf', PDF))
        url = Evidencia.objects.get(actividad=actividad).documento.url
        descarga = self.client.get(url)
        self.assertEqual(descarga.status_code, 200)
        self.assertIn('attachment', descarga['Content-Disposition'])
        # Se lee el contenido sin llamar a close(): en las pruebas, close() dispara request_finished y cierra la conexión
        self.assertTrue(b''.join(descarga.streaming_content).startswith(b'%PDF-'))
        self.entrar('88888888-8')  # Funcionario de otra delegación
        self.assertNotEqual(self.client.get(url).status_code, 200)
