"""Formularios de ActividadesApp. Cada formulario valida sus propios datos: la vista solo pregunta
form.is_valid() y, si hay errores, la plantilla los muestra junto al campo que corresponde."""
from datetime import datetime, time, timedelta

from django import forms
from django.db import IntegrityError, transaction
from django.conf import settings
from django.utils import timezone

from ActividadesApp.choices import MAX_ACTIVIDADES_DIA, MAX_GESTIONES_ATENCION, cargos_representante
from ActividadesApp.models import Actividad, Territorio, AtencionSocial, Organizacion, Solicitante, Representante
from UsuarioApp.funciones import limpiar_rut, validar_rut, normalizar_telefono, MENSAJE_TELEFONO
from UsuarioApp.models import Catalogo, Usuario


def validar_imagen(imagen):
    """Devuelve la lista de errores de la fotografía (vacía si está bien)."""
    errores = []
    nombre_archivo = imagen.name.lower()
    if not (nombre_archivo.endswith('.jpg') or nombre_archivo.endswith('.jpeg') or nombre_archivo.endswith('.png')):
        errores.append("La fotografía debe ser JPG o PNG.")
    if imagen.size > settings.MAX_IMAGEN_EVIDENCIA:
        errores.append("La fotografía no puede superar 5 MB.")
    return errores


def validar_documento(documento):
    """RF-012: errores del documento adjunto (vacía si está bien). Se acepta solo PDF de hasta 5 MB, y se revisa el
    contenido, no solo el nombre: un archivo renombrado .pdf que no empieza como PDF se rechaza."""
    errores = []
    if not documento.name.lower().endswith('.pdf'):
        errores.append("El documento debe ser PDF.")
    if documento.size > settings.MAX_DOCUMENTO_EVIDENCIA:
        errores.append("El documento no puede superar 5 MB.")
    if not errores:
        inicio = documento.read(5)
        documento.seek(0)
        if inicio != b'%PDF-':
            errores.append("Envíe un documento PDF válido. El archivo que envió no es un PDF.")
    return errores


def territorios_para(usuario):
    """Territorios que puede elegir el usuario: los de su delegación (o todos, si no tiene delegación)."""
    territorios = Territorio.objects.filter(estado='ACTIVO').select_related('delegacion')
    if usuario.delegacion_id is not None:
        territorios = territorios.filter(delegacion_id=usuario.delegacion_id)
    return territorios


def funcionarios_para(usuario, actividad=None):
    """Funcionarios que se pueden elegir en el formulario. Solo el Administrador elige:
    - al REGISTRAR (o agregar al Tubo), el Funcionario para quien la ingresa, entre todos los del sistema. Es
      obligatorio: al Admin no se le asignan actividades (registrar_actividad la deja a nombre de ese Funcionario);
    - al MODIFICAR, otro encargado entre los Funcionarios de la delegación de la actividad.
    Para el resto la lista queda vacía, el campo no se muestra y cualquier valor enviado se rechaza: el Funcionario no
    asigna su actividad a otro y la gestión del Delegado es suya. El Delegado cambia el encargado desde el detalle."""
    if not usuario.es_administrador() or (actividad is not None and actividad.es_gestion):
        return Usuario.objects.none()
    funcionarios = Usuario.objects.filter(is_active=True, roles_asignados__rol__codigo='Funcionario').select_related('delegacion', 'territorio')
    if actividad is not None:
        funcionarios = funcionarios.filter(delegacion_id=actividad.delegacion_id).exclude(pk=actividad.usuario_id)
    return funcionarios.exclude(pk=usuario.pk).distinct().order_by('first_name', 'last_name')


def solicitudes_para(usuario):
    """Solicitudes sociales visibles: las de la delegación del usuario (Administrador y Coordinador, todas)."""
    solicitudes = AtencionSocial.objects.select_related('usuario', 'usuario__delegacion', 'tipo_atencion')
    if not usuario.tiene_rol(['Admin', 'Coordinador']):
        solicitudes = solicitudes.filter(usuario__delegacion_id=usuario.delegacion_id)
    return solicitudes.order_by('-fecha')


def inicio_semana_abierta(hoy):
    """Primer día en que todavía se pueden ingresar actividades ya realizadas. Se trabaja de lunes a viernes y la
    semana se cierra el lunes siguiente: el lunes aún se ingresa lo de la semana pasada; desde el martes, solo lo
    de la semana en curso."""
    lunes = hoy - timedelta(days=hoy.weekday())
    if hoy.weekday() == 0:
        return lunes - timedelta(days=7)
    return lunes


def actividades_ingresadas_hoy(usuario):
    """Cuántas actividades ingresó hoy el usuario (por fecha de ingreso, sin importar su fecha de realización).
    Se usa un rango de fecha y hora en vez de fecha__date: así funciona aunque MySQL no tenga cargadas las
    zonas horarias."""
    hoy = timezone.localdate()
    inicio = timezone.make_aware(datetime.combine(hoy, time.min))
    return Actividad.objects.filter(usuario=usuario, fecha__gte=inicio, fecha__lt=inicio + timedelta(days=1)).count()


# ---------------------------------------------------------------------------
# Solicitante: lo comparten Agregar atención y Agregar actividad
# ---------------------------------------------------------------------------
OPCIONES_CARGO = [('', 'Seleccione el cargo...')] + list(cargos_representante)


class SolicitanteMixin:
    """Persona atendida, identificada por su RUT (obligatorio).
    - Si el RUT está registrado, nombre y teléfono se completan con sus datos (y si se corrigen, se actualizan).
    - Si no está, se pregunta "¿Desea agregar solicitante al sistema?": con "Sí" (agregar_solicitante) se registra
      al guardar, y puede quedar como presidente, secretario o tesorero de una organización.
    El formulario que lo usa llama a agregar_campos_solicitante() en __init__ y a resolver_solicitante() en clean()."""

    def agregar_campos_solicitante(self):
        self.fields['rut_solicitante'] = forms.CharField(max_length=15, required=False, label="RUT del solicitante")
        self.fields['nombre_solicitante'] = forms.CharField(max_length=200, required=False, label="Nombre del solicitante")
        self.fields['telefono_solicitante'] = forms.CharField(max_length=20, required=False, label="Teléfono")
        # RUT y teléfono también se revisan al escribir: static/js/validaciones.js
        self.fields['agregar_solicitante'] = forms.BooleanField(required=False, widget=forms.HiddenInput)
        self.fields['organizacion'] = forms.ModelChoiceField(queryset=Organizacion.objects.filter(estado='ACTIVO'),
                                                             required=False,
                                                             label="Organización que representa (opcional)",
                                                             empty_label="No representa a una organización")
        self.fields['cargo'] = forms.ChoiceField(choices=OPCIONES_CARGO, required=False, label="Cargo en la organización")
        self.solicitante = None          # el registrado (o el recién creado, después de guardar)
        self.nuevo_solicitante = False   # True: se crea al guardar
        self.cambio_solicitante = None   # para la auditoría: ('CREACION' o 'MODIFICACION', antes, después)

    def datos_iniciales_solicitante(self, solicitante):
        """Para modificar: el formulario parte con los datos del solicitante guardado."""
        if solicitante is not None and not self.is_bound:
            self.initial.update({'rut_solicitante': solicitante.rut, 'nombre_solicitante': solicitante.nombre,
                                 'telefono_solicitante': solicitante.telefono})

    def resolver_solicitante(self, datos):
        texto = (datos.get('rut_solicitante') or '').strip()
        if not texto:
            self.add_error('rut_solicitante', "Ingrese el RUT del solicitante: sin él, no queda registrado a quién se atendió.")
            return
        rut = limpiar_rut(texto)
        if len(rut) > 12 or not validar_rut(rut):
            self.add_error('rut_solicitante', "El RUT no es válido.")
            return
        datos['rut_solicitante'] = rut
        nombre = (datos.get('nombre_solicitante') or '').strip()
        telefono = (datos.get('telefono_solicitante') or '').strip()
        self.solicitante = Solicitante.objects.filter(rut=rut).first()
        if self.solicitante is not None:
            nombre = nombre or self.solicitante.nombre
            telefono = telefono or self.solicitante.telefono
        elif not datos.get('agregar_solicitante'):
            self.add_error('rut_solicitante', "Este RUT no está registrado. ¿Desea agregar solicitante al sistema? "
                                              "Confirme para registrarlo.")
            return
        else:
            self.nuevo_solicitante = True
            self.revisar_cargo(datos)
        if not nombre:
            self.add_error('nombre_solicitante', "Indique el nombre del solicitante.")
        if not telefono:
            self.add_error('telefono_solicitante', "Indique el teléfono del solicitante.")
        elif normalizar_telefono(telefono) is None:
            self.add_error('telefono_solicitante', MENSAJE_TELEFONO)
        else:
            telefono = normalizar_telefono(telefono)  # siempre en el mismo formato: +56 9 1234 5678
        datos['nombre_solicitante'] = nombre
        datos['telefono_solicitante'] = telefono

    def revisar_cargo(self, datos):
        """Organización y cargo van juntos, y cada cargo lo ocupa una sola persona por organización."""
        organizacion, cargo = datos.get('organizacion'), datos.get('cargo')
        if organizacion and not cargo:
            self.add_error('cargo', "Indique el cargo que ocupa en la organización.")
        elif cargo and not organizacion:
            self.add_error('organizacion', "Indique la organización en que ocupa ese cargo.")
        elif organizacion:
            ocupado = Representante.objects.filter(organizacion=organizacion, cargo=cargo).select_related('solicitante').first()
            if ocupado is not None:
                self.add_error('cargo', f"{organizacion} ya tiene {ocupado.get_cargo_display().lower()}: {ocupado.solicitante}.")

    def guardar_solicitante(self):
        """Crea el solicitante nuevo (y su cargo) o actualiza nombre y teléfono del registrado si se corrigieron."""
        datos = self.cleaned_data
        nombre, telefono = datos['nombre_solicitante'], datos['telefono_solicitante']
        if self.nuevo_solicitante:
            try:
                with transaction.atomic():
                    self.solicitante = Solicitante.objects.create(rut=datos['rut_solicitante'], nombre=nombre,
                                                                  telefono=telefono)
            except IntegrityError:
                # Otra persona registró este RUT mientras se llenaba el formulario: se usa ese solicitante (lectura
                # con bloqueo para ver la fila recién guardada) en vez de responder con un error 500
                self.solicitante = Solicitante.objects.select_for_update().get(rut=datos['rut_solicitante'])
                self.cambio_solicitante = None
                return self.solicitante
            if datos.get('organizacion') and datos.get('cargo'):
                Representante.objects.create(organizacion=datos['organizacion'], solicitante=self.solicitante,
                                             cargo=datos['cargo'])
            self.cambio_solicitante = ('CREACION', '', str(self.solicitante))
        elif (self.solicitante.nombre, self.solicitante.telefono) != (nombre, telefono):
            antes = f"{self.solicitante} - {self.solicitante.telefono}"
            self.solicitante.nombre, self.solicitante.telefono = nombre, telefono
            self.solicitante.save()
            self.cambio_solicitante = ('MODIFICACION', antes, f"{self.solicitante} - {telefono}")
        return self.solicitante


MODOS_REGISTRO = (
    ('REALIZADA', 'Actividad realizada'),
    ('PROGRAMAR', 'Programar para una fecha'),
)


class ActividadForm(SolicitanteMixin, forms.Form):
    """Registrar una actividad. La fecha de ingreso se guarda sola; la fecha de realización la elige quien registra:
    - hoy o antes: queda realizada y pasa a validación. La foto es opcional; su descripción, solo si hay foto;
    - después de hoy: queda como compromiso pendiente (PROGRAMADA).
    tubo=True es el formulario del Tubo de Trabajo (depende de factores externos): la fecha es opcional, no se
    agrega evidencia y la actividad queda EN_TUBO hasta que se realice."""
    solicitud_problema = forms.CharField(label="Descripción de la actividad / solicitud / problema",
                                        widget=forms.Textarea(attrs={'rows': 3}))
    accion = forms.CharField(max_length=255, label="Acción")
    item = forms.ModelChoiceField(queryset=Catalogo.objects.none(), label="Ítem / comisión a medir",
                                empty_label="Seleccione una opción...")
    territorio = forms.ModelChoiceField(queryset=Territorio.objects.none(), label="Territorio / sector",
                                        empty_label="Seleccione un territorio...")
    fecha_realizacion = forms.DateField(required=False, label="Fecha de realización",
                                        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))
    # Qué se registra: una actividad ya realizada (pasa a validación) o una que se programa para una fecha futura.
    # Si no se envía (formularios antiguos o edición), se deduce de la fecha
    modo = forms.ChoiceField(required=False, choices=MODOS_REGISTRO, label="¿Qué desea registrar?")
    comentario = forms.CharField(required=False, label="Descripción de la fotografía",
                                widget=forms.Textarea(attrs={'rows': 2}))
    imagen = forms.ImageField(required=False, label="Fotografía")
    documento = forms.FileField(required=False, label="Documento PDF")
    encargado = forms.ModelChoiceField(queryset=Usuario.objects.none(), required=False, label="Encargado de la actividad",
                                    empty_label="Quien registra")
    solicitud = forms.ModelChoiceField(queryset=AtencionSocial.objects.none(), required=False,
                                    label="Vincular a una solicitud social")
    # Persona atendida: los campos del solicitante (RUT obligatorio) los agrega SolicitanteMixin

    def __init__(self, *args, usuario=None, actividad=None, tubo=False, **kwargs):
        """actividad: la que se modifica (modo edición). En edición no se aplica el máximo diario, y el cierre de
        semana solo se revisa si cambia la fecha de realización. Una actividad del Tubo se edita con tubo=True."""
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        self.actividad = actividad
        self.tubo = tubo
        self.solicitud_encontrada = None  # solicitud social que el sistema vinculó sola, por el solicitante
        self.agregar_campos_solicitante()
        self.datos_iniciales_solicitante(actividad.solicitante if actividad is not None else None)
        self.fields['item'].queryset = Catalogo.objects.filter(tipo='ITEM_GESTION', estado='ACTIVO').order_by('id')
        self.fields['territorio'].queryset = territorios_para(usuario) if usuario else Territorio.objects.none()
        if usuario is not None:
            self.fields['encargado'].queryset = funcionarios_para(usuario, actividad)
            self.fields['solicitud'].queryset = solicitudes_para(usuario)
        if not self.is_bound and not tubo:
            self.initial.setdefault('fecha_realizacion', timezone.localdate())

    def vincular_solicitud(self, datos):
        """La solicitud social y la persona atendida deben coincidir. Sin solicitud elegida, si el solicitante tiene
        una sola solicitud sin atender, la actividad se vincula sola a ella."""
        solicitud = datos.get('solicitud')
        if 'rut_solicitante' in self.errors:
            return
        if solicitud is not None:
            if self.solicitante is None or solicitud.solicitante_id != self.solicitante.pk:
                self.add_error('solicitud', f"La solicitud {solicitud.codigo()} es de {solicitud.solicitante}, "
                                            f"no de la persona atendida.")
            elif not solicitud.admite_gestion(excluir=self.actividad):
                # RF-015: hasta 3 gestiones por atención (al modificar, la actividad misma no se cuenta)
                self.add_error('solicitud', f"La solicitud {solicitud.codigo()} ya tiene {MAX_GESTIONES_ATENCION} "
                                            f"gestiones, el máximo permitido.")
            return
        if self.solicitante is None:  # persona nueva: todavía no tiene solicitudes
            return
        candidatas = [s for s in self.fields['solicitud'].queryset.filter(solicitante=self.solicitante)
                      if s.estado() != 'ATENDIDA' and s.admite_gestion()]
        if len(candidatas) == 1:
            self.solicitud_encontrada = candidatas[0]
            datos['solicitud'] = candidatas[0]

    def registra_para_funcionario(self):
        """El Administrador no registra actividades propias: al registrar, elige el Funcionario que la realiza."""
        return self.usuario is not None and self.actividad is None and self.usuario.es_administrador()

    def revisar_funcionario_elegido(self, datos):
        """Funcionario obligatorio, y el territorio debe ser de su delegación (así la ve y la valida su Delegado)."""
        funcionario, territorio = datos.get('encargado'), datos.get('territorio')
        if funcionario is None:
            if 'encargado' not in self.errors:
                self.add_error('encargado', "Elija el funcionario que realizará la actividad.")
            return
        if territorio is not None and territorio.delegacion_id != funcionario.delegacion_id:
            self.add_error('territorio', f"El territorio no pertenece a la delegación de {funcionario} "
                                         f"({funcionario.delegacion or 'sin delegación'}).")

    def es_gestion(self):
        """Lo que ingresa el Delegado es una gestión: queda registrada, pero no suma puntaje."""
        return self.usuario is not None and self.usuario.es_delegado()

    def revisar_reglas_de_ingreso(self, datos, hoy):
        """Máximo de actividades por día (el Administrador queda exento) y cierre de la semana."""
        if self.usuario is not None and self.actividad is None and not self.usuario.es_administrador():
            if actividades_ingresadas_hoy(self.usuario) >= MAX_ACTIVIDADES_DIA:
                self.add_error(None, f"Ya ingresó {MAX_ACTIVIDADES_DIA} actividades hoy, el máximo diario. Ingrese sus "
                                     "actividades cada día, sin acumularlas.")
        fecha = datos.get('fecha_realizacion')
        cambio_fecha = self.actividad is None or fecha != self.actividad.fecha_realizacion
        if fecha is not None and fecha <= hoy and cambio_fecha:
            desde = inicio_semana_abierta(hoy)
            if fecha < desde:
                self.add_error('fecha_realizacion', f"La semana de esa fecha ya está cerrada: solo se pueden ingresar "
                                                    f"actividades desde el {desde:%d/%m/%Y}.")

    def clean_imagen(self):
        imagen = self.cleaned_data.get('imagen')
        if imagen:
            for error in validar_imagen(imagen):
                self.add_error('imagen', error)
        return imagen

    def clean_documento(self):
        documento = self.cleaned_data.get('documento')
        if documento:
            errores = validar_documento(documento)
            if errores:
                raise forms.ValidationError(errores)
        return documento

    def clean(self):
        datos = super().clean()
        hoy = timezone.localdate()
        if not (datos.get('rut_solicitante') or '').strip() and datos.get('solicitud') is not None:
            datos['rut_solicitante'] = datos['solicitud'].solicitante.rut  # la persona de la solicitud elegida
        self.resolver_solicitante(datos)
        self.vincular_solicitud(datos)
        self.revisar_reglas_de_ingreso(datos, hoy)
        if self.es_gestion():
            datos['encargado'] = None  # la gestión es del propio Delegado
        if self.registra_para_funcionario():
            self.revisar_funcionario_elegido(datos)
        fecha = datos.get('fecha_realizacion')
        if self.tubo:
            # En el Tubo todavía no se realiza: sin evidencia, y la fecha es opcional (si se elige, no puede ser pasada)
            cambio_fecha = self.actividad is None or fecha != self.actividad.fecha_realizacion
            if fecha is not None and fecha < hoy and cambio_fecha:
                self.add_error('fecha_realizacion', "La fecha de realización no puede ser anterior a hoy.")
            datos['comentario'] = ''
            datos['imagen'] = None
            datos['documento'] = None
            return datos

        modo = datos.get('modo') or ('PROGRAMAR' if fecha is not None and fecha > hoy else 'REALIZADA')
        datos['modo'] = modo
        if fecha is None:
            if 'fecha_realizacion' not in self.errors:
                self.add_error('fecha_realizacion', "Indique la fecha en que se realizará." if modo == 'PROGRAMAR'
                               else "Indique la fecha en que la realizó.")
            return datos
        if modo == 'PROGRAMAR':
            # Compromiso: se fija la fecha en que se realizará y la evidencia se agrega cuando se realice
            if fecha <= hoy and (self.actividad is None or fecha != self.actividad.fecha_realizacion):
                self.add_error('fecha_realizacion', "Para programar la actividad, elija una fecha posterior a hoy.")
            datos['comentario'] = ''
            datos['imagen'] = None
            datos['documento'] = None
            return datos
        # Realizada: pasa a validación con o sin evidencia (la evidencia es opcional y la descripción de la
        # actividad basta); la descripción de la foto solo acompaña a la foto
        if fecha > hoy:
            self.add_error('fecha_realizacion', "Una actividad realizada no puede tener una fecha futura. Para una "
                                                "fecha futura, elija Programar para una fecha.")
        if (datos.get('comentario') or '').strip() and not datos.get('imagen'):
            self.add_error('imagen', "Para agregar una descripción, suba la fotografía.")
        return datos

    def estado_inicial(self):
        """Estado con el que nace la actividad según lo que se llenó."""
        datos = self.cleaned_data
        if self.tubo:
            return 'EN_TUBO'
        if datos.get('modo') == 'PROGRAMAR':
            return 'PROGRAMADA'
        return 'EVIDENCIA_INGRESADA'


class EvidenciaForm(forms.Form):
    """Informar que la actividad se realizó. La evidencia es opcional: la actividad puede marcarse realizada sin ella
    (el Delegado o el Administrador deciden si suma puntaje). Si se agrega evidencia, la fotografía es lo principal y la
    descripción solo se acepta junto con una fotografía."""
    comentario = forms.CharField(required=False, label="Descripción de la fotografía",
                                 widget=forms.Textarea(attrs={'rows': 2}))
    imagen = forms.ImageField(required=False, label="Fotografía")
    documento = forms.FileField(required=False, label="Documento PDF")

    def clean_comentario(self):
        return self.cleaned_data['comentario'].strip()

    def clean_imagen(self):
        imagen = self.cleaned_data.get('imagen')
        if imagen:
            errores = validar_imagen(imagen)
            if errores:
                raise forms.ValidationError(errores)
        return imagen

    def clean_documento(self):
        documento = self.cleaned_data.get('documento')
        if documento:
            errores = validar_documento(documento)
            if errores:
                raise forms.ValidationError(errores)
        return documento

    def clean(self):
        datos = super().clean()
        if datos.get('comentario') and not datos.get('imagen') and 'imagen' not in self.errors:
            self.add_error('imagen', "Para agregar una descripción, suba la fotografía.")
        return datos


class FechaRealizacionForm(forms.Form):
    """Asignar (o cambiar) la fecha en que se realizará una actividad pendiente."""
    fecha_realizacion = forms.DateField(label="Fecha en que se realizará", widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))

    def clean_fecha_realizacion(self):
        fecha = self.cleaned_data['fecha_realizacion']
        if fecha < timezone.localdate():
            raise forms.ValidationError("La fecha no puede ser anterior a hoy.")
        return fecha


class ComentarioForm(forms.Form):
    """Actualización de la bitácora de la actividad."""
    texto = forms.CharField(label="Nueva actualización", max_length=2000, widget=forms.Textarea(attrs={'rows': 2}))

    def clean_texto(self):
        texto = self.cleaned_data['texto'].strip()
        if not texto:
            raise forms.ValidationError("Escriba la actualización.")
        return texto


class EncargadoForm(forms.Form):
    """Asignar el Funcionario encargado de una actividad pendiente."""
    encargado = forms.ModelChoiceField(queryset=None, label="Funcionario encargado", empty_label="Seleccione...")

    def __init__(self, *args, candidatos=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['encargado'].queryset = candidatos


class AtencionForm(SolicitanteMixin, forms.ModelForm):
    """Solicitud social de una persona natural. La fecha de ingreso y quién la registra se guardan solos.
    El solicitante (RUT, nombre y teléfono) se busca o se registra con SolicitanteMixin."""
    class Meta:
        model = AtencionSocial
        fields = ['detalle_solicitud', 'accion_pendiente', 'tipo_atencion', 'subtipo_atencion', 'requiere_visita']
        labels = {'requiere_visita': "Requiere visita domiciliaria"}
        widgets = {'detalle_solicitud': forms.Textarea(attrs={'rows': 3}),
                   'accion_pendiente': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['tipo_atencion'].queryset = Catalogo.objects.filter(tipo='TIPO_ATENCION', estado='ACTIVO')
        self.fields['subtipo_atencion'].queryset = Catalogo.objects.filter(tipo='SUBTIPO_ATENCION', estado='ACTIVO')
        self.fields['tipo_atencion'].empty_label = "Seleccione el tipo..."
        self.fields['subtipo_atencion'].empty_label = "Sin subtipo"
        self.fields['detalle_solicitud'].required = True  # sin esto la atención no dice qué se pidió
        self.agregar_campos_solicitante()
        self.datos_iniciales_solicitante(self.instance.solicitante if self.instance.solicitante_id else None)

    def clean(self):
        datos = super().clean()
        self.resolver_solicitante(datos)
        tipo = datos.get('tipo_atencion')
        subtipo = datos.get('subtipo_atencion')
        if tipo and subtipo and subtipo.padre_id not in (None, tipo.pk):
            self.add_error('subtipo_atencion', "El subtipo no corresponde al tipo de atención elegido.")
        return datos


class OrganizacionForm(forms.ModelForm):
    """Edición de una organización. El estado se cambia desde el botón de la lista, no desde este formulario.
    El Delegado solo edita organizaciones de su delegación y no puede moverlas a otra."""

    class Meta:
        model = Organizacion
        fields = ['nombre', 'tipo', 'domicilio_legal', 'delegacion', 'socios_activos',
                  'fecha_constitucion', 'numero_registro_pj', 'fecha_inscripcion',
                  'numero_registro_directorio']
        labels = {
            'nombre': "Organización",
            'domicilio_legal': "Domicilio legal",
            'delegacion': "Territorio / delegación",
            'socios_activos': "Socios activos",
            'fecha_constitucion': "Fecha de constitución",
            'numero_registro_pj': "N° registro personalidad jurídica",
            'fecha_inscripcion': "Fecha de inscripción en el registro",
            'numero_registro_directorio': "N° registro de directorio",
        }
        widgets = {
            # format: el campo de fecha del navegador solo acepta AAAA-MM-DD. Sin él, al editar, las fechas guardadas
            # se mostraban vacías y el formulario exigía volver a escribirlas (defecto D-12, prueba CP-SEL-034)
            'fecha_constitucion': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'fecha_inscripcion': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'socios_activos': forms.NumberInput(attrs={'min': 0}),
            'numero_registro_directorio': forms.NumberInput(attrs={'min': 0}),
        }

    def __init__(self, *args, puede_cambiar_delegacion=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['delegacion'].queryset = self.fields['delegacion'].queryset.order_by('nombre_visible')
        self.fields['delegacion'].empty_label = "Sin delegación"
        if not puede_cambiar_delegacion:
            self.fields['delegacion'].disabled = True
        for field in self.fields.values():
            if isinstance(field.widget, forms.Select):
                field.widget.attrs.setdefault('class', 'form-select')
            else:
                field.widget.attrs.setdefault('class', 'form-control')
