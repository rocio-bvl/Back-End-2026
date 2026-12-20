"""Plan de Pruebas Unitarias: casos borde del cálculo de indicadores (CP-CAL-008 a CP-CAL-019).

Se agregaron después de la prueba de mutación (mutmut) sobre IndicadoresApp/calculos.py: esa prueba introdujo errores
a propósito en el cálculo y algunos no los detectaba ninguna prueba. La causa principal: el semáforo solo se probaba en
sus extremos (0 % rojo y 100 % verde), y con la fórmula rota esos dos casos seguían dando el mismo color. Estas pruebas
revisan el tramo ámbar, los bordes de cada umbral, el mínimo, los empates del ranking, los cortes semanales y los
mensajes de un cargo que todavía no se mide y las ausencias registradas después de un corte semanal."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase
from django.utils import timezone

from ActividadesApp.models import Actividad
from IndicadoresApp.calculos import (DatosMedicion, cortes_semanales, ranking_cargo, seguimiento_usuario,
                                     tendencia_semanal)
from IndicadoresApp.models import Ausencia, MetaDesempeno, Periodo, Ponderacion
from UsuarioApp.models import Cargo, Catalogo, Delegacion
from UsuarioApp.tests import crear_datos_base, crear_usuario


class CalculosBordesTest(TestCase):
    """Periodo de prueba: 20 días computables, 10 transcurridos, así que hoy se espera el 50 %.
    La meta del ítem se sube a 1.000 actividades: cada actividad validada equivale a 0,1 % de avance, lo que permite
    llegar justo a los bordes de los umbrales (verde desde 100 % de lo esperado y ámbar desde 60 %)."""

    def setUp(self):
        self.datos = crear_datos_base()
        self.periodo = self.datos['periodo']
        MetaDesempeno.objects.filter(periodo=self.periodo).update(valor_objetivo=1000)
        self.func = crear_usuario('55555555-5', 'Funcionario', self.datos['delegacion'], self.datos['cargo'])
        self.hoy = timezone.localdate()

    def validadas(self, cantidad, usuario=None, **extra):
        Actividad.objects.bulk_create([
            Actividad(solicitud_problema='x', item=self.datos['item'], periodo=self.periodo,
                      usuario=usuario or self.func, estado='VALIDADA', **extra)
            for _ in range(cantidad)])

    def color_con(self, cantidad):
        Actividad.objects.all().delete()
        self.validadas(cantidad)
        return seguimiento_usuario(self.func, self.periodo, self.hoy)

    # ----- Semáforo: tramo ámbar y bordes de cada umbral -----
    def test_cp_cal_008_bordes_del_semaforo(self):
        # logrado = avance / esperado x 100. Esperado hoy: 50 %
        casos = [
            (290, 'ROJO'),   # avance 29,0 % -> logrado 58 %: bajo el umbral ámbar (60)
            (300, 'AMBAR'),  # avance 30,0 % -> logrado 60 %: justo en el umbral ámbar
            (400, 'AMBAR'),  # avance 40,0 % -> logrado 80 %: tramo ámbar
            (498, 'AMBAR'),  # avance 49,8 % -> logrado 99,6 %: a 0,4 puntos del verde, sigue ámbar
            (500, 'VERDE'),  # avance 50,0 % -> logrado 100 %: justo en el umbral verde
        ]
        for cantidad, esperado in casos:
            with self.subTest(actividades=cantidad):
                self.assertEqual(self.color_con(cantidad)['color'], esperado)

    def test_cp_cal_009_minimo_y_esperado(self):
        # Mínimo para no quedar en rojo = esperado x umbral ámbar = 50 % x 60 % = 30 %
        fila = seguimiento_usuario(self.func, self.periodo, self.hoy)
        self.assertEqual(fila['objetivo_hoy'], Decimal('50.0'))
        self.assertEqual(fila['minimo'], Decimal('30.0'))
        self.assertEqual(str(fila['minimo']), '30.0')  # la tabla del Semáforo lo muestra con un decimal
        # Si se cambia el umbral ámbar desde Administración, el mínimo cambia con él
        self.periodo.umbral_ambar = 80
        self.periodo.save()
        self.assertEqual(seguimiento_usuario(self.func, self.periodo, self.hoy)['minimo'], Decimal('40.0'))

    def test_cp_cal_010_antes_de_que_empiece_el_periodo(self):
        # Sin días transcurridos no se espera avance: no hay división por cero y nadie queda en rojo
        fila = seguimiento_usuario(self.func, self.periodo, self.periodo.fecha_inicio - timedelta(days=1))
        self.assertEqual(fila['objetivo_hoy'], Decimal('0'))
        self.assertEqual(fila['color'], 'VERDE')

    def test_cp_cal_011_datos_de_la_fila(self):
        fila = seguimiento_usuario(self.func, self.periodo, self.hoy)
        self.assertEqual(fila['area'], 'ORG COM')
        self.assertEqual(fila['responsable'], self.func.get_full_name())
        # Sin cargo: no tiene área ni se mide, pero la fila se muestra igual
        sin_cargo = crear_usuario('77777777-7', 'Funcionario', self.datos['delegacion'])
        fila = seguimiento_usuario(sin_cargo, self.periodo, self.hoy)
        self.assertEqual(fila['area'], '-')
        self.assertEqual(fila['sin_medir'], '')

    # ----- Ranking del cargo: empates -----
    def test_cp_cal_012_ranking_con_empate_en_el_primer_lugar(self):
        self.func.last_name = 'Alfa'
        self.func.save()
        beta = crear_usuario('66666666-6', 'Funcionario', self.datos['delegacion'], self.datos['cargo'])
        beta.last_name = 'Beta'
        beta.save()
        gamma = crear_usuario('88888888-8', 'Funcionario', None, self.datos['cargo'])  # sin delegación
        gamma.last_name = 'Gamma'
        gamma.save()
        self.validadas(20)
        self.validadas(20, usuario=beta)
        self.validadas(10, usuario=gamma)
        filas = ranking_cargo(self.func, self.periodo, self.hoy)
        self.assertEqual([(f['nombre'], f['lugar']) for f in filas],
                         [('Nombre Alfa', 1), ('Nombre Beta', 1), ('Nombre Gamma', 3)])
        self.assertEqual(filas[2]['delegacion'], 'Sin delegación')

    # ----- Cortes semanales de la tendencia -----
    def test_cp_cal_013_cortes_semanales(self):
        periodo = SimpleNamespace(fecha_inicio=date(2026, 1, 7), fecha_termino=date(2026, 3, 31))  # miércoles
        # Hoy es domingo: los domingos del periodo hasta hoy, sin repetir el de hoy
        self.assertEqual(cortes_semanales(periodo, date(2026, 1, 25)),
                         [date(2026, 1, 11), date(2026, 1, 18), date(2026, 1, 25)])
        # Hoy es martes: los domingos anteriores y hoy
        self.assertEqual(cortes_semanales(periodo, date(2026, 1, 20)),
                         [date(2026, 1, 11), date(2026, 1, 18), date(2026, 1, 20)])
        # Primer día del periodo: un solo corte, ese día
        self.assertEqual(cortes_semanales(periodo, date(2026, 1, 7)), [date(2026, 1, 7)])
        # Antes de que empiece: sin cortes
        self.assertEqual(cortes_semanales(periodo, date(2026, 1, 6)), [])

    def test_cp_cal_014_corte_cuenta_solo_hasta_ese_dia(self):
        # Sin fecha de realización, una actividad cuenta por su fecha de ingreso: la del mismo día del corte sí,
        # la del día siguiente no
        corte = self.hoy - timedelta(days=3)
        ingreso = lambda dia: timezone.make_aware(datetime.combine(dia, time(10, 0)))
        self.validadas(1, fecha=ingreso(corte))
        self.validadas(1, fecha=ingreso(corte + timedelta(days=1)))
        datos = DatosMedicion(self.periodo, hasta=corte)
        self.assertEqual(datos.avances.get((self.func.pk, self.datos['item'].pk)), 1)

    def test_cp_cal_015_tendencia_promedia_con_un_decimal(self):
        otro = crear_usuario('66666666-6', 'Funcionario', self.datos['delegacion'], self.datos['cargo'])
        self.validadas(333)  # 33,3 % de avance; el otro funcionario, 0 %
        ultimo = tendencia_semanal(self.periodo, self.hoy, [self.func, otro])[-1]
        self.assertEqual(ultimo['avance'], 16.6)  # (33,3 + 0) / 2 = 16,65, redondeado a un decimal
        self.assertEqual(ultimo['etiqueta'], self.hoy.strftime('%d/%m'))
        self.assertEqual(ultimo['esperado'], 50.0)

    # ----- Cargo que todavía no se mide -----
    def test_cp_cal_016_mensajes_de_cargo_sin_medir(self):
        incompleto = Cargo.objects.create(codigo='INC', nombre='Ponderación incompleta')
        Ponderacion.objects.create(ponderador=60, cargo=incompleto, item=self.datos['item'], periodo=self.periodo)
        sin_metas = Cargo.objects.create(codigo='SMT', nombre='Sin metas')
        for item_id in (2, 3):
            Ponderacion.objects.create(ponderador=50, cargo=sin_metas, item=Catalogo.objects.get(pk=item_id),
                                       periodo=self.periodo)
        datos = DatosMedicion(self.periodo)
        self.assertRegex(datos.estado(incompleto.pk),
                         r'^La ponderación de este cargo suma 60(\.0+)?% y debe sumar 100%: todavía no se mide\.$')
        self.assertEqual(datos.estado(sin_metas.pk),
                         'Falta la meta de: Visitas, Fiscalizaciones. Este cargo todavía no se mide.')
        self.assertEqual(datos.estado(self.datos['cargo'].pk), '')

    # ----- Ausencias en la tendencia: cada semana se mide con lo que el sistema sabía ese día -----
    def test_cp_cal_017_ausencia_registrada_despues_del_corte(self):
        corte = self.hoy - timedelta(days=3)
        registro = lambda dia: timezone.make_aware(datetime.combine(dia, time(9, 0)))
        inicio = self.periodo.fecha_inicio
        # 2 días de vacaciones registrados antes del corte; 3 días de licencia registrados después
        Ausencia.objects.create(usuario=self.func, tipo='VACACIONES', desde=inicio, hasta=inicio + timedelta(days=1),
                                fecha_registro=registro(corte - timedelta(days=1)))
        Ausencia.objects.create(usuario=self.func, tipo='LICENCIA', desde=inicio + timedelta(days=2),
                                hasta=inicio + timedelta(days=4), fecha_registro=registro(corte + timedelta(days=1)))
        meta = MetaDesempeno.objects.get(periodo=self.periodo)
        en_el_corte = DatosMedicion(self.periodo, hasta=corte).indicador(self.func, meta, corte)
        self.assertEqual(en_el_corte.dias_ausencia(), 2)
        hoy = DatosMedicion(self.periodo).indicador(self.func, meta, self.hoy)
        self.assertEqual(hoy.dias_ausencia(), 5)

    # ----- Casos que la segunda revisión de la mutación mostró sin cubrir -----
    def test_cp_cal_018_ranking_omite_solo_a_quien_no_se_mide(self):
        # Meta solo para Las Compañías (sin meta general): quien está en Rural no se mide y no entra al ranking,
        # pero los que vienen después de él en la lista sí entran
        MetaDesempeno.objects.filter(periodo=self.periodo).update(delegacion=self.datos['delegacion'])
        rural = crear_usuario('88888888-8', 'Funcionario', Delegacion.objects.get(nombre='RURAL'), self.datos['cargo'])
        despues = crear_usuario('66666666-6', 'Funcionario', self.datos['delegacion'], self.datos['cargo'])
        ids = [f['id'] for f in ranking_cargo(self.func, self.periodo, self.hoy)]
        self.assertNotIn(rural.pk, ids)
        self.assertCountEqual(ids, [self.func.pk, despues.pk])

    def test_cp_cal_019_periodo_largo_primer_dia(self):
        # En un periodo de 200 días, el primer día se espera 0,5 %. Sin avance, el logrado es 0 %: rojo
        hoy = self.hoy
        largo = Periodo.objects.create(nombre='Largo', fecha_inicio=hoy, fecha_termino=hoy + timedelta(days=199),
                                       dias_computables=200)
        Ponderacion.objects.create(ponderador=100, cargo=self.datos['cargo'], item=self.datos['item'], periodo=largo)
        MetaDesempeno.objects.create(valor_objetivo=10, cargo=self.datos['cargo'], item=self.datos['item'], periodo=largo)
        fila = seguimiento_usuario(self.func, largo, hoy)
        self.assertEqual(fila['objetivo_hoy'], Decimal('0.5'))
        self.assertEqual(fila['color'], 'ROJO')
