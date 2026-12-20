"""Demostración en video del SGR (para grabar con OBS). NO es una prueba: recorre el sistema con Selenium, a ritmo de
persona, mostrando lo que pide la rúbrica de la presentación. Un rótulo abajo a la izquierda indica qué se muestra.

Usa una base de datos TEMPORAL (no toca la real) cargada con datos_iniciales.sql, más actividades validadas de
ejemplo para que los indicadores tengan valores. Todos los datos son ficticios.

Cómo grabar:
  1. Abrir OBS con una fuente "Captura de ventana" o "Captura de pantalla" y empezar a grabar.
  2. Ejecutar:  python manage.py test pruebas_selenium.demo_video --settings=config.settings_pruebas
  3. Detener la grabación cuando el navegador se cierre.

Variables de entorno:
  NAVEGADOR=chrome (por defecto) o edge
  RITMO=1.0   multiplica todas las pausas (1.3 = más lento; 0.8 = más rápido)
"""
import os
import random
import time
from datetime import datetime, time as time_, timedelta
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from ActividadesApp.models import Actividad
from IndicadoresApp.models import periodo_vigente
from UsuarioApp.models import Usuario
from UsuarioApp.tests import CLAVE

CARPETA = Path(__file__).resolve().parent
RITMO = float(os.getenv('RITMO', '1.0'))
NAVEGADOR = os.getenv('NAVEGADOR', 'chrome').lower()


def cargar_datos_iniciales():
    """Ejecuta datos_iniciales.sql sentencia por sentencia (el mismo archivo que se importa en una instalación)."""
    texto = (Path(settings.BASE_DIR) / 'datos_iniciales.sql').read_text(encoding='utf-8')
    lineas = [linea for linea in texto.splitlines() if not linea.strip().startswith('--')]
    with connection.cursor() as cursor:
        for sentencia in '\n'.join(lineas).split(';\n'):
            sentencia = sentencia.strip().rstrip(';')
            if sentencia and not sentencia.upper().startswith(('START TRANSACTION', 'COMMIT', 'SET NAMES')):
                cursor.execute(sentencia)


def agregar_actividades_de_ejemplo():
    """Actividades validadas del periodo vigente, para que el tablero y el semáforo muestren avances distintos."""
    periodo = periodo_vigente()
    azar = random.Random(17)
    hoy = timezone.localdate()
    # Proporción de la meta lograda por cada funcionario (unos al día, otros atrasados)
    avance = {'55555555-5': 0.80, '66666666-6': 0.45, '77777777-7': 1.00, '88888888-8': 0.30, '99999999-9': 0.95,
              '10101010-4': 0.75, '12121212-9': 0.50, '13131313-6': 1.05, '15151515-0': 0.40, '16161616-8': 0.98}
    metas = {1: 50, 2: 25, 3: 10}
    for rut, proporcion in avance.items():
        persona = Usuario.objects.get(username=rut)
        for item_id, meta in metas.items():
            for _ in range(int(meta * proporcion)):
                fecha = periodo.fecha_inicio + timedelta(days=azar.randint(0, (hoy - periodo.fecha_inicio).days - 1))
                # Ingresada el mismo día en que se realizó (así no cuenta para el máximo diario de hoy)
                ingreso = timezone.make_aware(datetime.combine(fecha, time_(10, 0)))
                Actividad.objects.create(
                    fecha=ingreso, solicitud_problema='Atención registrada (dato de ejemplo)',
                    item_id=item_id, periodo=periodo, usuario=persona, estado='VALIDADA', fecha_realizacion=fecha,
                    territorio=persona.territorio)


def otra_evidencia_pendiente(funcionario):
    """Una segunda actividad realizada hoy por la funcionaria, con su foto esperando validación: la que se rechaza."""
    from django.core.files import File
    from ActividadesApp.models import Evidencia
    actividad = Actividad.objects.create(
        solicitud_problema='Limpieza de microbasural en calle Los Aromos', item_id=1, periodo=periodo_vigente(),
        usuario=funcionario, estado='EVIDENCIA_INGRESADA', fecha_realizacion=timezone.localdate(),
        territorio=funcionario.territorio)
    evidencia = Evidencia(actividad=actividad, comentario='Sector limpio', version=1)
    with open(foto_de_ejemplo(), 'rb') as archivo:
        evidencia.imagen.save('microbasural.jpg', File(archivo), save=False)
    evidencia.save()
    actividad.sincronizar_estado()
    return evidencia


def foto_de_ejemplo():
    from PIL import Image, ImageDraw
    ruta = CARPETA / 'recursos' / 'foto_reunion.jpg'
    if not ruta.exists():
        ruta.parent.mkdir(exist_ok=True)
        imagen = Image.new('RGB', (960, 640), (205, 225, 235))
        dibujo = ImageDraw.Draw(imagen)
        dibujo.rectangle((0, 430, 960, 640), fill=(120, 150, 110))
        dibujo.rectangle((380, 220, 760, 430), fill=(230, 210, 180), outline=(90, 70, 50), width=6)
        dibujo.polygon([(360, 230), (570, 110), (780, 230)], fill=(160, 60, 50))
        dibujo.text((40, 40), 'Reunion con junta de vecinos - Sector Alto', fill=(30, 30, 30))
        imagen.save(ruta, 'JPEG', quality=90)
    return str(ruta)


def documento_de_ejemplo():
    ruta = CARPETA / 'recursos' / 'acta_reunion.pdf'
    if not ruta.exists():
        ruta.parent.mkdir(exist_ok=True)
        ruta.write_bytes(b'%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n'
                         b'2 0 obj << /Type /Pages /Kids [] /Count 0 >> endobj\n'
                         b'trailer << /Root 1 0 R >>\n%%EOF\n')
    return str(ruta)


def crear_navegador():
    """Navegador con ventana, maximizado y sin la barra "controlado por software automatizado"."""
    if NAVEGADOR == 'edge':
        opciones = webdriver.EdgeOptions()
    else:
        opciones = webdriver.ChromeOptions()
    opciones.add_experimental_option('excludeSwitches', ['enable-automation'])
    opciones.add_experimental_option('useAutomationExtension', False)
    opciones.add_argument('--start-maximized')
    if os.getenv('SIN_VENTANA'):  # solo para revisar el recorrido sin grabar
        opciones.add_argument('--headless=new')
        opciones.add_argument('--window-size=1920,1080')
    if os.getenv('CHROME_SIN_SANDBOX'):
        opciones.add_argument('--no-sandbox')
    opciones.add_argument('--disable-infobars')
    opciones.add_experimental_option('prefs', {'credentials_enable_service': False,
                                               'profile.password_manager_enabled': False})
    navegador = webdriver.Edge(options=opciones) if NAVEGADOR == 'edge' else webdriver.Chrome(options=opciones)
    navegador.maximize_window()
    return navegador


@override_settings(MFA_ACTIVO=False, CONTRASENA_TEMPORAL=False, AUDITORIA_CONFIAR_PROXY=False)
class DemoVideo(StaticLiveServerTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.navegador = crear_navegador()

    @classmethod
    def tearDownClass(cls):
        cls.navegador.quit()
        super().tearDownClass()

    def setUp(self):
        cargar_datos_iniciales()
        call_command('crear_grupos', stdout=StringIO())
        for usuario in Usuario.objects.all():
            usuario.set_password(CLAVE)
            usuario.save()
            usuario.sincronizar_grupo()
        agregar_actividades_de_ejemplo()

    # ----- Ayudantes: ritmo de persona y rótulo en pantalla -----
    def pausa(self, segundos):
        time.sleep(segundos * RITMO)

    def esperar(self, condicion):
        return WebDriverWait(self.navegador, 30, ignored_exceptions=(StaleElementReferenceException,)).until(condicion)

    def esperar_texto(self, texto):
        self.esperar(lambda n: texto in n.find_element(By.TAG_NAME, 'body').text)

    def ir(self, ruta, rotulo=None):
        self.navegador.get(self.live_server_url + ruta)
        self.esperar(lambda n: n.execute_script('return document.readyState') == 'complete')
        if rotulo:
            self.rotulo(rotulo)

    def rotulo(self, texto):
        """Rótulo fijo abajo a la izquierda con la funcionalidad que se está mostrando."""
        self.navegador.execute_script("""
            var r = document.getElementById('rotulo-demo');
            if (!r) {
                r = document.createElement('div'); r.id = 'rotulo-demo';
                r.style.cssText = 'position:fixed;left:24px;bottom:24px;z-index:99999;background:rgba(20,20,20,.88);' +
                    'color:#fff;font:600 20px/1.3 system-ui,sans-serif;padding:12px 18px;border-radius:10px;' +
                    'box-shadow:0 4px 16px rgba(0,0,0,.3);max-width:60vw';
                document.body.appendChild(r);
            }
            r.textContent = arguments[0];""", texto)
        if os.getenv('CAPTURAS_DEMO'):
            carpeta = Path(os.environ['CAPTURAS_DEMO'])
            carpeta.mkdir(parents=True, exist_ok=True)
            self.navegador.save_screenshot(str(carpeta / f"{len(list(carpeta.glob('*.png'))):02d}.png"))

    def resaltar(self, elemento):
        self.navegador.execute_script(
            "arguments[0].scrollIntoView({block:'center',behavior:'smooth'});"
            "arguments[0].style.outline='3px solid #f2a900';arguments[0].style.outlineOffset='3px';", elemento)
        self.pausa(0.6)

    def bajar(self, pixeles, segundos=1.5):
        self.navegador.execute_script(f"window.scrollBy({{top:{pixeles},behavior:'smooth'}});")
        self.pausa(segundos)

    def tipear(self, elemento, texto, intervalo=0.03):
        elemento.clear()
        for letra in texto:
            elemento.send_keys(letra)
            time.sleep(intervalo * RITMO)

    def campo(self, selector):
        return self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, selector)))

    def elegir(self, selector, texto=None, valor=None):
        for intento in range(3):  # si la página se redibuja justo en ese momento, se vuelve a buscar la lista
            try:
                lista = Select(self.campo(selector))
                self.resaltar(lista._el)
                if valor is not None:
                    lista.select_by_value(str(valor))
                else:
                    lista.select_by_visible_text(texto)
                break
            except StaleElementReferenceException:
                if intento == 2:
                    raise
                self.pausa(0.5)
        self.pausa(0.4)

    def entrar(self, rut, rotulo, desde_bienvenida=False):
        """desde_bienvenida=True: entra como un usuario nuevo, desde la página de inicio y el botón ACCEDER."""
        self.navegador.delete_all_cookies()
        if desde_bienvenida:
            self.ir('/', rotulo)
            self.pausa(2.5)
            boton = self.campo('#btn_acceder')
            self.resaltar(boton)
            boton.click()
            self.esperar(EC.visibility_of_element_located((By.ID, 'id_username')))
            self.pausa(1.2)
            self.rotulo(rotulo)
        else:
            self.ir('/usuarios/login/?acceder=1', rotulo)
        self.tipear(self.campo('#id_username'), rut, 0.05)
        self.tipear(self.campo('#id_password'), CLAVE, 0.04)
        self.pausa(0.3)
        self.navegador.find_element(By.CSS_SELECTOR, 'form button[type="submit"]').click()
        self.esperar(EC.url_contains('/actividades/'))
        self.esperar(lambda n: n.execute_script('return document.readyState') == 'complete')

    # ----- El recorrido (unos 90 segundos) -----
    def test_demostracion(self):
        hoy = timezone.localdate()

        # 1. Coordinador: dashboard e indicadores
        self.entrar('22222222-2', 'Perfil Coordinador: inicio de sesión', desde_bienvenida=True)
        self.rotulo('Perfil Coordinador · Dashboard e indicadores')
        self.pausa(3)
        self.bajar(450, 3)
        self.ir(reverse('indicadores:semaforo'), 'Perfil Coordinador · Semáforo de avance al día')
        self.pausa(2)
        self.bajar(600, 3)

        # 2. Gestión de metas: configuración por periodo
        self.ir(reverse('users:administracion') + '?pestana=metas', 'Gestión de Metas · Configuración de metas por período')
        self.resaltar(self.campo('#periodo_metas'))
        self.pausa(1.5)
        formulario = 'form[action$="/metas/guardar/"]'
        self.elegir('#meta_alcance', valor='LA_PAMPA')
        self.elegir('#meta_cargo', texto='Territorial OO.CC.')
        self.elegir('#meta_item', texto='Fiscalizaciones de Terreno')
        self.tipear(self.campo('#meta_valor'), '15', 0.15)
        self.pausa(0.6)
        self.navegador.find_element(By.CSS_SELECTOR, f'{formulario} button[type="submit"]').click()
        self.esperar_texto('Meta guardada correctamente')
        self.rotulo('Gestión de Metas · Meta del período guardada (La Pampa)')
        self.pausa(2.5)

        # 3. Gestión de metas: asignación a un funcionario
        self.ir(reverse('users:administracion') + '?pestana=metas', 'Gestión de Metas · Asignación de metas a funcionarios')
        camila = Usuario.objects.get(username='55555555-5')
        self.elegir('#meta_funcionario', valor=camila.pk)
        self.navegador.execute_script("document.getElementById('meta_funcionario').dispatchEvent(new Event('change'));")
        self.elegir('#meta_item', texto='Visitas, Reuniones con Organizaciones')
        self.tipear(self.campo('#meta_valor'), '20', 0.15)
        self.pausa(0.6)
        self.navegador.find_element(By.CSS_SELECTOR, f'{formulario} button[type="submit"]').click()
        self.esperar_texto('Metas individuales')
        titulo = self.navegador.find_element(By.XPATH, "//*[contains(text(), 'Metas individuales')]")
        self.resaltar(titulo)
        self.rotulo('Gestión de Metas · Meta individual asignada a Camila Rojas')
        self.pausa(2.5)

        # 4. Funcionaria: dashboard y su meta
        self.entrar('55555555-5', 'Perfil Funcionario: inicio de sesión')
        self.rotulo('Perfil Funcionario · Mi Gestión: avance y cumplimiento')
        self.pausa(3)
        self.ir(reverse('actividades:mi_gestion') + '?pestana=metas', 'Perfil Funcionario · Metas del trimestre (meta individual)')
        self.resaltar(self.esperar(EC.presence_of_element_located((By.ID, 'tab-metas'))))
        self.pausa(2.5)

        # 5. Actividades programadas (compromiso) con fecha futura, y luego las actividades en el Tubo de Trabajo
        self.ir(reverse('actividades:actividad_crear'), 'Actividades programadas (compromiso) · Programar una actividad')
        self.tipear(self.campo('#id_solicitud_problema'), 'Reunión con la junta de vecinos por la plaza del sector')
        self.elegir('#id_item', texto='Visitas, Reuniones con Organizaciones')
        Select(self.campo('#id_territorio')).select_by_visible_text('Sector Alto')
        programar = self.campo('label[for="modo_programar"]')
        self.resaltar(programar)
        programar.click()
        self.pausa(0.8)
        fecha = (hoy + timedelta(days=2)).isoformat()
        self.navegador.execute_script("document.getElementById('id_fecha_realizacion').value = arguments[0];"
                                      "document.getElementById('id_fecha_realizacion').dispatchEvent(new Event('change'));", fecha)
        for campo, valor in (('id_rut_solicitante', '12345678-5'), ('id_nombre_solicitante', 'María Ejemplo'),
                             ('id_telefono_solicitante', '911112222')):
            self.navegador.execute_script("var c = document.getElementById(arguments[0]); c.value = arguments[1];"
                                          "c.dispatchEvent(new Event('input', {bubbles: true}));", campo, valor)
        self.pausa(1)
        boton = self.navegador.find_element(By.CSS_SELECTOR, 'main form button[type="submit"]:has(#texto_guardar)')
        self.resaltar(boton)
        boton.click()
        self.esperar_texto('programada para el')
        self.rotulo('Actividades programadas (compromiso) · Actividad programada')
        self.pausa(2)
        compromiso = Actividad.objects.filter(usuario=camila, estado='PROGRAMADA').order_by('-pk').first()
        self.ir(reverse('actividades:hitos'), 'Actividades programadas (compromiso) · Hitos por fecha')
        self.pausa(3)
        self.ir(reverse('actividades:tubo_trabajo'), 'Actividades en el Tubo de Trabajo · Seguimiento')
        self.pausa(3)

        # 6. Adjuntar evidencia al compromiso
        self.ir(reverse('actividades:actividad_detalle', args=[compromiso.pk]),
                'Actividades programadas (compromiso) · Marcarla como realizada con evidencia')
        self.pausa(1)
        foto = self.campo('#id_imagen')
        self.resaltar(foto)
        foto.send_keys(foto_de_ejemplo())
        self.pausa(0.5)
        self.tipear(self.campo('#id_comentario'), 'Reunión realizada con 14 vecinos')
        self.campo('#id_documento').send_keys(documento_de_ejemplo())
        self.pausa(0.8)
        boton = self.navegador.find_element(By.XPATH, "//button[contains(normalize-space(.), 'Marcar como realizada')]")
        self.resaltar(boton)
        boton.click()
        self.esperar_texto('espera la validación del Delegado')
        self.rotulo('Seguimiento · Evidencia enviada: espera la validación del Delegado')
        self.pausa(3)

        # 7. Delegada: valida una evidencia y rechaza otra con su motivo
        pendiente = otra_evidencia_pendiente(camila)
        self.entrar('33333333-3', 'Perfil Delegado: inicio de sesión')
        self.ir(reverse('actividades:verificacion'), 'Perfil Delegado · Verificación de evidencias pendientes')
        self.pausa(2.5)
        evidencia = compromiso.evidencias.order_by('-version').first()
        self.ir(reverse('actividades:verificacion') + f'?evidencia_id={evidencia.pk}',
                'Perfil Delegado · Revisar la fotografía y el documento')
        self.bajar(350, 2.5)
        suma = self.campo('label[for="puntaje_si"]')
        self.resaltar(suma)
        suma.click()
        self.rotulo('Perfil Delegado · Validar: indicar si la actividad suma puntaje')
        self.pausa(1.5)
        boton = self.campo('button[name="decision"][value="APROBAR"]')
        self.resaltar(boton)
        boton.click()
        self.esperar_texto('queda completada y suma puntaje')
        self.rotulo('Perfil Delegado · Actividad validada: suma a la meta de la funcionaria')
        self.pausa(3)
        self.ir(reverse('actividades:verificacion') + f'?evidencia_id={pendiente.pk}',
                'Perfil Delegado · Rechazar: el motivo es obligatorio')
        self.bajar(350, 2)
        self.tipear(self.campo('textarea[name="observacion"]'),
                    'La fotografía no muestra el lugar intervenido. Suba una foto del sector limpio.')
        self.pausa(1)
        boton = self.campo('button[name="decision"][value="RECHAZAR"]')
        self.resaltar(boton)
        boton.click()
        self.esperar_texto('rechazada: el funcionario debe agregarla de nuevo')
        self.rotulo('Perfil Delegado · Evidencia rechazada: la funcionaria debe subirla de nuevo')
        self.pausa(3)
