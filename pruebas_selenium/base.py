"""Base de las pruebas Selenium del SGR (pruebas de sistema en el navegador).

Cada prueba levanta un servidor de Django con una base de datos TEMPORAL (StaticLiveServerTestCase): no toca los datos
reales y se repite igual cada vez. El navegador (Chrome, Edge o Firefox) abre ese servidor y hace lo mismo que haría
una persona: escribe, hace clic y revisa lo que aparece en pantalla.

Evidencia que deja cada ejecución:
- pruebas_selenium/evidencias/<navegador>/<ID del caso>.png  captura de la pantalla final de cada caso
- pruebas_selenium/resultados/resultados_<navegador>.csv     una fila por caso: ID, nombre, tipo, resultado, segundos

Variables de entorno:
- NAVEGADOR=chrome (por defecto), edge o firefox
- SIN_VENTANA=1 ejecuta el navegador sin ventana (headless)
"""
import csv
import os
import time
from datetime import datetime
from pathlib import Path

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.utils import timezone
from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from ActividadesApp.models import Solicitante
from ActividadesApp.tests import BaseActividades
from UsuarioApp.tests import CLAVE

CARPETA = Path(__file__).resolve().parent
NAVEGADOR = os.getenv('NAVEGADOR', 'chrome').lower()
EVIDENCIAS = CARPETA / 'evidencias' / NAVEGADOR
RESULTADOS = CARPETA / 'resultados' / f'resultados_{NAVEGADOR}.csv'
ESPERA = 15  # segundos máximos para que aparezca algo en pantalla


def caso(identificador, nombre, tipo):
    """Marca una prueba con su ID del plan (CP-SEL-001...), su nombre y su tipo (Funcional, Seguridad, Regresión)."""
    def decorador(funcion):
        funcion.caso = (identificador, nombre, tipo)
        return funcion
    return decorador


def crear_navegador():
    sin_ventana = bool(os.getenv('SIN_VENTANA'))
    if NAVEGADOR == 'firefox':
        opciones = webdriver.FirefoxOptions()
        if sin_ventana:
            opciones.add_argument('-headless')
        navegador = webdriver.Firefox(options=opciones)
    elif NAVEGADOR == 'edge':
        opciones = webdriver.EdgeOptions()
        if sin_ventana:
            opciones.add_argument('--headless=new')
        navegador = webdriver.Edge(options=opciones)
    else:
        opciones = webdriver.ChromeOptions()
        if sin_ventana:
            opciones.add_argument('--headless=new')
        if os.getenv('CHROME_BINARIO'):
            opciones.binary_location = os.environ['CHROME_BINARIO']
        if os.getenv('CHROME_SIN_SANDBOX'):  # solo en contenedores Linux
            opciones.add_argument('--no-sandbox')
        navegador = webdriver.Chrome(options=opciones)
    navegador.set_window_size(1366, 900)
    return navegador


@override_settings(MFA_ACTIVO=False, CONTRASENA_TEMPORAL=False, AUDITORIA_CONFIAR_PROXY=False)
class PruebaSelenium(StaticLiveServerTestCase):
    """Datos de cada prueba (los mismos de las pruebas de Django, BaseActividades):
    - Las Compañías: Funcionarios 55555555-5 y 77777777-7, Delegado 33333333-3
    - Rural: Funcionario 88888888-8, Delegado 44444444-4
    - Coordinador 22222222-2 y Administrador 11111111-1 (contraseña de prueba CLAVE de UsuarioApp/tests.py)
    - Periodo vigente, ítem "Atención de Usuario" con ponderación 100% y meta 10."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.navegador = crear_navegador()
        EVIDENCIAS.mkdir(parents=True, exist_ok=True)
        RESULTADOS.parent.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        cls.navegador.quit()
        super().tearDownClass()

    def setUp(self):
        self.base = BaseActividades()
        self.base.setUp()
        self.datos = self.base.datos
        # Persona atendida ya registrada: el formulario la reconoce y no abre la pregunta "¿Desea agregarla?"
        self.solicitante = Solicitante.objects.create(rut='12312312-3', nombre='Juan Pérez', telefono='912345678')
        self.inicio = time.time()

    def tearDown(self):
        # Resultado del caso, para el CSV (Python 3.11+: el resultado del test está en self._outcome.result)
        resultado = getattr(self._outcome, 'result', None)
        fallo = resultado is not None and any(test is self for test, _ in resultado.failures + resultado.errors)
        datos_caso = getattr(getattr(self, self._testMethodName), 'caso', None)
        if datos_caso:
            identificador, nombre, tipo = datos_caso
            try:
                time.sleep(0.8)  # deja terminar la animación de entrada de la página antes de la captura
                self.navegador.save_screenshot(str(EVIDENCIAS / f'{identificador}.png'))
            except Exception:  # noqa: BLE001 (sin captura igual se registra el resultado)
                pass
            nuevo = not RESULTADOS.exists()
            with open(RESULTADOS, 'a', newline='', encoding='utf-8-sig') as archivo:
                escritor = csv.writer(archivo, delimiter=';')
                if nuevo:
                    escritor.writerow(['ID', 'Caso', 'Tipo', 'Navegador', 'Resultado', 'Segundos', 'Fecha y hora'])
                escritor.writerow([identificador, nombre, tipo, NAVEGADOR, 'REPROBADO' if fallo else 'APROBADO',
                                   f'{time.time() - self.inicio:.1f}', datetime.now().strftime('%d/%m/%Y %H:%M')])
        self.navegador.delete_all_cookies()

    # ----- Ayudantes: lo que haría una persona en la pantalla -----
    def ir(self, ruta):
        self.navegador.get(self.live_server_url + ruta)

    def esperar(self, condicion):
        # Mientras la página cambia, un elemento puede quedar "viejo": se reintenta en vez de fallar
        return WebDriverWait(self.navegador, ESPERA, ignored_exceptions=(StaleElementReferenceException,
                                                                       WebDriverException)).until(condicion)

    def esperar_texto(self, texto):
        self.esperar(lambda n: texto in n.find_element(By.TAG_NAME, 'body').text)

    def texto_pantalla(self):
        return self.navegador.find_element(By.TAG_NAME, 'body').text

    def entrar(self, rut, clave=CLAVE):
        """Inicia sesión por el formulario (cierra antes la sesión anterior)."""
        self.navegador.delete_all_cookies()
        self.ir('/usuarios/login/?acceder=1')
        self.esperar(EC.visibility_of_element_located((By.ID, 'id_username')))
        self.navegador.find_element(By.ID, 'id_username').send_keys(rut)
        self.navegador.find_element(By.ID, 'id_password').send_keys(clave)
        self.navegador.find_element(By.CSS_SELECTOR, 'form button[type="submit"]').click()

    def entrar_y_esperar(self, rut):
        self.entrar(rut)
        self.esperar(EC.url_contains('/actividades/'))

    def escribir(self, id_campo, texto):
        campo = self.navegador.find_element(By.ID, id_campo)
        campo.clear()
        campo.send_keys(texto)

    def valor(self, id_campo, valor):
        """Asigna el valor directo (fechas: el formato que escribe el usuario depende del idioma del navegador)."""
        campo = self.navegador.find_element(By.ID, id_campo)
        self.navegador.execute_script("arguments[0].value = arguments[1];", campo, valor)

    def elegir(self, id_campo, texto_visible):
        Select(self.navegador.find_element(By.ID, id_campo)).select_by_visible_text(texto_visible)

    def clic(self, selector_css):
        elemento = self.navegador.find_element(By.CSS_SELECTOR, selector_css)
        self.navegador.execute_script("arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});", elemento)
        elemento.click()

    def clic_boton(self, texto):
        boton = self.navegador.find_element(By.XPATH, f"//button[contains(normalize-space(.), '{texto}')]")
        self.navegador.execute_script("arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});", boton)
        boton.click()

    def llenar(self, campos, dentro='body'):
        """Completa campos por su atributo name (texto, número, fecha, lista o casilla), como si el usuario los llenara."""
        for nombre, valor in campos.items():
            elemento = self.navegador.find_element(By.CSS_SELECTOR, f'{dentro} [name="{nombre}"]')
            self.navegador.execute_script(
                "var e = arguments[0], v = arguments[1];"
                "if (e.type === 'checkbox') { e.checked = !!v; } else { e.value = v; }"
                "e.dispatchEvent(new Event('input', {bubbles: true}));"
                "e.dispatchEvent(new Event('change', {bubbles: true}));", elemento, valor)

    def enviar(self, selector_form, confirmar=False):
        """Envía el formulario con su propio botón (aunque esté en un panel plegado). confirmar=True acepta la
        ventana de confirmación (SweetAlert) que piden las eliminaciones."""
        form = self.navegador.find_element(By.CSS_SELECTOR, selector_form)
        self.navegador.execute_script(
            "var f = arguments[0]; var b = f.querySelector('[type=submit]'); f.requestSubmit(b || undefined);", form)
        if confirmar:
            boton = self.esperar(EC.element_to_be_clickable((By.CSS_SELECTOR, '.swal2-confirm')))
            time.sleep(0.3)
            boton.click()

    def texto_de(self, selector_css):
        """Texto de un bloque, aunque esté en una pestaña que no se ve en ese momento."""
        elemento = self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, selector_css)))
        self.navegador.execute_script("arguments[0].scrollIntoView({block: 'start', behavior: 'instant'});", elemento)
        return elemento.get_attribute('textContent')

    def celda_meta(self, columna):
        """Valor de una columna de la tabla de metas de Mi Gestión (fila del ítem de la prueba)."""
        fila = self.esperar(EC.presence_of_element_located(
            (By.XPATH, f"//div[@id='tab-metas']//td[contains(., '{self.datos['item'].nombre}')]/..")))
        self.navegador.execute_script("arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});", fila)
        return fila.find_elements(By.TAG_NAME, 'td')[columna].get_attribute('textContent').strip()

    def foto(self):
        """Ruta de una fotografía JPG de prueba (se crea la primera vez)."""
        ruta = CARPETA / 'recursos' / 'foto_prueba.jpg'
        if not ruta.exists():
            from PIL import Image
            ruta.parent.mkdir(exist_ok=True)
            Image.new('RGB', (64, 48), (196, 18, 48)).save(ruta, 'JPEG')
        return str(ruta)

    def completar_actividad(self, descripcion='Vecinos piden poda', fecha=None, territorio=None):
        """Llena el formulario de Registrar actividad o Agregar al Tubo (sin enviarlo)."""
        self.escribir('id_solicitud_problema', descripcion)
        self.escribir('id_accion', 'Inspección en terreno')
        self.elegir('id_item', self.datos['item'].nombre)
        Select(self.navegador.find_element(By.ID, 'id_territorio')).select_by_value(str((territorio or self.base.territorio).pk))
        if fecha is not None:
            # Fecha futura: se elige "Programar para una fecha" (como lo haría el usuario) antes de fijar la fecha
            programar = self.navegador.find_elements(By.CSS_SELECTOR, 'label[for="modo_programar"]')
            if programar and fecha > timezone.localdate():
                self.clic('label[for="modo_programar"]')
            self.valor('id_fecha_realizacion', fecha.isoformat())
        self.valor('id_rut_solicitante', self.solicitante.rut)
        self.valor('id_nombre_solicitante', self.solicitante.nombre)
        self.valor('id_telefono_solicitante', self.solicitante.telefono)
