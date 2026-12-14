"""Metas de un funcionario específico: reemplazan, solo para esa persona, la meta de su cargo en un ítem.
Se ejecutan con: python manage.py test IndicadoresApp.test_meta_individual"""
from django.urls import reverse

from ActividadesApp.models import Actividad
from ActividadesApp.tests import BaseActividades
from AuditoriaApp.models import Auditoria
from IndicadoresApp.calculos import DatosMedicion, indicadores_usuario, seguimiento_usuario
from IndicadoresApp.models import MetaDesempeno, metas_para


class MetaIndividualTest(BaseActividades):

    def meta_individual(self, funcionario, valor):
        return MetaDesempeno.objects.create(valor_objetivo=valor, cargo=funcionario.cargo, item=self.datos['item'],
                                            periodo=self.datos['periodo'], usuario=funcionario)

    def validadas(self, funcionario, cantidad):
        for _ in range(cantidad):
            Actividad.objects.create(solicitud_problema='Visita', accion='Visita', item=self.datos['item'],
                                     periodo=self.datos['periodo'], usuario=funcionario, estado='VALIDADA',
                                     fecha_realizacion=self.hoy, territorio=self.territorio)

    # ----- Cálculo -----
    def test_la_meta_individual_reemplaza_la_del_cargo_solo_para_esa_persona(self):
        self.meta_individual(self.func, 5)  # la del cargo es 10 (crear_datos_base)
        periodo = self.datos['periodo']
        propio = indicadores_usuario(self.func, periodo, self.hoy)
        companero = indicadores_usuario(self.companero, periodo, self.hoy)
        self.assertEqual([i.meta.valor_objetivo for i in propio], [5])
        self.assertEqual([i.meta.valor_objetivo for i in companero], [10])  # el compañero sigue con la del cargo

    def test_el_avance_se_mide_contra_la_meta_individual(self):
        self.meta_individual(self.func, 5)
        self.validadas(self.func, 5)
        self.validadas(self.companero, 5)
        periodo = self.datos['periodo']
        propio = indicadores_usuario(self.func, periodo, self.hoy)[0]
        companero = indicadores_usuario(self.companero, periodo, self.hoy)[0]
        self.assertEqual(propio.cumplimiento, 100)   # 5 de 5
        self.assertEqual(companero.cumplimiento, 50)  # 5 de 10
        self.assertEqual(propio.meta.ponderador, companero.meta.ponderador)  # el ponderador es el del cargo

    def test_calculo_optimizado_y_consultas_directas_coinciden(self):
        self.meta_individual(self.func, 7)
        periodo = self.datos['periodo']
        datos = DatosMedicion(periodo)
        directa = list(metas_para(self.func.cargo_id, periodo, self.func.delegacion_id, self.func.pk))
        optimizada = datos.metas_de(self.func.cargo_id, self.func.delegacion_id, self.func.pk)
        self.assertEqual([m.pk for m in directa], [m.pk for m in optimizada])
        self.assertEqual(directa[0].valor_objetivo, 7)
        # Sin funcionario, la meta del cargo no cambia
        self.assertEqual(metas_para(self.func.cargo_id, periodo, self.func.delegacion_id)[0].valor_objetivo, 10)

    def test_si_cambia_de_cargo_la_meta_individual_deja_de_aplicarse(self):
        from UsuarioApp.models import Cargo
        self.meta_individual(self.func, 5)
        otro_cargo = Cargo.objects.create(codigo='OTRO', nombre='Otro cargo', area=self.func.cargo.area)
        self.func.cargo = otro_cargo
        self.func.save()
        self.assertEqual(indicadores_usuario(self.func, self.datos['periodo'], self.hoy), [])  # otro cargo, sin metas

    def test_una_meta_individual_completa_un_cargo_al_que_le_falta_la_general(self):
        MetaDesempeno.objects.filter(usuario__isnull=True).delete()  # el cargo queda sin meta
        periodo = self.datos['periodo']
        self.assertTrue(seguimiento_usuario(self.companero, periodo, self.hoy)['sin_medir'])
        self.meta_individual(self.func, 4)
        self.assertEqual(seguimiento_usuario(self.func, periodo, self.hoy)['sin_medir'], '')  # se mide con su meta

    # ----- Pantalla de metas -----
    def guardar(self, **datos):
        datos.setdefault('item', self.datos['item'].pk)
        datos.setdefault('valor_objetivo', 6)
        return self.client.post(reverse('indicadores:guardar_metas'), datos)

    def test_admin_asigna_una_meta_a_un_funcionario(self):
        self.entrar('11111111-1')
        self.guardar(funcionario=self.func.pk)
        meta = MetaDesempeno.objects.get(usuario=self.func)
        self.assertEqual((meta.cargo, meta.delegacion, meta.valor_objetivo), (self.func.cargo, None, 6))
        self.assertTrue(Auditoria.objects.filter(evento='CREACION', entidad='MetaDesempeno').exists())
        # La meta del cargo no se tocó
        self.assertEqual(MetaDesempeno.objects.get(usuario__isnull=True, delegacion__isnull=True).valor_objetivo, 10)

    def test_guardar_dos_veces_actualiza_en_vez_de_duplicar(self):
        self.entrar('11111111-1')
        self.guardar(funcionario=self.func.pk, valor_objetivo=6)
        self.guardar(funcionario=self.func.pk, valor_objetivo=8)
        self.assertEqual(list(MetaDesempeno.objects.filter(usuario=self.func).values_list('valor_objetivo', flat=True)), [8])

    def test_coordinador_tambien_asigna_y_el_delegado_no(self):
        self.entrar('22222222-2')
        self.guardar(funcionario=self.func.pk)
        self.assertTrue(MetaDesempeno.objects.filter(usuario=self.func).exists())
        MetaDesempeno.objects.filter(usuario=self.func).delete()
        self.entrar('33333333-3')
        self.guardar(funcionario=self.func.pk)
        self.assertFalse(MetaDesempeno.objects.filter(usuario=self.func).exists())

    def test_sin_funcionario_ni_cargo_se_rechaza(self):
        self.entrar('11111111-1')
        self.guardar()
        self.assertEqual(MetaDesempeno.objects.count(), 1)  # solo la de crear_datos_base

    def test_la_meta_individual_se_lista_aparte_y_en_mi_gestion(self):
        self.meta_individual(self.func, 5)
        self.entrar('11111111-1')
        administracion = self.client.get(reverse('users:administracion'), {'pestana': 'metas'})
        self.assertContains(administracion, 'Metas individuales (por funcionario)')
        self.entrar('55555555-5')
        mi_gestion = self.client.get(reverse('actividades:mi_gestion'), {'pestana': 'metas'})
        self.assertContains(mi_gestion, 'Meta individual')
