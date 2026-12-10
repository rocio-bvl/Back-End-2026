"""Importa (idempotente) las organizaciones comunitarias del Excel a la tabla ``organizacion``.

El archivo de origen es ``base datos JJVV sin verificar.xlsx`` (hoja ``juntas de vecinos``).
La clave de cada fila es la combinación (nombre, N° registro P.J., fecha de inscripción), que es
única en la planilla. Volver a ejecutar el comando actualiza esas filas en vez de duplicarlas.

Reglas de limpieza aplicadas al origen (planilla "sin verificar"):

* La columna ``TERRIT. DELEG.`` se traduce a la delegación que usa el SGR. CIAS, PAMPA y ANTENA son
  los códigos abreviados de LAS_COMPANIAS, LA_PAMPA y LA_ANTENA. AV DEL MAR y ALFALFARES no existían
  en los datos iniciales y se crean como delegaciones nuevas para no perder información. Una celda
  vacía deja la organización sin delegación (el modelo lo permite).
* ``SOCIOS ACTIVOS`` puede venir como "6 CLUBES", "32!", etc. Se guarda el número inicial (6, 32) y
  las filas con texto se informan al final.
* ``FECHA CONSTIT.`` puede venir como "S/Inf.": en ese caso queda nula. ``FECHA INSCRIPC EN REG.``
  es obligatoria y todas las filas del archivo la traen.
* ``TIPO`` queda vacío: la planilla de origen no trae la clasificación de la organización.

Uso:
    python manage.py importar_organizaciones
    python manage.py importar_organizaciones --dry-run
    python manage.py importar_organizaciones --archivo /app/otro.xlsx
"""
import re
from datetime import date, datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from ActividadesApp.models import Organizacion
from UsuarioApp.models import Delegacion

HOJA_POR_DEFECTO = 'juntas de vecinos'
ARCHIVO_POR_DEFECTO = 'base datos JJVV sin verificar.xlsx'

# código en el Excel -> (código interno, nombre visible, ámbito)
DELEGACIONES = {
    'CIAS': ('LAS_COMPANIAS', 'Las Compañías', 'Urbano'),
    'CENTRO': ('CENTRO', 'Centro', 'Urbano'),
    'PAMPA': ('LA_PAMPA', 'La Pampa', 'Urbano'),
    'RURAL': ('RURAL', 'Rural', 'Rural'),
    'ANTENA': ('LA_ANTENA', 'La Antena', 'Urbano'),
    'AV DEL MAR': ('AV_DEL_MAR', 'Av. del Mar', 'Urbano'),
    'ALFALFARES': ('ALFALFARES', 'Alfalfares', 'Rural'),
}

COLUMNAS = {
    'nombre': 'ORGANIZACIONES',
    'domicilio_legal': 'DOMICILIO LEGAL',
    'territorio': 'TERRIT. DELEG.',
    'socios_activos': 'SOCIOS ACTIVOS',
    'fecha_constitucion': 'FECHA CONSTIT.',
    'numero_registro_pj': 'Nº REG. P.J.',
    'fecha_inscripcion': 'FECHA INSCRIPC EN REG.',
    'numero_registro_directorio': 'REG. DIR. Nº',
}


def limpiar(valor):
    """Convierte a texto, reemplaza espacios duros y colapsa espacios repetidos."""
    if valor is None:
        return ''
    return ' '.join(str(valor).replace('\xa0', ' ').split()).strip()


def a_fecha(valor):
    """Convierte celdas de Excel a date. Devuelve None para vacíos o "S/Inf."."""
    if valor is None or valor == '':
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    texto = limpiar(valor)
    if texto.lower().replace(' ', '') in {'s/inf.', 's/inf', 'sinf.', 'sinf'}:
        return None
    for formato in ('%d-%m-%Y', '%d/%m/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    return None


def a_entero(valor):
    """Extrae el primer número de la celda ("6 CLUBES" -> 6, "32!" -> 32)."""
    texto = limpiar(valor)
    coincidencia = re.match(r'^(\d+)', texto)
    return int(coincidencia.group(1)) if coincidencia else None


class Command(BaseCommand):
    help = 'Importa las organizaciones comunitarias del Excel a la tabla organizacion.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--archivo',
            default=str(Path(settings.BASE_DIR) / ARCHIVO_POR_DEFECTO),
            help='Ruta del Excel (por defecto: %(default)s).',
        )
        parser.add_argument('--hoja', default=HOJA_POR_DEFECTO, help='Nombre de la hoja del Excel.')
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Valida y muestra el resumen, pero revierte todos los cambios.',
        )

    def handle(self, *args, **options):
        from openpyxl import load_workbook

        ruta = Path(options['archivo'])
        if not ruta.exists():
            raise CommandError(f'No existe el archivo: {ruta}')

        libro = load_workbook(ruta, data_only=True)
        if options['hoja'] not in libro.sheetnames:
            raise CommandError(
                f'La hoja {options["hoja"]!r} no existe. Hojas disponibles: {libro.sheetnames}'
            )
        hoja = libro[options['hoja']]

        encabezados = [limpiar(celda.value).upper() for celda in hoja[1]]
        faltantes = [nombre for nombre in COLUMNAS.values() if nombre not in encabezados]
        if faltantes:
            raise CommandError(f'Faltan columnas en el Excel: {faltantes}')
        indices = {campo: encabezados.index(titulo) for campo, titulo in COLUMNAS.items()}

        creados = actualizados = sin_delegacion = 0
        socios_con_texto = []
        fechas_constitucion_invalidas = 0
        delegaciones_nuevas = []
        errores = []

        with transaction.atomic():
            for numero_fila, fila in enumerate(hoja.iter_rows(min_row=2, values_only=True), start=2):
                if all(valor is None or limpiar(valor) == '' for valor in fila):
                    continue

                datos = {campo: fila[indice] for campo, indice in indices.items()}
                nombre = limpiar(datos['nombre'])
                registro_pj = limpiar(datos['numero_registro_pj'])
                fecha_inscripcion = a_fecha(datos['fecha_inscripcion'])
                fecha_constitucion = a_fecha(datos['fecha_constitucion'])
                if not nombre:
                    errores.append(f'Fila {numero_fila}: sin nombre, se omite.')
                    continue
                if not fecha_inscripcion:
                    errores.append(f'Fila {numero_fila}: sin fecha de inscripción válida, se omite.')
                    continue

                territorio = limpiar(datos['territorio']).upper()
                delegacion = None
                if territorio:
                    codigo, visible, ambito = DELEGACIONES.get(
                        territorio,
                        (territorio.replace(' ', '_'), territorio.title(), ''),
                    )
                    delegacion, creada = Delegacion.objects.get_or_create(
                        nombre=codigo,
                        defaults={'nombre_visible': visible, 'ambito': ambito, 'estado': 'ACTIVO'},
                    )
                    if creada:
                        delegaciones_nuevas.append(codigo)
                else:
                    sin_delegacion += 1

                socios_texto = limpiar(datos['socios_activos'])
                socios = a_entero(datos['socios_activos'])
                if socios_texto and socios is not None and not socios_texto.isdigit():
                    socios_con_texto.append((numero_fila, socios_texto, socios))
                if datos['fecha_constitucion'] not in (None, '') and fecha_constitucion is None:
                    fechas_constitucion_invalidas += 1

                _, creada = Organizacion.objects.update_or_create(
                    nombre=nombre,
                    numero_registro_pj=registro_pj,
                    fecha_inscripcion=fecha_inscripcion,
                    defaults={
                        'tipo': '',
                        'domicilio_legal': limpiar(datos['domicilio_legal'])[:200],
                        'delegacion': delegacion,
                        'socios_activos': socios,
                        'fecha_constitucion': fecha_constitucion,
                        'numero_registro_directorio': a_entero(datos['numero_registro_directorio']),
                    },
                )
                if creada:
                    creados += 1
                else:
                    actualizados += 1

            if options['dry_run']:
                transaction.set_rollback(True)

        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('Resumen de la importación'))
        self.stdout.write(f'  Filas leídas:              {creados + actualizados}')
        self.stdout.write(f'  Organizaciones creadas:    {creados}')
        self.stdout.write(f'  Organizaciones actualizadas: {actualizados}')
        self.stdout.write(f'  Sin delegación (vacía):    {sin_delegacion}')
        self.stdout.write(f'  Delegaciones nuevas:       {", ".join(delegaciones_nuevas) or "ninguna"}')
        self.stdout.write(f'  Fechas const. no válidas:  {fechas_constitucion_invalidas} (quedan nulas)')
        if socios_con_texto:
            self.stdout.write(f'  Socios con texto ({len(socios_con_texto)}), se guardó el número inicial:')
            for numero_fila, texto, numero in socios_con_texto:
                self.stdout.write(f'    fila {numero_fila}: {texto!r} -> {numero}')
        if errores:
            self.stdout.write(self.style.WARNING(f'  Filas omitidas ({len(errores)}):'))
            for error in errores:
                self.stdout.write(f'    {error}')
        if options['dry_run']:
            self.stdout.write(self.style.WARNING('  DRY RUN: no se guardó ningún cambio.'))
