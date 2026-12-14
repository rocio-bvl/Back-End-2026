from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

from UsuarioApp.choices import (roles, orden_roles, estados_registro, tipos_catalogo,
                                ROLES_ADMINISTRACION, ROLES_VER_USUARIOS, ROLES_GESTION_USUARIOS, ROLES_METAS,
                                ROLES_REGISTRO, ROLES_VERIFICACION, ROLES_ASIGNAN_ENCARGADO, ROLES_RESERVADOS,
                                ROLES_DELEGACIONES, ROLES_AUSENCIAS, ROLES_FELICITACIONES, ROLES_CHATBOT)


class Catalogo(models.Model):
    tipo = models.CharField(max_length=20, choices=tipos_catalogo, verbose_name="Tipo")
    nombre = models.CharField(max_length=150, verbose_name="Nombre")
    valor = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Valor")
    estado = models.CharField(max_length=10, choices=estados_registro, default='ACTIVO', verbose_name="Estado")
    area = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='opciones_del_area', verbose_name="Área (vacío = todas)")
    padre = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='hijos', verbose_name="Catálogo padre")

    def __str__(self):
        return self.nombre

    def activar(self):
        self.estado = 'ACTIVO'
        self.save()

    def desactivar(self):
        self.estado = 'INACTIVO'
        self.save()

    class Meta:
        db_table = "catalogo"
        verbose_name = "Catálogo"
        verbose_name_plural = "Catálogos"
        ordering = ["tipo", "nombre"]


def opciones_catalogo(tipo, area=None):
    opciones = Catalogo.objects.filter(tipo=tipo, estado='ACTIVO')
    if area is not None:
        opciones = opciones.filter(models.Q(area=area) | models.Q(area__isnull=True))
    return opciones


class Rol(models.Model):
    codigo = models.CharField(max_length=20, unique=True, choices=roles, verbose_name="Código")
    nombre = models.CharField(max_length=60, verbose_name="Nombre")
    descripcion = models.CharField(max_length=255, blank=True, default="", verbose_name="Descripción")

    def __str__(self):
        return self.nombre

    class Meta:
        db_table = "rol"
        verbose_name = "Rol"
        verbose_name_plural = "Roles"
        ordering = ["id"]


class Cargo(models.Model):
    codigo = models.CharField(max_length=30, unique=True, verbose_name="Código")
    nombre = models.CharField(max_length=150, verbose_name="Nombre del cargo")
    vigencia_inicio = models.DateField(default=timezone.now, verbose_name="Vigencia desde")
    vigencia_fin = models.DateField(null=True, blank=True, verbose_name="Vigencia hasta")
    estado = models.CharField(max_length=10, choices=estados_registro, default='ACTIVO', verbose_name="Estado")
    area = models.ForeignKey(Catalogo, on_delete=models.PROTECT, null=True, blank=True, limit_choices_to={'tipo': 'AREA'}, related_name='cargos', verbose_name="Área")

    def __str__(self):
        return self.nombre

    def total_ponderadores(self, periodo, excluir_item=None):
        """Suma de los ponderadores del cargo en el periodo (la ponderación es una sola para toda la municipalidad).
        'excluir_item' deja fuera el ítem que se está modificando."""
        from IndicadoresApp.models import total_ponderacion
        return total_ponderacion(self.pk, periodo, excluir_item)

    def validar_ponderadores(self, periodo):
        """True si los ponderadores del cargo en el periodo suman exactamente 100% (RN-001)."""
        return self.total_ponderadores(periodo) == 100

    class Meta:
        db_table = "cargo"
        verbose_name = "Cargo"
        verbose_name_plural = "Cargos"
        ordering = ["nombre"]


class Delegacion(models.Model):
    # nombre: código interno que viaja en las direcciones (?delegacion=LAS_COMPANIAS); nombre_visible: lo que se lee
    nombre = models.CharField(max_length=100, unique=True, verbose_name="Código")
    nombre_visible = models.CharField(max_length=100, default="", verbose_name="Nombre")
    ambito = models.CharField(max_length=100, blank=True, default="", verbose_name="Ámbito")
    estado = models.CharField(max_length=10, choices=estados_registro, default='ACTIVO', verbose_name="Estado")

    def __str__(self):
        return self.nombre_visible or self.nombre

    def delegados(self):
        return self.usuarios.filter(roles_asignados__rol__codigo='Delegado').distinct()

    def funcionarios(self):
        return self.usuarios.filter(roles_asignados__rol__codigo='Funcionario').distinct()

    class Meta:
        db_table = "delegacion"
        verbose_name = "Delegación"
        verbose_name_plural = "Delegaciones"
        ordering = ["nombre"]


class Usuario(AbstractUser):
    username = models.CharField(max_length=12, unique=True, db_column='rut', verbose_name="RUT", error_messages={'unique': "Ya existe un usuario con ese RUT."})
    first_name = models.CharField(max_length=100, blank=True, db_column='nombre', verbose_name="Nombre")
    last_name = models.CharField(max_length=100, blank=True, db_column='apellido', verbose_name="Apellido")
    email = models.EmailField(max_length=254, unique=True, verbose_name="Correo electrónico")
    is_active = models.BooleanField(default=True, db_column='activo', verbose_name="Activo")
    date_joined = models.DateTimeField(default=timezone.now, db_column='creado', verbose_name="Creado")
    cargo = models.ForeignKey(Cargo, on_delete=models.PROTECT, null=True, blank=True, related_name='usuarios', verbose_name="Cargo")
    delegacion = models.ForeignKey(Delegacion, on_delete=models.PROTECT, null=True, blank=True, related_name='usuarios', verbose_name="Delegación")
    # Contraseña temporal (settings.CONTRASENA_TEMPORAL): True hasta que el usuario elige su propia contraseña
    debe_cambiar_clave = models.BooleanField(default=False, verbose_name="Debe cambiar la contraseña")
    telefono = models.CharField(max_length=20, blank=True, default="", verbose_name="Teléfono")
    foto = models.ImageField(upload_to='perfiles/', blank=True, default="", verbose_name="Foto de perfil")
    # Solo los Funcionarios tienen territorio (uno, dentro de su delegación). El Delegado es de toda su delegación.
    territorio = models.ForeignKey('ActividadesApp.Territorio', on_delete=models.SET_NULL, null=True, blank=True, related_name='funcionarios', verbose_name="Territorio")

    def __str__(self):
        nombre = self.get_full_name()
        if nombre:
            return nombre
        return self.username

    def rut(self):
        return self.username

    def codigos_rol(self):
        # Una sola consulta (JOIN con rol). Se guarda en el objeto para no repetirla en la misma petición.
        if not hasattr(self, '_codigos_rol'):
            self._codigos_rol = list(self.roles_asignados.values_list('rol__codigo', flat=True))
        return self._codigos_rol

    def tiene_rol(self, lista_roles):
        if self.is_superuser:
            return True
        for codigo in self.codigos_rol():
            if codigo in lista_roles:
                return True
        return False

    def rol(self):
        codigos = self.codigos_rol()
        for codigo in orden_roles:
            if codigo in codigos:
                return codigo
        return ""

    # ----- permisos por rol (los usan las views y los templates: request.user.puede_administrar) -----
    def es_administrador(self):
        return self.tiene_rol(['Admin'])

    def es_delegado(self):
        """Delegado (y no superusuario): todo lo que hace queda limitado a su delegación."""
        return not self.is_superuser and self.rol() == 'Delegado'

    def puede_administrar(self):
        """Admin y Coordinador: metas, auditoría y vista de todas las delegaciones."""
        return self.tiene_rol(ROLES_ADMINISTRACION)

    def puede_ver_usuarios(self):
        """Admin y Coordinador ven todos los usuarios y delegaciones; el Delegado, los Funcionarios de la suya."""
        if self.es_delegado():
            return self.delegacion_id is not None
        return self.tiene_rol(ROLES_VER_USUARIOS)

    def puede_gestionar_usuarios(self):
        """Crean, editan y desactivan: el Admin (todos), el Coordinador (Delegados y Funcionarios) y el Delegado
        (Funcionarios de su delegación)."""
        if self.es_delegado():
            return self.delegacion_id is not None
        return self.tiene_rol(ROLES_GESTION_USUARIOS)

    def puede_registrar(self):
        """Admin y Funcionario agregan actividades y atenciones sociales. El Coordinador y el Delegado solo las ven."""
        return self.tiene_rol(ROLES_REGISTRO)

    def puede_agregar_actividad(self):
        """Además del Admin y el Funcionario, el Delegado ingresa sus gestiones (no suman puntaje)."""
        return self.puede_registrar() or (self.es_delegado() and self.delegacion_id is not None)

    def es_coordinador(self):
        return not self.is_superuser and self.rol() == 'Coordinador'

    def puede_gestionar_delegaciones(self):
        """Admin y Coordinador agregan, modifican y eliminan delegaciones y sus territorios."""
        return self.tiene_rol(ROLES_DELEGACIONES)

    def puede_registrar_ausencias(self):
        """Admin y Coordinador (cualquier funcionario o delegado) y el Delegado (los Funcionarios de su delegación)."""
        if self.es_delegado():
            return self.delegacion_id is not None
        return self.tiene_rol(ROLES_AUSENCIAS)

    def usuarios_para_ausencias(self):
        """Usuarios a los que puede registrar una ausencia."""
        usuarios = Usuario.objects.filter(is_active=True).select_related('delegacion', 'cargo')
        if self.es_delegado():
            return usuarios.filter(delegacion_id=self.delegacion_id, roles_asignados__rol__codigo='Funcionario').distinct()
        if self.puede_registrar_ausencias():
            return usuarios.filter(roles_asignados__rol__codigo__in=['Delegado', 'Funcionario']).distinct()
        return usuarios.none()

    def puede_gestionar_felicitaciones(self):
        """Felicitaciones y reclamos: el Administrador (todos los funcionarios) y el Delegado (los de su delegación)."""
        if self.es_delegado():
            return self.delegacion_id is not None
        return self.tiene_rol(ROLES_FELICITACIONES)

    def funcionarios_para_felicitaciones(self):
        """Funcionarios a los que puede registrar una felicitación o un reclamo."""
        funcionarios = Usuario.objects.filter(is_active=True, roles_asignados__rol__codigo='Funcionario')
        if self.es_delegado():
            funcionarios = funcionarios.filter(delegacion_id=self.delegacion_id)
        elif not self.puede_gestionar_felicitaciones():
            return Usuario.objects.none()
        return funcionarios.select_related('delegacion', 'cargo').distinct()

    def puede_vincular_atenciones(self):
        """Admin, Coordinador y Delegado vinculan actividades ya registradas a una atención social. Para el
        Coordinador es la única excepción a no modificar actividades: no edita, elimina ni valida."""
        return self.tiene_rol(['Admin', 'Coordinador', 'Delegado'])

    def puede_verificar(self):
        """Admin (todas las delegaciones) y Delegado (solo la suya) validan la evidencia."""
        return self.tiene_rol(ROLES_VERIFICACION)

    def puede_asignar_encargado(self):
        """El Administrador en todas las delegaciones; el Delegado, en la suya. El Coordinador y el Funcionario no."""
        return self.tiene_rol(ROLES_ASIGNAN_ENCARGADO)

    def puede_usar_chatbot(self):
        """Admin, Coordinador y Delegado (y el superusuario) usan el asistente de chat con IA.
        El Funcionario no: la plantilla no muestra el widget y el endpoint responde 403."""
        return self.is_superuser or self.tiene_rol(ROLES_CHATBOT)

    def puede_gestionar_metas(self):
        """Periodos, metas y ponderaciones: los gestionan el Coordinador y el Administrador desde Administración.
        El Delegado y el Funcionario solo los visualizan."""
        return self.tiene_rol(ROLES_METAS)

    def puede_editar_meta(self, meta):
        return self.puede_gestionar_metas()

    def roles_asignables(self):
        """Perfiles que puede asignar. El Delegado, solo Funcionarios. Muestra el grupo que recibe."""
        from UsuarioApp.choices import GRUPO_DE_ROL
        if self.es_administrador():
            permitidos = list(roles)
        elif self.es_coordinador():
            permitidos = [(codigo, nombre) for codigo, nombre in roles if codigo in ['Delegado', 'Funcionario']]
        elif self.es_delegado():
            permitidos = [(codigo, nombre) for codigo, nombre in roles if codigo == 'Funcionario']
        else:
            permitidos = []
        return [(codigo, f"{nombre} (grupo {GRUPO_DE_ROL[codigo]})") for codigo, nombre in permitidos]

    def usuarios_visibles(self):
        """Usuarios que aparecen en la pantalla de Usuarios / Gestión."""
        usuarios = Usuario.objects.select_related('cargo', 'delegacion', 'territorio')
        if self.es_delegado():
            return usuarios.filter(delegacion_id=self.delegacion_id, roles_asignados__rol__codigo='Funcionario').distinct()
        return usuarios.all()

    # Nombre anterior, por compatibilidad
    usuarios_gestionables = usuarios_visibles

    def puede_editar_usuario(self, otro):
        """El Admin edita a todos. El Coordinador, a los Delegados y Funcionarios. El Delegado, solo a los
        Funcionarios de su delegación."""
        if self.es_administrador():
            return True
        if self.es_coordinador():
            return not otro.is_superuser and otro.rol() in ['Delegado', 'Funcionario']
        if self.es_delegado() and self.puede_gestionar_usuarios():
            return (otro.delegacion_id == self.delegacion_id and not otro.is_superuser
                    and otro.rol() == 'Funcionario')
        return False

    def puede_eliminar_usuario(self, otro):
        """Solo el Admin elimina, y nunca a sí mismo."""
        return self.es_administrador() and otro.pk != self.pk

    def sincronizar_acceso_admin(self):
        """Django Admin: solo el Admin entra (es superusuario). El Coordinador solo visualiza desde las
        pantallas propias, así que no es staff. Un superusuario sin roles (createsuperuser) no se toca."""
        if hasattr(self, '_codigos_rol'):
            del self._codigos_rol
        codigos = self.codigos_rol()
        if not codigos:
            return
        self.is_superuser = 'Admin' in codigos
        self.is_staff = self.is_superuser
        self.save(update_fields=['is_superuser', 'is_staff'])

    def sincronizar_grupo(self):
        """Deja al usuario solo en el grupo de Django de su rol, así hereda sus permisos."""
        from django.contrib.auth.models import Group
        from UsuarioApp.choices import GRUPO_DE_ROL
        if hasattr(self, '_codigos_rol'):
            del self._codigos_rol
        nombre = GRUPO_DE_ROL.get(self.rol())
        if nombre is None:
            self.groups.clear()
            return
        grupo, _ = Group.objects.get_or_create(name=nombre)
        self.groups.set([grupo])

    def area(self):
        if self.cargo and self.cargo.area:
            return self.cargo.area.nombre
        return ""

    class Meta:
        db_table = "usuario"
        verbose_name = "Usuario"
        verbose_name_plural = "Usuarios"
        ordering = ["first_name", "last_name"]
        # Las listas de usuarios se ordenan por nombre y apellido; los buscadores filtran por ellos
        indexes = [models.Index(fields=["first_name", "last_name"], name="usuario_nombre_idx")]


class UsuarioRol(models.Model):
    usuario = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name='roles_asignados', verbose_name="Usuario")
    rol = models.ForeignKey(Rol, on_delete=models.PROTECT, related_name='asignaciones', verbose_name="Rol")
    fecha_asignacion = models.DateTimeField(default=timezone.now, verbose_name="Fecha de asignación")
    asignado_por = models.ForeignKey(Usuario, on_delete=models.SET_NULL, null=True, blank=True, related_name='roles_que_asigno', verbose_name="Asignado por")

    def __str__(self):
        return f"{self.usuario} - {self.rol}"

    class Meta:
        db_table = "usuario_rol"
        verbose_name = "Rol de usuario"
        verbose_name_plural = "Roles de usuario"