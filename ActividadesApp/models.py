from django.conf import settings
from django.db import models
from django.utils import timezone

from ActividadesApp.choices import (estados_actividad, estados_evidencia, decisiones,
                                    ESTADOS_PENDIENTES, cargos_representante, tipos_organizacion,
                                    MAX_GESTIONES_ATENCION, estados_tubo)
from UsuarioApp.choices import estados_registro

# Días antes de la fecha de realización en que un compromiso se marca "por vencer"
DIAS_POR_VENCER = 3


class Territorio(models.Model):
    """Sector o territorio de una delegación. El formulario de actividades lo ofrece como lista."""
    nombre = models.CharField(max_length=150, verbose_name="Nombre")
    delegacion = models.ForeignKey('UsuarioApp.Delegacion', on_delete=models.PROTECT, null=True, blank=True, related_name='territorios', verbose_name="Delegación")
    estado = models.CharField(max_length=10, choices=estados_registro, default='ACTIVO', verbose_name="Estado")

    def __str__(self):
        return self.nombre

    class Meta:
        db_table = "territorio"
        verbose_name = "Territorio"
        verbose_name_plural = "Territorios"
        ordering = ["delegacion__nombre", "nombre"]
        constraints = [models.UniqueConstraint(fields=['nombre', 'delegacion'], name='territorio_unico_por_delegacion')]


class Actividad(models.Model):
    """Actividad territorial de un funcionario. Se registra con la fecha en que se realiza:
    - Hoy o antes: queda realizada (EVIDENCIA_INGRESADA) y pasa a validación, con foto o sin ella.
    - Fecha futura: es un compromiso (PROGRAMADA), pendiente hasta que se realice.
    - Depende de factores externos: se agrega desde el Tubo de Trabajo (EN_TUBO) y sigue ahí, con o sin fecha,
      hasta que se realice.
    Una actividad pendiente puede tener un encargado (un Funcionario) que la realiza, y puede vincularse a una
    solicitud social (AtencionSocial) registrada antes por un funcionario."""
    # Fecha y hora de ingreso: se guarda sola. Solo el Administrador puede corregirla
    fecha = models.DateTimeField(default=timezone.now, verbose_name="Fecha de ingreso")
    solicitud_problema = models.TextField(verbose_name="Actividad / solicitud / problema")
    # Ya no se pide al registrar una actividad (la acción concreta se pide en la Atención Social). Se conserva para
    # las actividades antiguas que la tienen
    accion = models.CharField(max_length=255, blank=True, default="", db_default="", verbose_name="Acción (registros anteriores)")
    territorio = models.ForeignKey(Territorio, on_delete=models.PROTECT, null=True, blank=True, related_name='actividades', verbose_name="Territorio / sector")
    depende_externos = models.BooleanField(default=False, verbose_name="¿Depende de factores externos? (Tubo de Trabajo)")
    # Fecha de realización: la elige quien registra. En el Tubo puede quedar vacía y agregarse después
    fecha_realizacion = models.DateField(null=True, blank=True, verbose_name="Fecha de realización")
    # Seguimiento en el Tubo (solo si depende de factores externos): Ingresado, Pendiente o En proceso los elige
    # el responsable; Realizado lo calcula seguimiento_tubo() cuando ya se registró la ejecución
    estado_tubo = models.CharField(max_length=10, choices=estados_tubo, default='INGRESADO', verbose_name="Seguimiento en el Tubo")
    estado = models.CharField(max_length=20, choices=estados_actividad, default='EVIDENCIA_INGRESADA', verbose_name="Estado")
    item = models.ForeignKey('UsuarioApp.Catalogo', on_delete=models.PROTECT, related_name='actividades_item', limit_choices_to={'tipo': 'ITEM_GESTION'}, verbose_name="Ítem de gestión")
    periodo = models.ForeignKey('IndicadoresApp.Periodo', on_delete=models.PROTECT, related_name='actividades', verbose_name="Periodo")
    servicio = models.ForeignKey('UsuarioApp.Catalogo', on_delete=models.PROTECT, null=True, blank=True, related_name='actividades_servicio', limit_choices_to={'tipo': 'SERVICIO'}, verbose_name="Servicio")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='actividades', verbose_name="Registrada por")
    encargado = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='actividades_a_cargo', verbose_name="Encargado")
    # Delegación donde se registró: la de su titular en ese momento. Si el funcionario se cambia de delegación, lo que
    # registró antes se queda en la antigua (la ve y la valida ese Delegado, y cuenta en su Resumen); lo nuevo va a la
    # nueva. Se completa sola al crear la actividad (save)
    delegacion = models.ForeignKey('UsuarioApp.Delegacion', on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='actividades_registradas', verbose_name="Delegación (al registrarla)")
    # Gestión: actividad que ingresa el Delegado. Queda registrada, pero nunca suma puntaje
    es_gestion = models.BooleanField(default=False, verbose_name="Gestión del Delegado (sin puntaje)")
    solicitud = models.ForeignKey('AtencionSocial', on_delete=models.SET_NULL, null=True, blank=True, related_name='actividades', verbose_name="Solicitud social vinculada")
    # Persona atendida (requerimiento de la municipalidad: sin ella la actividad no tiene puntaje). Sus datos (RUT,
    # nombre y teléfono) están solo en Solicitante. El formulario la exige; queda vacía en actividades antiguas
    solicitante = models.ForeignKey('Solicitante', on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='actividades', verbose_name="Persona atendida")

    def __str__(self):
        return f"{self.folio()} - {self.solicitud_problema[:60]}"

    # ----- atributos derivados (/) del diagrama -----
    def save(self, *args, **kwargs):
        if self._state.adding and self.delegacion_id is None and self.usuario_id is not None:
            self.delegacion_id = self.usuario.delegacion_id  # la delegación de su titular al registrarla
        super().save(*args, **kwargs)

    def folio(self):
        return f"ACT{self.pk}"

    def pendiente(self):
        """Todavía no se realiza: compromiso con fecha (PROGRAMADA) o en el Tubo (EN_TUBO)."""
        return self.estado in ESTADOS_PENDIENTES

    def es_compromiso(self):
        """Compromiso = actividad pendiente con una fecha de realización."""
        return self.estado == 'PROGRAMADA'

    def en_tubo(self):
        return self.estado == 'EN_TUBO'

    def seguimiento_tubo(self):
        """Etapa de la actividad en el Tubo: Realizado si ya tiene la ejecución registrada (evidencia ingresada o
        validada); si no, el que eligió su responsable. None si la actividad no es del Tubo."""
        if not self.depende_externos:
            return None
        if self.estado in ('EVIDENCIA_INGRESADA', 'VALIDADA'):
            return 'REALIZADO'
        return self.estado_tubo if self.estado_tubo != 'REALIZADO' else 'EN_PROCESO'

    def get_seguimiento_tubo_display(self):
        return dict(estados_tubo).get(self.seguimiento_tubo(), '')

    def vencido(self):
        """Pendiente (compromiso o del Tubo) con la fecha de realización ya pasada."""
        return self.pendiente() and self.fecha_realizacion is not None and timezone.localdate() > self.fecha_realizacion

    def proximo_a_vencer(self):
        if not self.pendiente() or self.fecha_realizacion is None:
            return False
        dias = (self.fecha_realizacion - timezone.localdate()).days
        return 0 <= dias <= DIAS_POR_VENCER

    def completada(self):
        """La validación completa la actividad."""
        return self.estado == 'VALIDADA'

    def validacion_vigente(self):
        """Validación de la última evidencia (None si todavía no se revisa)."""
        evidencia = self.evidencia_vigente()
        if evidencia is None:
            return None
        return Validacion.objects.filter(evidencia=evidencia).first()

    def otorga_puntaje(self):
        """Suma puntaje solo si está validada, no es una gestión del Delegado y quien validó marcó que lleva punto."""
        if not self.completada() or self.es_gestion:
            return False
        validacion = self.validacion_vigente()
        return validacion is None or validacion.otorga_puntaje

    def responsable(self):
        """Quien debe realizarla: el encargado si se asignó, si no quien la registró."""
        return self.encargado or self.usuario

    def evidencia_vigente(self):
        """La última evidencia (comentario + foto opcional)."""
        return self.evidencias.filter(es_avance=False).order_by('-version').first()

    def avances(self):
        """Evidencias de avance de una actividad del Tubo de Trabajo (no deciden el estado: lo decide el cierre)."""
        return self.evidencias.filter(es_avance=True).order_by('-version')

    # Nombre anterior, lo siguen usando algunas plantillas y pruebas
    
    # ----- operaciones -----
    def es_responsable(self, usuario):
        return usuario.pk in (self.usuario_id, self.encargado_id)

    def puede_registrar_evidencia(self, usuario=None):
        """Agrega la evidencia quien la registró o su encargado: si está pendiente o fue rechazada."""
        if usuario is not None and not self.es_responsable(usuario):
            return False
        return self.estado in ESTADOS_PENDIENTES + ['RECHAZADA']

    # Nombre anterior
    
    def sincronizar_estado(self):
        """El estado sigue a la última evidencia. Sin evidencia, la actividad está pendiente: en el Tubo si
        depende de factores externos (tenga o no fecha); si no, programada."""
        evidencia = self.evidencia_vigente()
        if evidencia is None:
            self.estado = 'EN_TUBO' if self.depende_externos else 'PROGRAMADA'
        elif evidencia.estado_revision == 'APROBADA':
            self.estado = 'VALIDADA'
        elif evidencia.estado_revision == 'RECHAZADA':
            self.estado = 'RECHAZADA'
        else:
            self.estado = 'EVIDENCIA_INGRESADA'
        self.save()

    class Meta:
        db_table = "actividad"
        verbose_name = "Actividad"
        verbose_name_plural = "Actividades"
        ordering = ["-fecha"]
        # Filtros frecuentes: pendientes, compromisos de Hitos y Tubo por estado y fecha de realización;
        # listas ordenadas por fecha de ingreso
        indexes = [models.Index(fields=["estado", "fecha_realizacion"], name="actividad_estado_fecha_idx"),
                   models.Index(fields=["fecha"], name="actividad_fecha_idx")]
        permissions = [
            ("asignar_encargado", "Puede asignar encargado")
        ]


class ComentarioActividad(models.Model):
    """Bitácora de la actividad: actualizaciones de lo que está pasando, con su fecha de ingreso."""
    texto = models.TextField(verbose_name="Comentario")
    fecha = models.DateTimeField(default=timezone.now, verbose_name="Fecha de ingreso")
    actividad = models.ForeignKey(Actividad, on_delete=models.CASCADE, related_name='comentarios', verbose_name="Actividad")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='comentarios_actividad', verbose_name="Escrito por")

    def __str__(self):
        return f"{self.actividad.folio()} {self.fecha:%d/%m/%Y %H:%M}"

    class Meta:
        db_table = "comentario_actividad"
        verbose_name = "Comentario de actividad"
        verbose_name_plural = "Comentarios de actividad"
        ordering = ["-fecha"]


class Evidencia(models.Model):
    """Registro de que la actividad se realizó, que pasa a validación. La fotografía es opcional, y la descripción
    solo acompaña a la foto. Si se rechaza, el nuevo registro es una nueva versión que reemplaza a la anterior."""
    version = models.PositiveSmallIntegerField(default=1, verbose_name="Versión")
    imagen = models.ImageField(upload_to='evidencias/', blank=True, default="", verbose_name="Fotografía (opcional, JPG/PNG, máx. 5 MB)")
    comentario = models.TextField(blank=True, default="", verbose_name="Descripción de la fotografía")
    # RF-012: además de la fotografía se puede adjuntar un documento (acta, lista de asistencia, oficio) en PDF.
    # db_default: datos_iniciales.sql inserta evidencias sin esta columna
    documento = models.FileField(upload_to='evidencias/documentos/', blank=True, default="", db_default="",
                                 max_length=150, verbose_name="Documento (opcional, PDF, máx. 5 MB)")
    fecha = models.DateTimeField(default=timezone.now, verbose_name="Fecha")
    # Avance de una actividad del Tubo de Trabajo: el Delegado lo revisa (aprueba o rechaza), pero la actividad sigue
    # en el Tubo hasta que el Delegado decide cerrarla como realizada. Solo el cierre suma puntaje
    es_avance = models.BooleanField(default=False, db_default=False, verbose_name="Avance del Tubo de Trabajo")
    estado_revision = models.CharField(max_length=10, choices=estados_evidencia, default='PENDIENTE', verbose_name="Estado de revisión")
    actividad = models.ForeignKey(Actividad, on_delete=models.CASCADE, related_name='evidencias', verbose_name="Actividad")
    reemplaza_a = models.OneToOneField('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='reemplazada_por', verbose_name="Reemplaza a")

    def __str__(self):
        return f"{self.codigo()} v{self.version}"

    def codigo(self):
        return f"ORC{self.pk}"

    class Meta:
        db_table = "evidencia"
        verbose_name = "Evidencia"
        verbose_name_plural = "Evidencias"
        ordering = ["-fecha"]
        permissions = [
            ("validar_evidencia", "Puede validar la evidencia")
        ]


class Validacion(models.Model):
    """Decisión del Delegado (o Coordinador/Admin) sobre una evidencia: aprobar (completa la actividad) o rechazar
    (la evidencia no es válida y se debe resubir; la actividad no se anula). Una por evidencia."""
    decision = models.CharField(max_length=10, choices=decisiones, verbose_name="Decisión")
    observacion = models.TextField(blank=True, default="", verbose_name="Observación")
    fecha = models.DateTimeField(default=timezone.now, verbose_name="Fecha")
    evidencia = models.OneToOneField(Evidencia, on_delete=models.CASCADE, related_name='validacion', verbose_name="Evidencia")
    verificador = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name='validaciones', verbose_name="Verificado por")
    # El validador decide si la actividad lleva punto: la coordinación previa (correos, salón, invitaciones) no lo
    # lleva; la acción realizada sí. Se puede cambiar después y el cambio queda en la auditoría
    otorga_puntaje = models.BooleanField(default=True, verbose_name="¿Suma puntaje?")

    def __str__(self):
        return f"{self.evidencia.codigo()}: {self.decision}"

    class Meta:
        db_table = "validacion"
        verbose_name = "Validación"
        verbose_name_plural = "Validaciones"
        ordering = ["-fecha"]


# ---------------------------------------------------------------------------
# Gestión social: organizaciones comunitarias, solicitantes (personas atendidas), representantes y atenciones
# ---------------------------------------------------------------------------
class Organizacion(models.Model):
    """Organización comunitaria con personalidad jurídica (juntas de vecinos, clubes, agrupaciones...)."""
    nombre = models.CharField(max_length=150, verbose_name="Organización")
    # Vacío mientras no se clasifique: el Excel de origen no trae el tipo
    tipo = models.CharField(max_length=15, choices=tipos_organizacion, blank=True, default="",
                            verbose_name="Tipo de organización")
    domicilio_legal = models.CharField(max_length=200, blank=True, default="", verbose_name="Domicilio legal")
    delegacion = models.ForeignKey('UsuarioApp.Delegacion', on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='organizaciones', verbose_name="Territorio / delegación")
    socios_activos = models.PositiveIntegerField(null=True, blank=True, verbose_name="Socios activos")
    fecha_constitucion = models.DateField(null=True, blank=True, verbose_name="Fecha de constitución")
    numero_registro_pj = models.CharField(max_length=20, verbose_name="N° registro personalidad jurídica")
    fecha_inscripcion = models.DateField(verbose_name="Fecha de inscripción en el registro")
    numero_registro_directorio = models.PositiveIntegerField(null=True, blank=True, verbose_name="N° registro de directorio")
    estado = models.CharField(max_length=10, choices=estados_registro, default='ACTIVO', verbose_name="Estado")

    def __str__(self):
        return self.nombre

    class Meta:
        db_table = "organizacion"
        verbose_name = "Organización"
        verbose_name_plural = "Organizaciones"
        ordering = ["nombre"]


class Solicitante(models.Model):
    """Persona natural atendida. Sus datos se guardan una sola vez (por RUT) y las atenciones sociales y las
    actividades la referencian: al escribir su RUT, el sistema completa nombre y teléfono."""
    rut = models.CharField(max_length=12, unique=True, verbose_name="RUT")
    nombre = models.CharField(max_length=200, verbose_name="Nombre")
    telefono = models.CharField(max_length=20, blank=True, default="", verbose_name="Teléfono")

    def __str__(self):
        return f"{self.nombre} ({self.rut})"

    class Meta:
        db_table = "solicitante"
        verbose_name = "Solicitante"
        verbose_name_plural = "Solicitantes"
        ordering = ["nombre"]
        # Sugerencias al escribir el nombre (búsqueda por inicio) y orden alfabético de las listas
        indexes = [models.Index(fields=["nombre"], name="solicitante_nombre_idx")]


class Representante(models.Model):
    """Cargo de un solicitante en el directorio de una organización: una fila por cargo. Cada organización tiene
    a lo más un presidente, un secretario y un tesorero; una persona puede representar a varias organizaciones."""
    organizacion = models.ForeignKey(Organizacion, on_delete=models.CASCADE, related_name='representantes',
                                     verbose_name="Organización")
    solicitante = models.ForeignKey(Solicitante, on_delete=models.PROTECT, related_name='cargos',
                                    verbose_name="Representante")
    cargo = models.CharField(max_length=10, choices=cargos_representante, verbose_name="Cargo")

    def __str__(self):
        return f"{self.get_cargo_display()} de {self.organizacion}: {self.solicitante}"

    class Meta:
        db_table = "representante"
        verbose_name = "Representante"
        verbose_name_plural = "Representantes"
        constraints = [models.UniqueConstraint(fields=['organizacion', 'cargo'], name='un_cargo_por_organizacion')]


class AtencionSocial(models.Model):
    """Solicitud de una persona natural atendida por el área social. La registra un funcionario y después
    se le vinculan una o varias actividades: esas actividades son las acciones con que se atiende la solicitud."""
    fecha = models.DateTimeField(default=timezone.now, verbose_name="Fecha de ingreso")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True,
                                related_name='atenciones_registradas', verbose_name="Registrada por")
    # Persona que hace la solicitud: sus datos (RUT, nombre y teléfono) están solo en Solicitante
    solicitante = models.ForeignKey(Solicitante, on_delete=models.PROTECT, related_name='atenciones',
                                    verbose_name="Solicitante")
    requiere_visita = models.BooleanField(default=False, verbose_name="¿Requiere visita?")
    tipo_atencion = models.ForeignKey('UsuarioApp.Catalogo', on_delete=models.PROTECT, related_name='atenciones_tipo', limit_choices_to={'tipo': 'TIPO_ATENCION'}, verbose_name="Tipo de atención")
    subtipo_atencion = models.ForeignKey('UsuarioApp.Catalogo', on_delete=models.PROTECT, null=True, blank=True, related_name='atenciones_subtipo', limit_choices_to={'tipo': 'SUBTIPO_ATENCION'}, verbose_name="Subtipo de atención")
    # Lo que la persona solicita (obligatorio) y lo que queda por hacer para atenderla (opcional)
    detalle_solicitud = models.TextField(blank=True, default="", verbose_name="Solicitud")
    accion_pendiente = models.TextField(blank=True, default="", verbose_name="Acción pendiente")

    def __str__(self):
        return f"{self.codigo()} - {self.solicitante.nombre}"

    def codigo(self):
        return f"SOC{self.pk}"

    def estado(self):
        """Pendiente: ninguna actividad vinculada. En proceso: tiene actividades y alguna aún no se valida.
        Atendida: todas sus actividades fueron validadas."""
        actividades = self.actividades.all()
        if not actividades:
            return 'PENDIENTE'
        for actividad in actividades:
            if actividad.estado != 'VALIDADA':
                return 'EN_PROCESO'
        return 'ATENDIDA'

    def get_estado_display(self):
        return {'PENDIENTE': 'Pendiente', 'EN_PROCESO': 'En proceso', 'ATENDIDA': 'Atendida'}[self.estado()]

    def delegacion(self):
        return self.usuario.delegacion if self.usuario else None

    def cantidad_gestiones(self, excluir=None):
        """Actividades vinculadas (gestiones). 'excluir' deja fuera la actividad que se está modificando."""
        actividades = self.actividades.all()
        if excluir is not None and excluir.pk is not None:
            actividades = actividades.exclude(pk=excluir.pk)
        return actividades.count()

    def admite_gestion(self, excluir=None):
        """RF-015 / RN-012: una atención social admite hasta MAX_GESTIONES_ATENCION gestiones (3)."""
        return self.cantidad_gestiones(excluir) < MAX_GESTIONES_ATENCION

    class Meta:
        db_table = "atencion_social"
        ordering = ["-fecha"]
        verbose_name = "Atención social"
        verbose_name_plural = "Atenciones sociales"
