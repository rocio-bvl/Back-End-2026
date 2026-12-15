"""Plan de Pruebas de Integración (CP-INT): flujo Actividades -> Indicadores -> pantallas.

Cubre la integración entre UsuarioApp (usuarios, cargos y delegaciones), ActividadesApp (actividades,
evidencias y validaciones) e IndicadoresApp (períodos, metas, ponderaciones, ajustes, ausencias, cálculo,
ranking, semáforo y exportación).
"""
import csv
from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from ActividadesApp.models import Actividad, Evidencia, Validacion
from AuditoriaApp.models import Auditoria
from IndicadoresApp.calculos import (
    DatosMedicion, indicadores_usuario, ranking_cargo, seguimiento_usuario, total_ponderado,
)
from IndicadoresApp.models import (
    AjusteDesempeno, Ausencia, IndicadorDesempeno, MetaDesempeno, Ponderacion, estado_medicion,
)
from IndicadoresApp.views import semaforo, semaforo_exportar
from UsuarioApp.models import Catalogo, Delegacion
from UsuarioApp.tests import crear_datos_base, crear_usuario


class PlanIntegracionIndicadoresTest(TestCase):
    def setUp(self):
        # UsuarioApp + IndicadoresApp: cargo con meta de 10 actividades y ponderador 100 %.
        self.datos = crear_datos_base()
        self.func = crear_usuario('55555555-5', 'Funcionario', self.datos['delegacion'], self.datos['cargo'])
        self.delegado = crear_usuario('33333333-3', 'Delegado', self.datos['delegacion'])
        self.hoy = timezone.localdate()

    # ------------------------------------------------------------------
    # Ayudas para construir el escenario de integración
    # ------------------------------------------------------------------
    def actividad(self, usuario=None, estado='VALIDADA', **extra):
        return Actividad.objects.create(
            solicitud_problema='x', accion='y', item=self.datos['item'], periodo=self.datos['periodo'],
            usuario=usuario or self.func, estado=estado, **extra)

    def render_semaforo(self, usuario=None):
        """Llama la vista Semáforo sin el cliente de pruebas (evita el copiado de contexto de Django 4.2/Py3.14)."""
        request = RequestFactory().get(reverse('indicadores:semaforo'))
        request.user = usuario or self.delegado
        request.session = {}
        request._messages = FallbackStorage(request)
        respuesta = semaforo(request)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta.content.decode()

    # ------------------------------------------------------------------
    # CP-INT-001 .. CP-INT-010
    # ------------------------------------------------------------------
    def test_cp_int_001_avance_indicadores_desde_actividades_validadas(self):
        """CP-INT-001: las actividades validadas alimentan el cálculo y coinciden con la pantalla Semáforo."""
        for _ in range(4):
            self.actividad()
        self.actividad(estado='EVIDENCIA_INGRESADA')
        self.actividad(es_gestion=True)

        indicadores = indicadores_usuario(self.func, self.datos['periodo'], self.hoy)
        self.assertEqual(len(indicadores), 1)
        indicador = indicadores[0]
        self.assertEqual(indicador.avance_actual, 4)
        self.assertEqual(indicador.cumplimiento, Decimal('40.00'))
        self.assertEqual(indicador.cumplimiento_ponderado, Decimal('40.00'))
        self.assertEqual(total_ponderado(indicadores), Decimal('40.0'))

        html = self.render_semaforo()
        self.assertIn(self.func.get_full_name(), html)
        self.assertIn('40,0%', html)

    def test_cp_int_002_excluye_actividades_que_no_suman(self):
        """CP-INT-002: solo suman las actividades validadas, no gestión y con validación que otorga puntaje."""
        for _ in range(4):
            self.actividad()
        self.actividad(estado='EVIDENCIA_INGRESADA')
        self.actividad(es_gestion=True)
        sin_punto = self.actividad()
        evidencia = Evidencia.objects.create(actividad=sin_punto, comentario='Coordinación previa')
        Validacion.objects.create(evidencia=evidencia, decision='APROBAR', otorga_puntaje=False,
                                  verificador=self.delegado)

        indicador = indicadores_usuario(self.func, self.datos['periodo'], self.hoy)[0]
        self.assertEqual(indicador.avance_actual, 4)
        self.assertEqual(indicador.cumplimiento, Decimal('40.00'))

    def test_cp_int_003_meta_propia_de_delegacion_cambia_el_objetivo(self):
        """CP-INT-003: la meta propia de una delegación cambia el objetivo solo para sus funcionarios."""
        MetaDesempeno.objects.create(
            valor_objetivo=20, cargo=self.datos['cargo'], item=self.datos['item'],
            periodo=self.datos['periodo'], delegacion=self.datos['delegacion'])
        rural = Delegacion.objects.get(nombre='RURAL')
        func_rural = crear_usuario('88888888-8', 'Funcionario', rural, self.datos['cargo'])
        for _ in range(4):
            self.actividad()
            self.actividad(usuario=func_rural)

        compania = indicadores_usuario(self.func, self.datos['periodo'], self.hoy)[0]
        campo = indicadores_usuario(func_rural, self.datos['periodo'], self.hoy)[0]
        self.assertEqual(compania.meta.valor_objetivo, 20)
        self.assertEqual(compania.cumplimiento, Decimal('20.00'))
        self.assertEqual(campo.meta.valor_objetivo, 10)
        self.assertEqual(campo.cumplimiento, Decimal('40.00'))

    def test_cp_int_004_ponderacion_incompleta_deja_el_cargo_sin_medir(self):
        """CP-INT-004: RN-001, una ponderación que no suma 100 % deja el cargo sin medir y en el Semáforo."""
        Ponderacion.objects.filter(item=self.datos['item']).update(ponderador=70)

        self.assertIn('suma 70', estado_medicion(self.datos['cargo'].pk, self.datos['periodo']))
        self.assertEqual(indicadores_usuario(self.func, self.datos['periodo'], self.hoy), [])
        fila = seguimiento_usuario(self.func, self.datos['periodo'], self.hoy)
        self.assertTrue(fila['sin_medir'])
        self.assertEqual(fila['color'], '')
        self.assertEqual(ranking_cargo(self.func, self.datos['periodo'], self.hoy), [])
        self.assertIn('SIN MEDIR', self.render_semaforo())

    def test_cp_int_005_ajuste_suma_al_total_y_respeta_el_tope(self):
        """CP-INT-005: los ajustes (felicitaciones) suman al total ponderado sin superar el tope de 120 %."""
        for _ in range(4):
            self.actividad()
        tipo = Catalogo.objects.create(tipo='TIPO_AJUSTE', nombre='Felicitación')
        ajuste = dict(usuario=self.func, tipo=tipo, periodo=self.datos['periodo'],
                      motivo='Felicitación vecinal', registrado_por=self.delegado)

        AjusteDesempeno.objects.create(valor=Decimal('5'), **ajuste)
        indicadores = indicadores_usuario(self.func, self.datos['periodo'], self.hoy)
        self.assertEqual(indicadores[0].ajuste, Decimal('5.00'))
        self.assertEqual(total_ponderado(indicadores), Decimal('45.0'))

        AjusteDesempeno.objects.create(valor=Decimal('90'), **ajuste)
        indicadores = indicadores_usuario(self.func, self.datos['periodo'], self.hoy)
        self.assertEqual(total_ponderado(indicadores), Decimal('120.0'))

    def test_cp_int_006_ausencia_ajusta_la_meta_del_funcionario(self):
        """CP-INT-006: los días de ausencia descuentan días computables y ajustan la meta esperada."""
        for _ in range(4):
            self.actividad()
        Ausencia.objects.create(usuario=self.func, tipo='VACACIONES', desde=self.hoy - timedelta(days=4),
                                hasta=self.hoy, registrado_por=self.delegado)

        indicador = indicadores_usuario(self.func, self.datos['periodo'], self.hoy)[0]
        self.assertEqual(indicador.dias_ausencia(), 5)
        self.assertEqual(indicador.objetivo_ajustado(), Decimal('7.50'))
        self.assertEqual(indicador.cumplimiento, Decimal('53.33'))

    def test_cp_int_007_ranking_por_cargo_integra_a_todos_los_funcionarios(self):
        """CP-INT-007: el ranking usa el mismo avance del Semáforo y ordena de mayor a menor."""
        otros = [crear_usuario(rut, 'Funcionario', self.datos['delegacion'], self.datos['cargo'])
                 for rut in ('66666666-6', '77777777-7')]
        for _ in range(4):
            self.actividad()
        for _ in range(6):
            self.actividad(usuario=otros[0])
        for _ in range(2):
            self.actividad(usuario=otros[1])

        filas = ranking_cargo(self.func, self.datos['periodo'], self.hoy)
        self.assertEqual([f['id'] for f in filas], [otros[0].pk, self.func.pk, otros[1].pk])
        self.assertEqual([f['lugar'] for f in filas], [1, 2, 3])
        self.assertEqual([f['avance'] for f in filas], [Decimal('60.0'), Decimal('40.0'), Decimal('20.0')])

    def test_cp_int_008_exportacion_csv_coincide_con_el_semaforo(self):
        """CP-INT-008: el CSV exportado trae los mismos datos del Semáforo y queda en auditoría."""
        for _ in range(4):
            self.actividad()
        request = RequestFactory().get(reverse('indicadores:semaforo_exportar'))
        request.user = self.delegado
        request.session = {}
        request._messages = FallbackStorage(request)
        respuesta = semaforo_exportar(request)

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('text/csv', respuesta['Content-Type'])
        filas = list(csv.reader(StringIO(respuesta.content.decode('utf-8-sig')), delimiter=';'))
        self.assertEqual(filas[0], ['Informe', 'Semáforo: seguimiento de avance al día'])
        fila = next(f for f in filas if len(f) > 5 and f[1] == self.func.get_full_name())
        self.assertEqual(fila[5], '40,0')  # Avance logrado (%)
        self.assertTrue(Auditoria.objects.filter(entidad='Exportación', evento='CREACION',
                                                 usuario=self.delegado).exists())

    def test_cp_int_009_actividad_suma_al_encargado_y_no_a_quien_la_registra(self):
        """CP-INT-009: si la actividad tiene encargado, el avance se le atribuye al encargado."""
        otro = crear_usuario('66666666-6', 'Funcionario', self.datos['delegacion'], self.datos['cargo'])
        self.actividad(encargado=otro)

        self.assertEqual(indicadores_usuario(self.func, self.datos['periodo'], self.hoy)[0].avance_actual, 0)
        self.assertEqual(indicadores_usuario(otro, self.datos['periodo'], self.hoy)[0].avance_actual, 1)

    def test_cp_int_010_ruta_optimizada_coincide_y_no_persiste_indicadores(self):
        """CP-INT-010: DatosMedicion (ruta optimizada) entrega el mismo resultado y no guarda indicadores."""
        otro = crear_usuario('66666666-6', 'Funcionario', self.datos['delegacion'], self.datos['cargo'])
        for _ in range(3):
            self.actividad()
        for _ in range(2):
            self.actividad(usuario=otro)

        datos = DatosMedicion(self.datos['periodo'])
        for usuario, esperado in ((self.func, 3), (otro, 2)):
            normal = indicadores_usuario(usuario, self.datos['periodo'], self.hoy)
            optimo = indicadores_usuario(usuario, self.datos['periodo'], self.hoy, datos)
            self.assertEqual(optimo[0].avance_actual, esperado)
            self.assertEqual([i.cumplimiento_ponderado for i in optimo],
                             [i.cumplimiento_ponderado for i in normal])
        self.assertEqual(IndicadorDesempeno.objects.count(), 0)
