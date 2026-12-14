"""Sincronización: cada cambio (actividad, Tubo, evidencia, validación, encargado, meta) queda en la base y se ve igual
en todas las pantallas y para todos los usuarios que corresponde. Incluye pruebas de concurrencia: dos personas
haciendo cambios sobre el mismo registro al mismo tiempo (antes: deadlocks, errores 500, duplicados o cambios
perdidos). Se ejecutan con: python manage.py test ActividadesApp.test_sincronizacion"""
import threading
from datetime import timedelta

from django.db import connections
from django.test import Client, TransactionTestCase
from django.urls import reverse

from ActividadesApp.models import Actividad, Evidencia, Solicitante, Validacion
from ActividadesApp.tests import BaseActividades
from AuditoriaApp.models import Auditoria
from IndicadoresApp.models import MetaDesempeno


class FlujoSincronizadoTest(BaseActividades):
    """Un mismo dato, visto desde cada pantalla y cada rol, después de cada paso."""

    def ver(self, rut, url, **params):
        self.entrar(rut)
        return self.client.get(url, params)

    def ids_mi_gestion(self, rut):
        return {a['id'] for a in self.ver(rut, reverse('actividades:mi_gestion')).context['mis_actividades']}

    def ids_delegacion(self, rut):
        respuesta = self.ver(rut, reverse('actividades:mi_gestion'))
        return {a['id'] for a in respuesta.context['actividades_delegacion']}

    def ids_tubo(self, rut):
        return {a['id'] for a in self.ver(rut, reverse('actividades:tubo_trabajo')).context['actividades']}

    def ids_verificacion(self, rut):
        respuesta = self.ver(rut, reverse('actividades:verificacion'))
        return {e['actividad_id'] for e in respuesta.context['evidencias_pendientes']}

    def avance_mi_gestion(self, rut):
        metas = self.ver(rut, reverse('actividades:mi_gestion')).context['metas']
        return {m['item_nombre']: m['avance_actual'] for m in metas}

    def avance_semaforo(self, usuario):
        filas = self.ver('11111111-1', reverse('indicadores:semaforo')).context['seguimiento']
        return next(f['avance_logrado'] for f in filas if f['id'] == usuario.pk)

    def avance_resumen(self):
        comisiones = self.ver('33333333-3', reverse('indicadores:resumen_delegacion')).context['comisiones']
        return {c['nombre']: c['avance'] for c in comisiones}

    def registrar_y_validar(self, actividad, rechazar_primero=False):
        self.entrar('55555555-5')
        self.client.post(reverse('actividades:registrar_evidencia', args=[actividad.pk]), {'comentario': ''})
        if rechazar_primero:
            evidencia = Evidencia.objects.filter(actividad=actividad).latest('pk')
            self.entrar('33333333-3')
            self.client.post(reverse('actividades:validar_evidencia', args=[evidencia.pk]),
                             {'decision': 'RECHAZAR', 'observacion': 'Falta la foto'})
            self.entrar('55555555-5')
            self.client.post(reverse('actividades:registrar_evidencia', args=[actividad.pk]), {'comentario': ''})
        evidencia = Evidencia.objects.filter(actividad=actividad).latest('pk')
        self.entrar('33333333-3')
        self.client.post(reverse('actividades:validar_evidencia', args=[evidencia.pk]),
                         {'decision': 'APROBAR', 'otorga_puntaje': 'SI'})

    def test_actividad_registrada_se_ve_en_cada_pantalla_y_rol(self):
        self.entrar('55555555-5')
        self.registrar(fecha_realizacion=(self.hoy + timedelta(days=3)).isoformat())
        actividad = Actividad.objects.get()
        self.assertEqual((actividad.usuario, actividad.estado), (self.func, 'PROGRAMADA'))
        self.assertIn(actividad.pk, self.ids_mi_gestion('55555555-5'))
        self.assertIn(actividad.pk, self.ids_delegacion('33333333-3'))      # su Delegado
        self.assertIn(actividad.pk, self.ids_delegacion('11111111-1'))      # el Admin
        self.assertNotIn(actividad.pk, self.ids_delegacion('44444444-4'))   # el Delegado de otra delegación no
        self.assertNotIn(actividad.pk, self.ids_mi_gestion('77777777-7'))   # un compañero no la tiene como suya

    def test_actividad_del_tubo_se_ve_en_el_tubo_de_cada_rol(self):
        self.entrar('55555555-5')
        self.registrar(tubo=True)
        actividad = Actividad.objects.get()
        self.assertEqual(actividad.estado, 'EN_TUBO')
        for rut in ('55555555-5', '33333333-3', '11111111-1'):
            self.assertIn(actividad.pk, self.ids_tubo(rut), rut)
        self.assertNotIn(actividad.pk, self.ids_tubo('44444444-4'))

    def test_evidencia_y_validacion_actualizan_todas_las_pantallas(self):
        actividad = self.crear(dias=0)
        antes = self.avance_mi_gestion('55555555-5')
        self.entrar('55555555-5')
        self.client.post(reverse('actividades:registrar_evidencia', args=[actividad.pk]), {'comentario': ''})
        self.assertIn(actividad.pk, self.ids_verificacion('33333333-3'))
        self.assertIn(actividad.pk, self.ids_verificacion('11111111-1'))
        evidencia = Evidencia.objects.get(actividad=actividad)
        self.entrar('33333333-3')
        self.client.post(reverse('actividades:validar_evidencia', args=[evidencia.pk]),
                         {'decision': 'APROBAR', 'otorga_puntaje': 'SI'})
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'VALIDADA')
        self.assertNotIn(actividad.pk, self.ids_verificacion('33333333-3'))
        item = self.datos['item'].nombre
        self.assertEqual(self.avance_mi_gestion('55555555-5')[item], antes[item] + 1)
        self.assertEqual(self.avance_resumen()[item], 1)
        self.assertGreater(self.avance_semaforo(self.func), 0)

    def test_aprobada_despues_de_un_rechazo_suma_en_todas_las_pantallas(self):
        """Antes no sumaba en ninguna: el rechazo anterior (otorga_puntaje=False) la descontaba."""
        actividad = self.crear(dias=0)
        self.registrar_y_validar(actividad, rechazar_primero=True)
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'VALIDADA')
        item = self.datos['item'].nombre
        self.assertEqual(self.avance_mi_gestion('55555555-5')[item], 1)
        self.assertEqual(self.avance_resumen()[item], 1)
        self.assertGreater(self.avance_semaforo(self.func), 0)

    def test_cambio_de_encargado_mueve_la_actividad_y_su_avance(self):
        actividad = self.crear(dias=0)
        self.entrar('33333333-3')
        self.client.post(reverse('actividades:asignar_encargado', args=[actividad.pk]), {'encargado': self.companero.pk})
        self.assertIn(actividad.pk, self.ids_mi_gestion('77777777-7'))
        self.entrar('77777777-7')
        self.client.post(reverse('actividades:registrar_evidencia', args=[actividad.pk]), {'comentario': ''})
        evidencia = Evidencia.objects.get(actividad=actividad)
        self.entrar('33333333-3')
        self.client.post(reverse('actividades:validar_evidencia', args=[evidencia.pk]),
                         {'decision': 'APROBAR', 'otorga_puntaje': 'SI'})
        item = self.datos['item'].nombre
        self.assertEqual(self.avance_mi_gestion('77777777-7')[item], 1)  # suma para el encargado...
        self.assertEqual(self.avance_mi_gestion('55555555-5')[item], 0)  # ...no para quien la registró
        self.assertEqual(self.avance_resumen()[item], 1)                 # y una sola vez en el equipo

    def test_meta_modificada_se_ve_en_todas_las_pantallas(self):
        meta = MetaDesempeno.objects.get()
        self.entrar('11111111-1')
        self.client.post(reverse('indicadores:guardar_metas'),
                         {'cargo': meta.cargo_id, 'item': meta.item_id, 'valor_objetivo': 25})
        self.assertEqual(MetaDesempeno.objects.count(), 1)  # se actualizó, no se duplicó
        self.assertEqual(MetaDesempeno.objects.get().valor_objetivo, 25)
        metas = self.ver('55555555-5', reverse('actividades:mi_gestion')).context['metas']
        self.assertEqual(metas[0]['meta_trimestre'], 25)
        comisiones = self.ver('33333333-3', reverse('indicadores:resumen_delegacion')).context['comisiones']
        self.assertEqual(comisiones[0]['meta'], 25 * 2)  # dos funcionarios del cargo en la delegación

    def test_admin_registra_para_un_funcionario_y_lo_ven_el_y_su_delegado(self):
        self.entrar('11111111-1')
        self.registrar(encargado=str(self.func.pk))
        actividad = Actividad.objects.get()
        self.assertIn(actividad.pk, self.ids_mi_gestion('55555555-5'))
        self.assertIn(actividad.pk, self.ids_verificacion('33333333-3'))

    def test_al_cambiarse_de_delegacion_lo_anterior_queda_en_la_antigua(self):
        antigua = self.crear(dias=0)
        self.assertEqual(antigua.delegacion, self.datos['delegacion'])
        self.entrar('55555555-5')
        self.client.post(reverse('actividades:registrar_evidencia', args=[antigua.pk]), {'comentario': ''})
        self.func.delegacion = self.rural  # se cambia de delegación
        self.func.save()
        self.entrar('55555555-5')
        self.registrar(territorio=self.territorio_rural.pk, fecha_realizacion=(self.hoy + timedelta(days=2)).isoformat())
        nueva = Actividad.objects.latest('pk')
        self.assertEqual(nueva.delegacion, self.rural)
        antigua.refresh_from_db()
        self.assertEqual(antigua.delegacion, self.datos['delegacion'])  # no se movió
        # La antigua la ven y la validan en Las Compañías; la nueva, en Rural
        self.assertIn(antigua.pk, self.ids_delegacion('33333333-3'))
        self.assertNotIn(nueva.pk, self.ids_delegacion('33333333-3'))
        self.assertIn(nueva.pk, self.ids_delegacion('44444444-4'))
        self.assertNotIn(antigua.pk, self.ids_delegacion('44444444-4'))
        self.assertIn(antigua.pk, self.ids_verificacion('33333333-3'))
        self.assertNotIn(antigua.pk, self.ids_verificacion('44444444-4'))
        evidencia = Evidencia.objects.get(actividad=antigua)
        self.entrar('33333333-3')
        self.client.post(reverse('actividades:validar_evidencia', args=[evidencia.pk]),
                         {'decision': 'APROBAR', 'otorga_puntaje': 'SI'})
        antigua.refresh_from_db()
        self.assertEqual(antigua.estado, 'VALIDADA')
        self.assertEqual(self.avance_resumen()[self.datos['item'].nombre], 1)  # suma en la antigua
        self.assertIn(antigua.pk, self.ids_mi_gestion('55555555-5'))  # el funcionario sigue viendo las suyas

    def test_las_pantallas_con_sesion_no_quedan_en_la_cache_del_navegador(self):
        """Con "Atrás" el navegador no debe mostrar una versión vieja (sin el cambio recién guardado)."""
        respuesta = self.ver('55555555-5', reverse('actividades:mi_gestion'))
        self.assertIn('no-store', respuesta['Cache-Control'])


# ---------------------------------------------------------------------------
# Concurrencia: dos peticiones a la vez sobre el mismo registro (hilos con su propia conexión a MySQL)
# ---------------------------------------------------------------------------
RONDAS = 6


def en_paralelo(*tareas):
    """Ejecuta las tareas al mismo tiempo (una barrera las suelta juntas). Devuelve los códigos HTTP."""
    barrera, codigos = threading.Barrier(len(tareas)), []

    def correr(tarea):
        try:
            barrera.wait()
            codigos.append(tarea().status_code)
        finally:
            connections.close_all()
    hilos = [threading.Thread(target=correr, args=(t,)) for t in tareas]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join()
    return codigos


class ConcurrenciaTest(TransactionTestCase):
    def setUp(self):
        self.b = BaseActividades()
        self.b.setUp()

    def cliente(self, usuario):
        cliente = Client(raise_request_exception=False)
        cliente.force_login(usuario)
        return cliente

    def test_dos_verificadores_a_la_vez_una_sola_validacion_y_sin_errores(self):
        b = self.b
        for _ in range(RONDAS):
            actividad = b.crear()
            evidencia = Evidencia.objects.create(actividad=actividad, comentario='Hecho', version=1)
            actividad.sincronizar_estado()
            delegado, admin = self.cliente(b.delegado), self.cliente(b.admin)
            url = reverse('actividades:validar_evidencia', args=[evidencia.pk])
            codigos = en_paralelo(lambda: delegado.post(url, {'decision': 'APROBAR', 'otorga_puntaje': 'SI'}),
                                  lambda: admin.post(url, {'decision': 'RECHAZAR', 'observacion': 'No'}))
            self.assertNotIn(500, codigos)
            self.assertEqual(Validacion.objects.filter(evidencia=evidencia).count(), 1)
            evidencia.refresh_from_db()
            actividad.refresh_from_db()
            esperado = {'APROBADA': 'VALIDADA', 'RECHAZADA': 'RECHAZADA'}[evidencia.estado_revision]
            self.assertEqual(actividad.estado, esperado)  # actividad y evidencia dicen lo mismo

    def test_encargado_y_evidencia_a_la_vez_no_se_pisan(self):
        b = self.b
        for _ in range(RONDAS):
            actividad = b.crear()
            funcionario, delegado = self.cliente(b.func), self.cliente(b.delegado)
            codigos = en_paralelo(
                lambda: funcionario.post(reverse('actividades:registrar_evidencia', args=[actividad.pk]), {'comentario': ''}),
                lambda: delegado.post(reverse('actividades:asignar_encargado', args=[actividad.pk]),
                                      {'encargado': b.companero.pk}))
            self.assertNotIn(500, codigos)
            actividad.refresh_from_db()
            self.assertEqual(actividad.estado, 'EVIDENCIA_INGRESADA')
            # Si la asignación alcanzó a entrar (quedó en la auditoría), el encargado debe seguir guardado: antes la
            # evidencia lo borraba. Si llegó después de la evidencia, se rechaza (ya no está pendiente) y no se audita
            asignado = Auditoria.objects.filter(entidad='Actividad', id_entidad=str(actividad.pk),
                                                valor_nuevo__startswith='encargado=').exists()
            self.assertEqual(actividad.encargado, b.companero if asignado else None)

    def test_misma_meta_individual_a_la_vez_no_se_duplica(self):
        b = self.b
        for _ in range(RONDAS):
            MetaDesempeno.objects.filter(usuario__isnull=False).delete()
            admin, coordinador = self.cliente(b.admin), self.cliente(b.coordinador)
            url = reverse('indicadores:guardar_metas')
            codigos = en_paralelo(lambda: admin.post(url, {'funcionario': b.func.pk, 'item': 1, 'valor_objetivo': 4}),
                                  lambda: coordinador.post(url, {'funcionario': b.func.pk, 'item': 1, 'valor_objetivo': 6}))
            self.assertNotIn(500, codigos)
            self.assertEqual(MetaDesempeno.objects.filter(usuario=b.func).count(), 1)

    def test_mismo_solicitante_nuevo_a_la_vez_sin_error(self):
        b = self.b
        for i in range(RONDAS):
            rut = ['15000000-9', '15000001-7', '15000002-5', '15000003-3', '15000004-1', '15000005-K'][i]

            def registrar(cliente):
                return cliente.post(reverse('actividades:actividad_crear'), {
                    'solicitud_problema': 'Poda', 'accion': 'Inspección', 'item': '1', 'territorio': b.territorio.pk,
                    'fecha_realizacion': (b.hoy + timedelta(days=3)).isoformat(), 'rut_solicitante': rut,
                    'nombre_solicitante': 'Ana Soto', 'telefono_solicitante': '912345678', 'agregar_solicitante': 'True'})
            funcionario, companero = self.cliente(b.func), self.cliente(b.companero)
            codigos = en_paralelo(lambda: registrar(funcionario), lambda: registrar(companero))
            self.assertNotIn(500, codigos)
            self.assertEqual(Solicitante.objects.filter(rut=rut).count(), 1)
            self.assertEqual(Actividad.objects.filter(solicitante__rut=rut).count(), 2)  # las dos quedaron
