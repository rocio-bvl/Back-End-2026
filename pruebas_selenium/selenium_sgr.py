"""Plan de pruebas de sistema del SGR con Selenium: funcionales, de seguridad y de regresión.
La compatibilidad se prueba ejecutando esta misma suite en Chrome, Edge y Firefox (variable NAVEGADOR).

Ejecutar (desde la carpeta del proyecto, con el entorno virtual activo):
    python manage.py test pruebas_selenium --pattern="selenium_*.py"
Un solo caso:
    python manage.py test pruebas_selenium.selenium_sgr.FuncionalesTest.test_cp_sel_001_login_correcto --pattern="selenium_*.py"
"""
from datetime import timedelta

from django.urls import reverse
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC

from ActividadesApp.models import Actividad, Evidencia, Validacion
from IndicadoresApp.models import MetaDesempeno
from pruebas_selenium.base import PruebaSelenium, caso


class FuncionalesTest(PruebaSelenium):
    """Flujos completos por rol, tal como los hace cada usuario en el navegador."""

    @caso('CP-SEL-001', 'Inicio de sesión con credenciales válidas', 'Funcional')
    def test_cp_sel_001_login_correcto(self):
        self.entrar('55555555-5')
        self.esperar(EC.url_contains('/actividades/'))
        self.esperar_texto('Mis actividades')

    @caso('CP-SEL-002', 'Inicio de sesión con contraseña incorrecta', 'Funcional')
    def test_cp_sel_002_login_incorrecto(self):
        self.entrar('55555555-5', clave='Incorrecta123!')
        self.esperar_texto('Rut o contraseña incorrectos')
        self.assertIn('/usuarios/login/', self.navegador.current_url)

    @caso('CP-SEL-003', 'Funcionario registra una actividad realizada hoy', 'Funcional')
    def test_cp_sel_003_registrar_actividad_realizada(self):
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_crear'))
        self.completar_actividad('Poda de árbol en calle Los Pinos', fecha=self.base.hoy)
        self.clic_boton('Registrar Actividad')
        self.esperar_texto('Queda a la espera de su validación')
        actividad = Actividad.objects.get()
        self.assertEqual((actividad.usuario, actividad.estado), (self.base.func, 'EVIDENCIA_INGRESADA'))
        self.assertIn(actividad.folio(), self.texto_pantalla())

    @caso('CP-SEL-004', 'Funcionario registra un compromiso con fecha futura', 'Funcional')
    def test_cp_sel_004_registrar_compromiso(self):
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_crear'))
        self.completar_actividad('Reunión con junta de vecinos', fecha=self.base.hoy + timedelta(days=3))
        self.clic_boton('Programar actividad')
        self.esperar_texto('programada para el')
        self.assertEqual(Actividad.objects.get().estado, 'PROGRAMADA')

    @caso('CP-SEL-005', 'Funcionario agrega una actividad al Tubo de Trabajo', 'Funcional')
    def test_cp_sel_005_agregar_al_tubo(self):
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_crear_tubo'))
        self.completar_actividad('Gestión de luminaria con empresa externa')
        self.clic_boton('Agregar al Tubo')
        self.esperar_texto('agregada al Tubo de Trabajo')
        actividad = Actividad.objects.get()
        self.assertEqual(actividad.estado, 'EN_TUBO')
        self.assertIn(actividad.folio(), self.texto_pantalla())  # la tabla del Tubo ya la muestra

    @caso('CP-SEL-006', 'Funcionario marca un compromiso como realizado (evidencia)', 'Funcional')
    def test_cp_sel_006_registrar_evidencia(self):
        actividad = self.base.crear(dias=2)
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_detalle', args=[actividad.pk]))
        self.navegador.find_element(By.ID, 'id_imagen').send_keys(self.foto())
        self.escribir('id_comentario', 'Reunión realizada con la junta de vecinos')
        self.clic_boton('Marcar como realizada')
        self.esperar_texto('espera la validación del Delegado')
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'EVIDENCIA_INGRESADA')

    def evidencia_pendiente(self, usuario=None):
        actividad = self.base.crear(dias=0, usuario=usuario)
        evidencia = Evidencia.objects.create(actividad=actividad, comentario='Hecho', version=1)
        actividad.sincronizar_estado()
        return actividad, evidencia

    def abrir_verificacion(self, evidencia):
        self.ir(reverse('actividades:verificacion') + f'?evidencia_id={evidencia.pk}')
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, 'button[name="decision"]')))

    @caso('CP-SEL-007', 'Delegado aprueba una evidencia y el avance del funcionario sube', 'Funcional')
    def test_cp_sel_007_aprobar_evidencia(self):
        actividad, evidencia = self.evidencia_pendiente()
        self.entrar_y_esperar('33333333-3')
        self.abrir_verificacion(evidencia)
        self.clic('#puntaje_si')
        self.clic('button[name="decision"][value="APROBAR"]')
        self.esperar_texto('validada: queda completada')
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'VALIDADA')
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:mi_gestion') + '?pestana=metas')
        self.esperar_texto('META TRIMESTRE')
        self.assertEqual(self.celda_meta(3), '1')  # columna AVANCE  # columna AVANCE

    @caso('CP-SEL-008', 'Delegado rechaza una evidencia con observación', 'Funcional')
    def test_cp_sel_008_rechazar_evidencia(self):
        actividad, evidencia = self.evidencia_pendiente()
        self.entrar_y_esperar('33333333-3')
        self.abrir_verificacion(evidencia)
        self.navegador.find_element(By.NAME, 'observacion').send_keys('La foto no corresponde al lugar')
        self.clic('button[name="decision"][value="RECHAZAR"]')
        self.esperar_texto('rechazada: el funcionario debe agregarla de nuevo')
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'RECHAZADA')
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_detalle', args=[actividad.pk]))
        self.esperar_texto('La foto no corresponde al lugar')  # el funcionario ve el motivo

    @caso('CP-SEL-009', 'Delegado asigna otro encargado desde el detalle', 'Funcional')
    def test_cp_sel_009_asignar_encargado(self):
        actividad = self.base.crear(dias=4)
        self.entrar_y_esperar('33333333-3')
        self.ir(reverse('actividades:actividad_detalle', args=[actividad.pk]))
        self.esperar_texto('Asignar encargado')
        select = self.navegador.find_element(By.CSS_SELECTOR, 'form[action$="/encargado/"] select[name="encargado"]')
        self.navegador.execute_script("arguments[0].value = arguments[1];", select, str(self.base.companero.pk))
        self.clic('form[action$="/encargado/"] button[type="submit"]')
        self.esperar_texto(f'queda a cargo de {actividad.folio()}')
        actividad.refresh_from_db()
        self.assertEqual(actividad.encargado, self.base.companero)
        self.entrar_y_esperar('77777777-7')  # el nuevo encargado la tiene en Mi Gestión
        self.esperar_texto(actividad.folio())

    @caso('CP-SEL-010', 'Administrador registra una actividad para un funcionario', 'Funcional')
    def test_cp_sel_010_admin_registra_para_funcionario(self):
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('actividades:actividad_crear'))
        self.esperar_texto('Funcionario que realizará la actividad')
        self.completar_actividad('Operativo de limpieza', fecha=self.base.hoy + timedelta(days=2))
        self.clic('#abrir_encargado')
        self.clic(f'#panel_encargado [data-id="{self.base.func.pk}"]')
        self.clic_boton('Programar actividad')
        self.esperar_texto('programada para el')
        actividad = Actividad.objects.get()
        self.assertEqual((actividad.usuario, actividad.delegacion), (self.base.func, self.datos['delegacion']))

    @caso('CP-SEL-011', 'Administrador asigna una meta individual a un funcionario', 'Funcional')
    def test_cp_sel_011_meta_individual(self):
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('users:administracion') + '?pestana=metas')
        self.esperar(EC.presence_of_element_located((By.ID, 'meta_funcionario')))
        self.valor('meta_funcionario', str(self.base.func.pk))
        self.navegador.execute_script("document.getElementById('meta_funcionario').dispatchEvent(new Event('change'));")
        self.valor('meta_item', str(self.datos['item'].pk))
        self.escribir('meta_valor', '6')
        self.clic('form[action$="/metas/guardar/"] button[type="submit"]')
        self.esperar_texto('Metas individuales (por funcionario)')
        self.assertTrue(MetaDesempeno.objects.filter(usuario=self.base.func, valor_objetivo=6).exists())
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:mi_gestion') + '?pestana=metas')
        self.esperar_texto('Meta individual')

    @caso('CP-SEL-012', 'Coordinador modifica la meta del cargo y el funcionario ve el nuevo valor', 'Funcional')
    def test_cp_sel_012_modificar_meta_cargo(self):
        meta = MetaDesempeno.objects.get()
        self.entrar_y_esperar('22222222-2')
        self.ir(reverse('indicadores:meta_editar', args=[meta.pk]))
        self.esperar(EC.presence_of_element_located((By.NAME, 'valor_objetivo')))
        campo = self.navegador.find_element(By.NAME, 'valor_objetivo')
        campo.clear()
        campo.send_keys('25')
        self.clic('main form button[type="submit"]')
        self.esperar(lambda n: MetaDesempeno.objects.get(pk=meta.pk).valor_objetivo == 25)
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:mi_gestion') + '?pestana=metas')
        self.esperar_texto('META TRIMESTRE')
        self.assertEqual(self.celda_meta(2), '25')  # columna META TRIMESTRE

    @caso('CP-SEL-013', 'Semáforo muestra a los funcionarios de la delegación', 'Funcional')
    def test_cp_sel_013_semaforo(self):
        self.entrar_y_esperar('11111111-1')
        self.ir(reverse('indicadores:semaforo'))
        self.esperar_texto(self.base.func.get_full_name())

    @caso('CP-SEL-058', 'Tubo de Trabajo: el funcionario sube un avance y el Delegado lo aprueba y cierra la actividad', 'Funcional')
    def test_cp_sel_058_tubo_avance_y_cierre(self):
        actividad = self.base.crear(estado='EN_TUBO')
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_detalle', args=[actividad.pk]))
        self.navegador.find_element(By.ID, 'id_imagen').send_keys(self.foto())
        self.clic_boton('Agregar avance')
        self.esperar_texto('sigue en el Tubo')
        avance = actividad.avances().get()
        self.entrar_y_esperar('33333333-3')
        self.ir(reverse('actividades:verificacion') + f'?evidencia_id={avance.pk}')
        self.esperar_texto('Avance del Tubo de Trabajo')
        self.clic('button[name="decision"][value="APROBAR"]')
        self.esperar_texto('aprobado')
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, 'EN_TUBO')  # aprobar un avance no la cierra
        self.ir(reverse('actividades:actividad_detalle', args=[actividad.pk]))
        self.clic('#cierre_si')
        self.clic_boton('Cerrar como realizada')
        self.esperar_texto('cerrada como realizada')
        actividad.refresh_from_db()
        self.assertEqual((actividad.estado, actividad.estado_tubo), ('VALIDADA', 'REALIZADO'))


class SeguridadTest(PruebaSelenium):
    """Control de acceso desde el navegador: lo que un usuario NO debe poder ver ni hacer."""

    @caso('CP-SEL-014', 'Sin sesión, una pantalla interna redirige al inicio de sesión', 'Seguridad')
    def test_cp_sel_014_sin_sesion(self):
        self.ir(reverse('actividades:mi_gestion'))
        self.esperar(EC.url_contains('/usuarios/login/'))

    @caso('CP-SEL-015', 'Funcionario no puede abrir Administración escribiendo la URL', 'Seguridad')
    def test_cp_sel_015_funcionario_sin_administracion(self):
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('users:administracion'))
        self.esperar_texto('No tienes permisos para acceder')
        self.assertNotIn('/administracion', self.navegador.current_url)

    @caso('CP-SEL-016', 'Funcionario no puede ver una actividad de otra delegación', 'Seguridad')
    def test_cp_sel_016_actividad_de_otra_delegacion(self):
        ajena = self.base.crear(usuario=self.base.otro, territorio=self.base.territorio_rural)
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:actividad_detalle', args=[ajena.pk]))
        self.esperar_texto('No tienes permisos para acceder')
        self.assertNotIn('Reparar luminaria', self.texto_pantalla())

    @caso('CP-SEL-017', 'Funcionario no puede asignar su actividad a otro funcionario', 'Seguridad')
    def test_cp_sel_017_funcionario_sin_selector_encargado(self):
        self.entrar_y_esperar('55555555-5')
        for ruta in (reverse('actividades:actividad_crear'), reverse('actividades:actividad_crear_tubo')):
            self.ir(ruta)
            self.esperar(EC.presence_of_element_located((By.ID, 'id_solicitud_problema')))
            self.assertEqual(self.navegador.find_elements(By.ID, 'abrir_encargado'), [])

    @caso('CP-SEL-018', 'Cinco intentos fallidos bloquean la IP desde ese equipo', 'Seguridad')
    def test_cp_sel_018_bloqueo_por_intentos(self):
        for _ in range(4):
            self.entrar('55555555-5', clave='Incorrecta123!')
            # Se espera la respuesta del servidor (el mensaje de error), no solo el formulario: si no, el intento
            # siguiente puede salir antes de que el anterior quede registrado
            self.esperar_texto('Rut o contraseña incorrectos')
        self.entrar('55555555-5', clave='Incorrecta123!')  # quinto fallo: alcanza el límite de django-axes
        # La respuesta puede ser el formulario con error (200) o ya la pantalla de bloqueo (429)
        self.esperar(lambda n: any(t in n.find_element(By.TAG_NAME, 'body').text
                                   for t in ('Rut o contraseña incorrectos', 'Demasiados intentos fallidos')))
        self.entrar('55555555-5')  # ahora con la contraseña correcta: django-axes responde 429
        self.esperar_texto('Demasiados intentos fallidos')
        self.assertIn('/usuarios/login/', self.navegador.current_url)

    @caso('CP-SEL-019', 'Después de cerrar sesión, "Atrás" no muestra datos', 'Seguridad')
    def test_cp_sel_019_atras_despues_de_cerrar_sesion(self):
        self.entrar_y_esperar('55555555-5')
        self.esperar_texto('Mis actividades')
        self.navegador.execute_script("document.querySelector('form[action$=\"/logout/\"]').submit();")
        self.esperar(EC.url_contains('/usuarios/login/'))
        self.navegador.back()
        self.esperar(EC.url_contains('/usuarios/login/'))  # la página se pide de nuevo y sin sesión vuelve al login
        self.assertNotIn('Mis actividades', self.texto_pantalla())


class RegresionTest(PruebaSelenium):
    """Defectos ya corregidos: si vuelven a aparecer después de un cambio, estas pruebas fallan."""

    @caso('CP-SEL-020', 'Actividad aprobada después de un rechazo suma avance', 'Regresión')
    def test_cp_sel_020_aprobada_tras_rechazo_suma(self):
        actividad = self.base.crear(dias=0)
        evidencia = Evidencia.objects.create(actividad=actividad, comentario='Hecho', version=1)
        actividad.sincronizar_estado()
        Validacion.objects.create(evidencia=evidencia, decision='RECHAZAR', observacion='Falta foto',
                                  verificador=self.base.delegado, otorga_puntaje=False)
        evidencia.estado_revision = 'RECHAZADA'
        evidencia.save()
        actividad.sincronizar_estado()
        nueva = Evidencia.objects.create(actividad=actividad, comentario='Ahora con detalle', version=2)
        actividad.sincronizar_estado()
        self.entrar_y_esperar('33333333-3')
        self.ir(reverse('actividades:verificacion') + f'?evidencia_id={nueva.pk}')
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, 'button[name="decision"]')))
        self.clic('#puntaje_si')
        self.clic('button[name="decision"][value="APROBAR"]')
        self.esperar_texto('validada: queda completada')
        self.entrar_y_esperar('55555555-5')
        self.ir(reverse('actividades:mi_gestion') + '?pestana=metas')
        self.esperar_texto('META TRIMESTRE')
        self.assertEqual(self.celda_meta(3), '1')  # columna AVANCE

    @caso('CP-SEL-021', 'Validar una evidencia ya revisada en otra pestaña muestra "Evidencia Revisada"', 'Regresión')
    def test_cp_sel_021_evidencia_ya_revisada(self):
        actividad = self.base.crear(dias=0)
        evidencia = Evidencia.objects.create(actividad=actividad, comentario='Hecho', version=1)
        actividad.sincronizar_estado()
        self.entrar_y_esperar('33333333-3')
        url = reverse('actividades:verificacion') + f'?evidencia_id={evidencia.pk}'
        self.ir(url)
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, 'button[name="decision"]')))
        primera = self.navegador.current_window_handle
        self.navegador.switch_to.new_window('tab')  # segunda pestaña con la misma evidencia abierta
        self.ir(url)
        self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, 'button[name="decision"]')))
        self.clic('#puntaje_si')
        self.clic('button[name="decision"][value="APROBAR"]')
        self.esperar_texto('validada: queda completada')
        self.navegador.close()
        self.navegador.switch_to.window(primera)  # la primera pestaña todavía muestra los botones
        self.clic('#puntaje_si')
        self.clic('button[name="decision"][value="APROBAR"]')
        self.esperar_texto('Evidencia Revisada')
        self.assertEqual(Validacion.objects.filter(evidencia=evidencia).count(), 1)

    @caso('CP-SEL-022', 'Al cambiar de delegación, lo registrado antes queda en la antigua', 'Regresión')
    def test_cp_sel_022_cambio_de_delegacion(self):
        antigua = self.base.crear(dias=3)
        self.base.func.delegacion = self.base.rural
        self.base.func.save()
        self.entrar_y_esperar('33333333-3')  # Delegado de Las Compañías: la sigue viendo
        self.ir(reverse('actividades:mi_gestion') + '?pestana=delegacion')
        self.assertIn(antigua.folio(), self.texto_de('#tab-delegacion'))
        self.entrar_y_esperar('44444444-4')  # Delegado de Rural (la nueva delegación): no la ve
        self.ir(reverse('actividades:mi_gestion') + '?pestana=delegacion')
        self.assertNotIn(antigua.folio(), self.texto_de('#tab-delegacion'))
