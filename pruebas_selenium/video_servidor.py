"""Video de demostración sobre el SERVIDOR (por defecto https://srg-laserena.ddns.net), con datos ficticios.

NO es una prueba automática: recorre el sistema a ritmo de persona para grabarlo con OBS. Usa solo las cuentas de la
"Delegación Demostración", que se crean antes en el servidor con:
    python manage.py preparar_demo --correo <correo para los códigos>
y se desactivan al terminar con:
    python manage.py preparar_demo --limpiar

Recorrido (lo que pide la pauta):
  1. La funcionaria entra desde la página de inicio y ve su avance.
  2. Registra una actividad realizada con fotografía y documento PDF: queda "Por validar".
  3. La Delegada (verificadora) revisa la evidencia y la aprueba.
  4. La funcionaria vuelve a entrar: su avance subió (antes y después en el rótulo).
  5. La Delegada revisa el tablero, el semáforo, el resumen y la actividad reciente de su delegación.
  6. La Delegada consulta al asistente con IA: una duda de uso y un dato de su delegación.

Cómo grabar (desde la carpeta Back-End-2026, con el entorno virtual activado):
  1. Abrir OBS y empezar a grabar.
  2. Ejecutar:  python pruebas_selenium/video_servidor.py
     Pide la contraseña de las cuentas de demostración (no se muestra ni se guarda).
  3. Si el servidor pide el código de verificación del correo, escríbalo en el navegador: el recorrido espera
     (hasta 5 minutos) y sigue solo. Esa parte se corta después en la edición.

Variables de entorno opcionales:
  SGR_URL=https://...   otro servidor (por ejemplo, http://127.0.0.1:8000 para ensayar en local)
  RITMO=1.0             multiplica todas las pausas (1.3 = más lento; 0.8 = más rápido)
  NAVEGADOR=chrome      o edge
"""
import getpass
import os
import sys
import tempfile
import time
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

URL = os.getenv('SGR_URL', 'https://srg-laserena.ddns.net').rstrip('/')
RITMO = float(os.getenv('RITMO', '1.0'))
NAVEGADOR = os.getenv('NAVEGADOR', 'chrome').lower()

# Cuentas ficticias que crea "python manage.py preparar_demo" (mismos RUT)
FUNCIONARIA = '31000001-9'
DELEGADA = '31000002-7'
RUT_SOLICITANTE = '31000100-7'
NOMBRE_FUNCIONARIA = 'Camila Demostración'


def archivos_de_ejemplo():
    """Una fotografía y un acta en PDF ficticias, en una carpeta temporal."""
    from PIL import Image, ImageDraw
    carpeta = Path(tempfile.mkdtemp(prefix='sgr_video_'))
    foto = carpeta / 'reunion_junta_vecinos.jpg'
    imagen = Image.new('RGB', (1280, 853), (205, 225, 235))
    dibujo = ImageDraw.Draw(imagen)
    dibujo.rectangle((0, 570, 1280, 853), fill=(120, 150, 110))
    dibujo.rectangle((480, 290, 1000, 570), fill=(230, 210, 180), outline=(90, 70, 50), width=8)
    dibujo.polygon([(450, 300), (740, 140), (1030, 300)], fill=(160, 60, 50))
    dibujo.text((50, 50), 'Reunion con junta de vecinos - Sector Demostracion (imagen ficticia)', fill=(30, 30, 30))
    imagen.save(foto, 'JPEG', quality=90)
    acta = carpeta / 'acta_reunion.pdf'
    acta.write_bytes(b'%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n'
                     b'2 0 obj << /Type /Pages /Kids [] /Count 0 >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n')
    return str(foto), str(acta)


class Recorrido:
    def __init__(self, clave):
        self.clave = clave
        opciones = webdriver.EdgeOptions() if NAVEGADOR == 'edge' else webdriver.ChromeOptions()
        opciones.add_experimental_option('excludeSwitches', ['enable-automation'])
        opciones.add_experimental_option('useAutomationExtension', False)
        opciones.add_experimental_option('prefs', {'credentials_enable_service': False,
                                                   'profile.password_manager_enabled': False})
        opciones.add_argument('--start-maximized')
        if os.getenv('SIN_VENTANA'):  # solo para ensayar sin grabar
            opciones.add_argument('--headless=new')
            opciones.add_argument('--window-size=1920,1080')
        if os.getenv('CHROME_SIN_SANDBOX'):
            opciones.add_argument('--no-sandbox')
        self.n = webdriver.Edge(options=opciones) if NAVEGADOR == 'edge' else webdriver.Chrome(options=opciones)
        self.n.maximize_window()

    # ----- Ayudantes -----
    def pausa(self, segundos):
        time.sleep(segundos * RITMO)

    def esperar(self, condicion, segundos=30):
        return WebDriverWait(self.n, segundos, ignored_exceptions=(StaleElementReferenceException,)).until(condicion)

    def esperar_texto(self, texto):
        self.esperar(lambda n: texto in n.find_element(By.TAG_NAME, 'body').text)

    def cargada(self):
        self.esperar(lambda n: n.execute_script('return document.readyState') == 'complete')

    def ir(self, ruta, rotulo=None):
        self.n.get(URL + ruta)
        self.cargada()
        if rotulo:
            self.rotulo(rotulo)

    def rotulo(self, texto):
        """Rótulo fijo abajo a la izquierda con lo que se está mostrando."""
        self.n.execute_script("""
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
            self.n.save_screenshot(str(carpeta / f"{len(list(carpeta.glob('*.png'))):02d}.png"))

    def campo(self, selector):
        return self.esperar(EC.presence_of_element_located((By.CSS_SELECTOR, selector)))

    def resaltar(self, elemento):
        self.n.execute_script(
            "arguments[0].scrollIntoView({block:'center',behavior:'smooth'});"
            "arguments[0].style.outline='3px solid #f2a900';arguments[0].style.outlineOffset='3px';", elemento)
        self.pausa(0.7)

    def clic(self, elemento):
        """Clic con JavaScript: el rótulo o el botón del asistente no lo tapan."""
        self.n.execute_script('arguments[0].click();', elemento)

    def bajar(self, pixeles, segundos=1.5):
        self.n.execute_script(f"window.scrollBy({{top:{pixeles},behavior:'smooth'}});")
        self.pausa(segundos)

    def arriba(self):
        self.n.execute_script("window.scrollTo({top:0,behavior:'smooth'});")
        self.pausa(0.8)

    def tipear(self, elemento, texto, intervalo=0.035):
        elemento.clear()
        for letra in texto:
            elemento.send_keys(letra)
            time.sleep(intervalo * RITMO)

    def avance_propio(self):
        """Avance actual de la funcionaria, tal como lo muestra su tarjeta del ranking (por ejemplo, '70.0%')."""
        try:
            elemento = self.campo('li.ranking-yo .ranking-avance')
            return elemento, elemento.text.strip()
        except TimeoutException:
            return None, '?'

    def preguntar(self, texto):
        """Escribe la pregunta en el asistente y espera su respuesta (o el aviso de error), hasta 90 segundos."""
        respuestas = len(self.n.find_elements(By.CSS_SELECTOR, '.chatbot-burbuja-asistente, .chatbot-error'))
        caja = self.campo('#chatbotTexto')
        self.tipear(caja, texto, 0.045)
        self.pausa(0.6)
        self.clic(self.campo('#chatbotEnviar'))
        try:
            self.esperar(lambda n: len(n.find_elements(
                By.CSS_SELECTOR, '.chatbot-burbuja-asistente, .chatbot-error')) > respuestas, segundos=90)
        except TimeoutException:
            print('El asistente no respondió en 90 segundos; el recorrido sigue.')
        self.n.execute_script("var m = document.getElementById('chatbotMensajes'); m.scrollTop = m.scrollHeight;")
        self.pausa(6)  # tiempo para leer la respuesta

    # ----- Sesión -----
    def salir(self):
        self.n.execute_script("var f = document.querySelector('form[action*=\"logout\"]'); if (f) { f.submit(); }")
        self.pausa(1)
        self.n.delete_all_cookies()

    def entrar(self, rut, rotulo, desde_bienvenida=False):
        if desde_bienvenida:
            self.ir('/', rotulo)
            self.pausa(2.5)
            boton = self.campo('#btn_acceder')
            self.resaltar(boton)
            self.clic(boton)
            self.esperar(EC.visibility_of_element_located((By.ID, 'id_username')))
            self.pausa(1.2)
            self.rotulo(rotulo)
        else:
            self.ir('/usuarios/login/?acceder=1', rotulo)
        self.tipear(self.campo('#id_username'), rut, 0.05)
        self.tipear(self.campo('#id_password'), self.clave, 0.04)
        self.pausa(0.3)
        boton = self.n.find_element(By.CSS_SELECTOR, 'form button[type="submit"]')
        boton.click()
        self.esperar(EC.staleness_of(boton))  # la página cambió: entró, pide el código o mostró un error
        self.cargada()
        if 'verificar' in self.n.current_url:
            # Segundo factor: una persona escribe el código que llegó al correo; el recorrido espera
            self.rotulo('Verificación en dos pasos: código enviado al correo')
            self.esperar(EC.url_contains('/actividades/'), segundos=300)
        if '/actividades/' not in self.n.current_url:
            raise SystemExit(f'No se pudo iniciar sesión con {rut}: revise la contraseña o si la cuenta está activa '
                             '(python manage.py preparar_demo).')
        self.cargada()

    # ----- El recorrido -----
    def ejecutar(self):
        foto, acta = archivos_de_ejemplo()

        # 1. Funcionaria: entra desde la página de inicio y ve su avance
        self.entrar(FUNCIONARIA, 'Perfil Funcionario: inicio de sesión', desde_bienvenida=True)
        self.rotulo('Perfil Funcionario · Mi Gestión: su avance y sus pendientes')
        self.pausa(3)
        elemento, antes = self.avance_propio()
        if elemento is not None:
            self.resaltar(elemento)
            self.rotulo(f'Perfil Funcionario · Avance actual de la meta: {antes}')
            self.pausa(3)
        self.arriba()

        # 2. Registra una actividad realizada y adjunta la evidencia
        self.ir('/actividades/nueva/', 'Registrar actividad · Actividad realizada hoy')
        self.pausa(1.5)
        self.tipear(self.campo('#id_solicitud_problema'), 'Reunión con la junta de vecinos por la iluminación de la plaza')
        lista = Select(self.campo('#id_item'))
        self.resaltar(lista._el)
        lista.select_by_index(1)
        self.pausa(0.5)
        Select(self.campo('#id_territorio')).select_by_visible_text('Sector Demostración')
        self.pausa(0.5)
        rut = self.campo('#id_rut_solicitante')
        self.resaltar(rut)
        self.rotulo('Registrar actividad · Persona atendida: el sistema sugiere a la persona ya registrada')
        self.tipear(rut, RUT_SOLICITANTE[:6], 0.12)
        self.pausa(1.8)  # se ve la sugerencia en gris
        rut.send_keys(Keys.TAB)  # Tab acepta la sugerencia: completa RUT, nombre y teléfono
        self.pausa(2)
        archivo = self.campo('#id_imagen')
        self.resaltar(archivo)
        self.rotulo('Registrar actividad · Evidencia: fotografía y documento PDF')
        archivo.send_keys(foto)
        self.pausa(0.8)
        self.tipear(self.campo('#id_comentario'), 'Reunión realizada con 14 vecinos en la sede social')
        self.campo('#id_documento').send_keys(acta)
        self.pausa(1)
        boton = self.n.find_element(By.CSS_SELECTOR, 'main form button[type="submit"]:has(#texto_guardar)')
        self.resaltar(boton)
        self.clic(boton)
        self.esperar_texto('Queda a la espera de su validación')
        self.rotulo('Registrar actividad · Registrada: queda "Por validar" hasta que la revise el Delegado')
        self.pausa(3.5)
        self.salir()

        # 3. La Delegada revisa la evidencia y la aprueba
        self.entrar(DELEGADA, 'Perfil Delegado (verificador): inicio de sesión')
        self.ir('/actividades/verificacion/', 'Verificación · Evidencias pendientes de la delegación')
        self.pausa(2.5)
        pendiente = self.esperar(lambda n: [a for a in n.find_elements(By.CSS_SELECTOR, 'a.list-group-item-action')
                                            if NOMBRE_FUNCIONARIA.split()[0] in a.text or 'iluminación' in a.text]
                                 or n.find_elements(By.CSS_SELECTOR, 'a.list-group-item-action'))[0]
        self.resaltar(pendiente)
        self.clic(pendiente)
        self.cargada()
        self.rotulo('Verificación · Revisar la fotografía, el documento y la persona atendida')
        self.bajar(300, 3)
        suma = self.campo('label[for="puntaje_si"]')
        self.resaltar(suma)
        self.clic(suma)
        self.rotulo('Verificación · Aprobar: indicar si la actividad suma puntaje')
        self.pausa(1.5)
        boton = self.campo('button[name="decision"][value="APROBAR"]')
        self.resaltar(boton)
        self.clic(boton)
        self.esperar_texto('queda completada y suma puntaje')
        self.rotulo('Verificación · Actividad validada: suma a la meta de la funcionaria')
        self.pausa(3)
        self.salir()

        # 4. La funcionaria ve reflejada la aprobación en su avance
        self.entrar(FUNCIONARIA, 'Perfil Funcionario: vuelve a entrar')
        self.pausa(1.5)
        elemento, despues = self.avance_propio()
        if elemento is not None:
            self.resaltar(elemento)
        self.rotulo(f'Perfil Funcionario · La aprobación sube su avance: {antes} → {despues}')
        self.pausa(4)
        self.arriba()
        pestana = self.campo('button[data-bs-target="#tab-metas"]')
        self.resaltar(pestana)
        self.clic(pestana)
        self.rotulo('Perfil Funcionario · Metas del trimestre: avance y cumplimiento por ítem')
        self.pausa(1)
        self.bajar(450, 3.5)
        self.salir()

        # 5. La Delegada revisa los tableros de su delegación. Se muestran con su cuenta (y no con la del Coordinador)
        # porque el tablero del Coordinador compara todas las delegaciones: mostraría datos reales de la municipalidad
        self.entrar(DELEGADA, 'Perfil Delegado: tableros de la delegación')
        self.rotulo('Tablero de la delegación · Indicadores, avance colectivo y tendencia semanal')
        self.pausa(3)
        self.bajar(550, 3.5)
        self.ir('/indicadores/semaforo/', 'Semáforo · Avance de cada funcionario contra lo esperado a hoy')
        self.pausa(3)
        self.bajar(450, 3.5)
        exportar = self.n.find_elements(By.PARTIAL_LINK_TEXT, 'Exportar')
        if exportar:
            self.resaltar(exportar[0])
            self.rotulo('Semáforo · Se exporta a Excel (CSV) para otras unidades municipales')
            self.pausa(2.5)
        self.ir('/indicadores/resumen/', 'Resumen de la delegación · Cumplimiento ponderado por funcionario')
        self.pausa(3)
        self.bajar(450, 3)
        self.ir('/indicadores/actividad-reciente/',
                'Actividad reciente · Qué se registró y alertas de quienes no registran')
        self.pausa(4)
        self.arriba()

        # 6. Asistente con IA (lo usan Delegado, Coordinador y Administrador): una consulta de uso y una de datos
        boton = self.campo('#chatbotBoton')
        self.resaltar(boton)
        self.clic(boton)
        self.esperar(EC.visibility_of_element_located((By.ID, 'chatbotTexto')))
        self.rotulo('Asistente SGR · Responde dudas sobre el uso del sistema')
        self.pausa(1.5)
        self.preguntar('¿Qué pasa si rechazo una evidencia?')
        self.rotulo('Asistente SGR · Consulta datos de su delegación (solo los que su rol puede ver)')
        self.preguntar('¿Cuántas actividades de mi delegación están pendientes de validar?')
        self.pausa(1.5)
        self.rotulo('Sistema de Gestión de Resultados · Municipalidad de La Serena')
        self.pausa(3)
        self.salir()


def main():
    clave = os.getenv('DEMO_CLAVE') or getpass.getpass('Contraseña de las cuentas de demostración: ')
    recorrido = Recorrido(clave)
    try:
        recorrido.ejecutar()
    finally:
        recorrido.pausa(1)
        recorrido.n.quit()


if __name__ == '__main__':
    sys.exit(main())
