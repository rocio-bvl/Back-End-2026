from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse

from AuditoriaApp.registro import registrar_auditoria
from django.db.models import Q, ProtectedError

from ActividadesApp.models import Territorio
from IndicadoresApp.forms import MetaForm, PonderacionForm, PeriodoForm, funcionarios_con_cargo
from IndicadoresApp.models import MetaDesempeno, Ponderacion, Periodo, periodo_vigente
from UsuarioApp.forms import UsuarioCrearForm, UsuarioEditarForm, PerfilForm, DelegacionForm, TerritorioFormSet
from UsuarioApp.funciones import limpiar_rut, acceso_denegado, opciones_delegacion, permiso_requerido, delegacion_seleccionada
from UsuarioApp.models import Usuario, Rol, UsuarioRol, Cargo, Delegacion, Catalogo
from UsuarioApp import seguridad
from UsuarioApp.seguridad import minutos_bloqueo_restantes, registrar_bloqueo, registrar_fallo, enviar_codigo

from django.contrib.auth.decorators import login_required


def inicio(request):
    if request.user.is_authenticated:
        return redirect('actividades:mi_gestion')
    return redirect('users:login')


def iniciar_sesion(request):
    if request.user.is_authenticated:
        return redirect('actividades:mi_gestion')

    bloqueo = 0
    if request.method == 'POST':
        datos = request.POST.copy()
        datos['username'] = limpiar_rut(datos.get('username', ''))  # acepta 12.345.678-9
        rut = datos['username']
        usuario = Usuario.objects.filter(username=rut).first()
        form = AuthenticationForm(request, data=datos)
        # Límite de intentos (OWASP A07), por IP: con el RUT bloqueado desde esta IP (o la IP bloqueada) ni siquiera
        # se revisa la contraseña. Desde otro equipo, el dueño de la cuenta sigue entrando
        bloqueo = minutos_bloqueo_restantes(request, rut, usuario) if rut else 0
        if bloqueo:
            registrar_bloqueo(request, rut)
        elif form.is_valid():
            usuario = form.get_user()
            if not settings.MFA_ACTIVO:
                login(request, usuario)
                return redirect('actividades:mi_gestion')
            # Segundo factor: la sesión se abre recién cuando el código del correo es correcto
            if enviar_codigo(request, usuario):
                return redirect('users:verificar_codigo')
            messages.error(request, "No se pudo enviar el código de verificación a su correo. "
                                    "Intente de nuevo en unos minutos o avise al Administrador.")
        elif rut:
            registrar_fallo(request, rut, 'Contraseña incorrecta o RUT no registrado')
            bloqueo = minutos_bloqueo_restantes(request, rut, usuario)
    else:
        form = AuthenticationForm(request)

    return render(request, 'users/login.html', {'form': form, 'bloqueo': bloqueo})


def verificar_codigo(request):
    """Segundo paso del login: el código de 6 dígitos enviado al correo."""
    datos = seguridad.pendiente(request)
    if request.user.is_authenticated:
        return redirect('actividades:mi_gestion')
    if not datos:
        return redirect('users:login')
    usuario = get_object_or_404(Usuario, pk=datos['usuario_id'], is_active=True)

    if request.method == 'POST':
        resultado = seguridad.revisar_codigo(request, request.POST.get('codigo', ''))
        if resultado == 'ok':
            seguridad.descartar(request)
            login(request, usuario, backend='django.contrib.auth.backends.ModelBackend')
            return redirect('actividades:mi_gestion')
        registrar_fallo(request, usuario.username, 'Código de verificación incorrecto o vencido')
        if resultado in ['vencido', 'agotado']:
            seguridad.descartar(request)
            messages.error(request, "El código venció o se superaron los intentos. Inicie sesión de nuevo.")
            return redirect('users:login')
        messages.error(request, "Código incorrecto. Revise el correo e intente de nuevo.")

    return render(request, 'users/verificar_codigo.html', {
        'correo': seguridad.correo_oculto(usuario.email),
        'minutos': settings.MFA_MINUTOS_VIGENCIA,
    })


def cerrar_sesion(request):
    # Guarda el primer nombre para despedir en la página intermedia y luego cierra la sesión
    nombre = request.user.first_name if request.user.is_authenticated else ''
    logout(request)
    request.session['nombre_despedida'] = nombre
    return redirect('users:sesion_cerrada')


def sesion_cerrada(request):
    # Página intermedia con el logo animado; pasa sola al inicio (login) a los pocos segundos
    if request.user.is_authenticated:
        return redirect('actividades:mi_gestion')
    nombre = request.session.pop('nombre_despedida', '')
    return render(request, 'users/sesion_cerrada.html', {'nombre': nombre})


def resumen_usuario(usuario):
    return (f"{usuario.username} | {usuario.get_full_name()} | {usuario.email} | rol={usuario.rol()} | "
            f"cargo={usuario.cargo} | delegacion={usuario.delegacion} | activo={usuario.is_active}")


def asignar_rol(usuario, codigo, asignado_por):
    if codigo == usuario.rol():
        return
    rol = Rol.objects.filter(codigo=codigo).first()
    if rol is None:
        return
    UsuarioRol.objects.filter(usuario=usuario).delete()
    UsuarioRol.objects.create(usuario=usuario, rol=rol, asignado_por=asignado_por)
    # Admin = superusuario; los demás roles no entran a Django Admin
    usuario.sincronizar_acceso_admin()
    usuario.sincronizar_grupo()  # grupo de Django del rol (hereda sus permisos)


def metas_agrupadas(periodo, usuario, solo_alcance=False, alcance=None, texto=''):
    """Metas del periodo agrupadas por alcance (General y cada delegación) y, dentro, por cargo.
    El Delegado ve las generales y las de su delegación.
    solo_alcance=True: solo las de un alcance (alcance=None son las generales; si no, las de esa delegación).
    texto: buscador de la pestaña Metas (cargo o ítem de gestión)."""
    grupos = []
    if periodo is None:
        return grupos
    metas = MetaDesempeno.objects.filter(periodo=periodo, usuario__isnull=True).select_related('cargo', 'item', 'delegacion')
    if solo_alcance:
        metas = metas.filter(delegacion=alcance)
    elif usuario.es_delegado():
        metas = metas.filter(Q(delegacion__isnull=True) | Q(delegacion_id=usuario.delegacion_id))
    if texto:
        metas = metas.filter(Q(cargo__nombre__icontains=texto) | Q(item__nombre__icontains=texto))
    alcance_actual = None
    cargo_actual = None
    for meta in metas.order_by('delegacion__nombre_visible', 'cargo__nombre', 'item__id'):
        alcance = str(meta.delegacion) if meta.delegacion else 'General (toda la municipalidad)'
        if alcance_actual is None or alcance_actual['nombre'] != alcance:
            alcance_actual = {'nombre': alcance, 'general': meta.delegacion is None, 'individual': False, 'cargos': []}
            grupos.append(alcance_actual)
            cargo_actual = None
        if cargo_actual is None or cargo_actual['cargo'] != meta.cargo:
            cargo_actual = {'cargo': meta.cargo, 'titulo': meta.cargo.nombre, 'metas': [], 'total': 0}
            alcance_actual['cargos'].append(cargo_actual)
        meta.editable = usuario.puede_editar_meta(meta)
        cargo_actual['metas'].append(meta)
    # Las generales primero
    grupos.sort(key=lambda grupo: not grupo['general'])
    return grupos


def metas_individuales_agrupadas(periodo, usuario, delegacion=None, texto=''):
    """Metas asignadas a un funcionario específico, agrupadas por persona (un solo grupo, "Metas individuales").
    Con una delegación elegida en el selector, solo las de sus funcionarios; el Delegado ve solo las de la suya.
    texto: el mismo buscador de la pestaña Metas (cargo, ítem o nombre del funcionario)."""
    if periodo is None:
        return []
    metas = MetaDesempeno.objects.filter(periodo=periodo, usuario__isnull=False).select_related(
        'cargo', 'item', 'usuario', 'usuario__delegacion')
    if usuario.es_delegado():
        metas = metas.filter(usuario__delegacion_id=usuario.delegacion_id)
    elif delegacion is not None:
        metas = metas.filter(usuario__delegacion=delegacion)
    if texto:
        metas = metas.filter(Q(cargo__nombre__icontains=texto) | Q(item__nombre__icontains=texto)
                             | Q(usuario__first_name__icontains=texto) | Q(usuario__last_name__icontains=texto))
    bloques = []
    actual = None
    for meta in metas.order_by('usuario__first_name', 'usuario__last_name', 'item__id'):
        if actual is None or actual['usuario'] != meta.usuario:
            persona = meta.usuario.get_full_name() or meta.usuario.username
            actual = {'usuario': meta.usuario, 'cargo': meta.cargo, 'metas': [], 'total': 0,
                      'titulo': f"{persona} · {meta.cargo.nombre} · {meta.usuario.delegacion or 'Sin delegación'}"}
            bloques.append(actual)
        meta.editable = usuario.puede_editar_meta(meta)
        actual['metas'].append(meta)
    if not bloques:
        return []
    return [{'nombre': 'Metas individuales (por funcionario)', 'general': False, 'individual': True,
             'cargos': bloques}]


def ponderaciones_por_cargo(periodo, usuario):
    """Ponderación de cada cargo en el periodo (una sola para toda la municipalidad), con su total y lo que falta
    para 100%. Un cargo bajo 100% no se mide (RN-001)."""
    bloques = []
    if periodo is None:
        return bloques
    actual = None
    for ponderacion in Ponderacion.objects.filter(periodo=periodo).select_related('cargo', 'item'):
        if actual is None or actual['cargo'] != ponderacion.cargo:
            actual = {'cargo': ponderacion.cargo, 'filas': [], 'total': 0}
            bloques.append(actual)
        ponderacion.editable = usuario.puede_gestionar_metas()
        actual['filas'].append(ponderacion)
        actual['total'] = actual['total'] + ponderacion.ponderador
    for bloque in bloques:
        bloque['faltan'] = 100 - bloque['total']
    return bloques


def delegaciones_con_equipo(texto=''):
    """Cada delegación con su(s) Delegado(s), sus territorios con los Funcionarios de cada uno, y los
    Funcionarios que todavía no tienen territorio.
    texto: buscador de la pestaña Delegaciones (nombre, ámbito o nombre de uno de sus territorios)."""
    delegaciones = Delegacion.objects.order_by('nombre_visible')
    if texto:
        delegaciones = delegaciones.filter(Q(nombre_visible__icontains=texto) | Q(ambito__icontains=texto)
                                           | Q(territorios__nombre__icontains=texto)).distinct()
    lista = []
    for delegacion in delegaciones:
        funcionarios = list(delegacion.funcionarios().select_related('territorio', 'cargo'))
        territorios = []
        for territorio in Territorio.objects.filter(delegacion=delegacion).order_by('nombre'):
            territorios.append({'territorio': territorio,
                                'funcionarios': [f for f in funcionarios if f.territorio_id == territorio.pk]})
        lista.append({
            'delegacion': delegacion,
            'delegados': list(delegacion.delegados()),
            'territorios': territorios,
            'sin_territorio': [f for f in funcionarios if f.territorio_id is None],
            'total_funcionarios': len(funcionarios),
        })
    return lista

@permiso_requerido('UsuarioApp.view_usuario', 'Administración')
def administracion(request):
    """Admin: Gestión (delegaciones y usuarios, con todos los cambios) y Metas (metas y ponderaciones).
    Coordinador: Gestión según sus permisos y Metas, donde define metas y ponderaciones.
    Delegado: los Funcionarios de su delegación (filtra por territorio) y las metas, solo para consultar."""

    usuario = request.user
    vigente = periodo_vigente()
    # RF-007: las metas y ponderaciones se ven y se definen para el periodo elegido (?periodo=); por defecto, el vigente
    elegido = request.GET.get('periodo', '')
    periodo = (Periodo.objects.filter(pk=elegido).first() if elegido.isdigit() else None) or vigente

    # ----- Usuarios, con filtros -----
    filtros = {
        'cargo': request.GET.get('cargo', ''),
        'delegacion': request.GET.get('f_delegacion', ''),
        'territorio': request.GET.get('territorio', ''),
        'q': request.GET.get('q', '').strip(),
    }
    usuarios = usuario.usuarios_visibles()
    if filtros['territorio'].isdigit():
        usuarios = usuarios.filter(territorio_id=filtros['territorio'])
    if not usuario.es_delegado():
        # El Delegado solo filtra por territorio
        if filtros['cargo'].isdigit():
            usuarios = usuarios.filter(cargo_id=filtros['cargo'])
        if filtros['delegacion']:
            usuarios = usuarios.filter(delegacion__nombre=filtros['delegacion'])
        if filtros['q']:
            usuarios = usuarios.filter(Q(username__icontains=filtros['q']) | Q(first_name__icontains=filtros['q'])
                                    | Q(last_name__icontains=filtros['q']) | Q(email__icontains=filtros['q']))
    usuarios = list(usuarios)
    for usr in usuarios:
        usr.editable = usuario.puede_editar_usuario(usr)
        usr.eliminable = usuario.puede_eliminar_usuario(usr)

    territorios = Territorio.objects.filter(estado='ACTIVO').select_related('delegacion').order_by('delegacion__nombre_visible', 'nombre')
    if usuario.es_delegado():
        territorios = territorios.filter(delegacion_id=usuario.delegacion_id)

    if usuario.es_administrador():
        vista = 'admin'
    elif usuario.es_delegado():
        vista = 'delegado'
    else:
        vista = 'coordinador'

    # Metas: se filtran con el selector de delegación de la barra superior.
    # GENERAL muestra las de toda la municipalidad; una delegación, las suyas. Si no tiene metas propias,
    # se avisa y se muestran las generales, que son las que se le aplican.
    # Admin y Coordinador eligen cualquier delegación; el Delegado, General o la suya (por defecto, la suya).
    if vista == 'delegado':
        if request.GET.get('delegacion') == 'GENERAL' or usuario.delegacion is None:
            delegacion_elegida, nombre_delegacion = None, 'General'
        else:
            delegacion_elegida, nombre_delegacion = usuario.delegacion, str(usuario.delegacion)
    else:
        codigo, delegacion_elegida, nombre_delegacion = delegacion_seleccionada(request)
    aviso_metas = ''
    if delegacion_elegida is not None and not metas_agrupadas(periodo, usuario, solo_alcance=True, alcance=delegacion_elegida):
        aviso_metas = f"{nombre_delegacion} no tiene metas propias: se le aplican las metas generales de la municipalidad."
        delegacion_elegida = None
    # El buscador se aplica después de decidir el alcance: así no confunde "sin resultados" con "sin metas propias"
    buscar_meta = request.GET.get('q_meta', '').strip()
    grupos_metas = metas_agrupadas(periodo, usuario, solo_alcance=True, alcance=delegacion_elegida, texto=buscar_meta)
    # Las metas individuales se listan aparte, con los funcionarios de la delegación elegida (o de todas, en General)
    delegacion_individuales = None if vista == 'delegado' else (delegacion_seleccionada(request)[1])
    grupos_metas += metas_individuales_agrupadas(periodo, usuario, delegacion_individuales, buscar_meta)
    buscar_delegacion = request.GET.get('q_delegacion', '').strip()

    data = {
        'vista': vista,
        'solo_mi_delegacion': usuario.es_delegado(),
        'lista_usuarios': usuarios,
        'filtros': filtros,
        'delegaciones': delegaciones_con_equipo(buscar_delegacion) if vista != 'delegado' else [],
        'buscar_delegacion': buscar_delegacion,
        'buscar_meta': buscar_meta,
        'territorios': territorios,
        'periodo_activo': vigente,
        'periodo_metas': periodo,
        # Se pueden guardar metas y ponderaciones si hay periodo y no está cerrado (RF-038)
        'hay_periodo': periodo is not None and not periodo.periodo_cerrado(),
        'periodos_metas': Periodo.objects.order_by('-fecha_inicio'),
        'cargos': Cargo.objects.filter(estado='ACTIVO'),
        'items_gestion': Catalogo.objects.filter(tipo='ITEM_GESTION', estado='ACTIVO').order_by('id'),
        'funcionarios_meta': funcionarios_con_cargo() if usuario.puede_gestionar_metas() else [],
        'metas_agrupadas': grupos_metas,
        'aviso_metas': aviso_metas,
        'form_meta': MetaForm(usuario=usuario, periodo=periodo) if usuario.puede_gestionar_metas() else None,
        'form_ponderacion': PonderacionForm(periodo=periodo) if usuario.puede_gestionar_metas() else None,
        'form_periodo': PeriodoForm() if usuario.puede_gestionar_metas() else None,
        'periodos': Periodo.objects.order_by('-fecha_inicio') if usuario.puede_gestionar_metas() else [],
        'ponderaciones': ponderaciones_por_cargo(periodo, usuario),
        'roles_asignables': usuario.roles_asignables(),
        'opciones_delegacion': opciones_delegacion(),
        'pestana': request.GET.get('pestana', ''),
        'seccion': seccion_administracion(request.GET.get('pestana', ''), usuario),
        'contrasena_temporal': settings.CONTRASENA_TEMPORAL,
    }
    return render(request, 'users/administracion.html', data)


def seccion_administracion(pestana, usuario):
    """Sección de Administración que se muestra (?pestana=): panel de inicio, delegaciones, usuarios o
    "metas y periodos" (metas, ponderación y periodos juntos). Las demás se envían ocultas en la misma página."""
    if pestana in ('metas', 'periodos'):
        return 'metas'
    if pestana == 'delegaciones' and usuario.es_delegado():
        return 'usuarios'  # el Delegado no administra delegaciones: ve los Funcionarios de la suya
    if pestana in ('delegaciones', 'usuarios'):
        return pestana
    return 'inicio'

@permiso_requerido('UsuarioApp.add_usuario', 'Crear Usuario')
def usuario_crear(request):
    if request.method != 'POST':
        return redirect(reverse('users:administracion') + '?pestana=usuarios')

    form = UsuarioCrearForm(request.POST, roles_permitidos=request.user.roles_asignables())
    if not form.is_valid():
        for campo, errores in form.errors.items():
            for error in errores:
                messages.error(request, f"{form.fields[campo].label if campo in form.fields else 'Error'}: {error}")
        return redirect(reverse('users:administracion') + '?pestana=usuarios')

    datos = form.cleaned_data
    cargo = None
    if datos['cargo']:
        cargo = Cargo.objects.filter(codigo__iexact=datos['cargo']).first()
        if cargo is None:
            cargo = Cargo.objects.filter(nombre__iexact=datos['cargo']).first()
        if cargo is None:
            messages.warning(request, f"No existe el cargo '{datos['cargo']}'. El usuario quedó sin cargo; asígnelo con el botón de edición.")

    usuario = Usuario(
        username=datos['rut'],
        email=datos['email'],
        first_name=datos['first_name'],
        last_name=datos['last_name'],
        cargo=cargo,
        telefono=datos.get('telefono', ''),
        territorio=datos.get('territorio'),
        # 'GENERAL' o vacío no existe como fila: el usuario queda sin delegación (Admin, Coordinador)
        delegacion=Delegacion.objects.filter(nombre=datos.get('delegacion') or '').first(),
    )
    if request.user.es_delegado():
        # El Delegado crea Funcionarios solo para su delegación, elija lo que elija en el formulario
        usuario.delegacion_id = request.user.delegacion_id
        if usuario.territorio is not None and usuario.territorio.delegacion_id != usuario.delegacion_id:
            usuario.territorio = None
    clave_temporal = None
    if settings.CONTRASENA_TEMPORAL:
        # El sistema genera la contraseña y el usuario debe cambiarla en su primer ingreso
        clave_temporal = seguridad.generar_clave_temporal()
        usuario.set_password(clave_temporal)
        usuario.debe_cambiar_clave = True
    else:
        usuario.set_password(datos['password1'])
    usuario.save()
    asignar_rol(usuario, datos['rol'], request.user)

    registrar_auditoria(request.user, 'CREACION', 'Usuario', usuario.pk, '', resumen_usuario(usuario))
    messages.success(request, f"Usuario {usuario.get_full_name()} creado correctamente.")
    if clave_temporal:
        # Se muestra una sola vez: no queda guardada en texto plano en ninguna parte
        messages.info(request, f"Contraseña temporal de {usuario.get_full_name()}: {clave_temporal}. Entréguela "
                               "al usuario: deberá cambiarla en su primer ingreso. No se volverá a mostrar.")
    return redirect(reverse('users:administracion') + '?pestana=usuarios')

@permiso_requerido('UsuarioApp.change_usuario', 'Editar Usuario')
def usuario_editar(request, pk):

    usuario = get_object_or_404(Usuario, pk=pk)
    if not request.user.puede_editar_usuario(usuario):
        messages.error(request, "Un Delegado solo puede modificar a los Funcionarios de su delegación.")
        return redirect(reverse('users:administracion') + '?pestana=usuarios')
    antes = resumen_usuario(usuario)  # se guarda antes de que el formulario modifique el objeto
    rol_actual = usuario.rol()
    if usuario.is_superuser and rol_actual == '':
        rol_actual = 'Admin'

    # Roles del selector. Si el Coordinador se edita a sí mismo, su rol actual se muestra (no lo puede cambiar)
    roles_permitidos = request.user.roles_asignables()
    if rol_actual and rol_actual not in [codigo for codigo, nombre in roles_permitidos]:
        roles_permitidos = roles_permitidos + [(rol_actual, rol_actual)]

    if request.method == 'POST':
        form = UsuarioEditarForm(request.POST, instance=usuario, roles_permitidos=roles_permitidos)
        if form.is_valid():
            es_el_mismo = usuario.pk == request.user.pk
            if es_el_mismo and (not form.cleaned_data['is_active'] or form.cleaned_data['rol'] != rol_actual):
                messages.error(request, "No puede desactivarse ni cambiarse el rol a sí mismo.")
                return redirect('users:usuario_editar', pk=usuario.pk)

            usuario = form.save(commit=False)
            usuario.delegacion = Delegacion.objects.filter(nombre=form.cleaned_data['delegacion']).first()
            if request.user.es_delegado():
                usuario.delegacion_id = request.user.delegacion_id  # no puede sacarlo de su delegación
            if usuario.territorio is not None and usuario.territorio.delegacion_id != usuario.delegacion_id:
                usuario.territorio = None
            usuario.save()
            if form.cleaned_data['rol'] != rol_actual:
                asignar_rol(usuario, form.cleaned_data['rol'], request.user)

            registrar_auditoria(request.user, 'MODIFICACION', 'Usuario', usuario.pk, antes, resumen_usuario(usuario))
            messages.success(request, f"Usuario {usuario.get_full_name()} actualizado.")
            return redirect(reverse('users:administracion') + '?pestana=usuarios')
    else:
        delegacion = 'GENERAL'
        if usuario.delegacion:
            delegacion = usuario.delegacion.nombre
        form = UsuarioEditarForm(instance=usuario, initial={'rol': rol_actual, 'delegacion': delegacion}, roles_permitidos=roles_permitidos)

    data = {
        'form': form,
        'object': usuario,
        'cargos': Cargo.objects.filter(estado='ACTIVO'),
        'roles_permitidos': roles_permitidos,
        'opciones_delegacion': opciones_delegacion(),
        'territorios': territorios_para_formulario(request.user),
        'solo_mi_delegacion': request.user.es_delegado(),
    }
    return render(request, 'users/usuario_form.html', data)


def territorios_para_formulario(usuario):
    territorios = Territorio.objects.filter(estado='ACTIVO').select_related('delegacion').order_by('delegacion__nombre_visible', 'nombre')
    if usuario.es_delegado():
        territorios = territorios.filter(delegacion_id=usuario.delegacion_id)
    return territorios

@permiso_requerido('UsuarioApp.delete_usuario', 'Eliminar Usuario')
def usuario_eliminar(request, pk):
    """Elimina de verdad (solo el Administrador, con confirmación). Si el usuario tiene actividades, validaciones
    u otros registros que dependen de él, la base de datos no deja borrarlo: en ese caso se sugiere desactivarlo."""
    usuario = get_object_or_404(Usuario, pk=pk)
    if not request.user.puede_eliminar_usuario(usuario):
        return acceso_denegado(request, 'Eliminar Usuario')
    if request.method != 'POST':
        return redirect(reverse('users:administracion') + '?pestana=usuarios')
    antes = resumen_usuario(usuario)
    nombre = usuario.get_full_name() or usuario.username
    try:
        usuario.delete()
    except ProtectedError:
        messages.error(request, f"{nombre} tiene actividades u otros registros a su nombre y no se puede eliminar "
                                "sin perder ese historial. Desactívelo en su lugar.")
        return redirect(reverse('users:administracion') + '?pestana=usuarios')
    registrar_auditoria(request.user, 'ELIMINACION', 'Usuario', pk, antes, '')
    messages.success(request, f"Usuario {nombre} eliminado.")
    return redirect(reverse('users:administracion') + '?pestana=usuarios')


# ---------------------------------------------------------------------------
# Delegaciones (solo el Administrador las agrega, modifica y elimina)
# ---------------------------------------------------------------------------
def delegacion_form(request, delegacion=None):
    if request.method == 'POST':
        form = DelegacionForm(request.POST, instance=delegacion)
        formset = TerritorioFormSet(request.POST, instance=delegacion or Delegacion())
        if form.is_valid():
            antes = '' if delegacion is None else f"{delegacion} ({delegacion.ambito}, {delegacion.estado})"
            nueva = form.save(commit=False)
            formset = TerritorioFormSet(request.POST, instance=nueva)
            if formset.is_valid():
                nueva.save()
                formset.save()
                evento = 'CREACION' if delegacion is None else 'MODIFICACION'
                registrar_auditoria(request.user, evento, 'Delegacion', nueva.pk, antes,
                                    f"{nueva} ({nueva.ambito}, {nueva.estado})")
                messages.success(request, f"Delegación {nueva} guardada.")
                return redirect(reverse('users:administracion') + '?pestana=delegaciones')
    else:
        form = DelegacionForm(instance=delegacion)
        formset = TerritorioFormSet(instance=delegacion or Delegacion())
    return render(request, 'users/delegacion_form.html', {'form': form, 'formset': formset, 'object': delegacion})

@permiso_requerido('UsuarioApp.add_delegacion', 'Agregar Delegación')
def delegacion_crear(request):
    return delegacion_form(request)

@permiso_requerido('UsuarioApp.change_delegacion', 'Modificar Delegación')
def delegacion_editar(request, pk):
    return delegacion_form(request, get_object_or_404(Delegacion, pk=pk))

@permiso_requerido('UsuarioApp.delete_delegacion', 'Eliminar Delegación')
def delegacion_eliminar(request, pk):
    delegacion = get_object_or_404(Delegacion, pk=pk)
    if request.method != 'POST':
        return redirect(reverse('users:administracion') + '?pestana=delegaciones')
    nombre = str(delegacion)
    try:
        delegacion.delete()
    except ProtectedError:
        messages.error(request, f"La delegación {nombre} tiene usuarios, territorios o metas. Reasígnelos antes de "
                                "eliminarla, o márquela como Inactiva.")
        return redirect(reverse('users:administracion') + '?pestana=delegaciones')
    registrar_auditoria(request.user, 'ELIMINACION', 'Delegacion', pk, nombre, '')
    messages.success(request, f"Delegación {nombre} eliminada.")
    return redirect(reverse('users:administracion') + '?pestana=delegaciones')

@permiso_requerido('UsuarioApp.change_usuario', 'Desactivar Usuario')
def usuario_desactivar(request, pk):
    """Activa o desactiva un usuario (no se borra: conserva su historial de actividades y auditoría)."""
    usuario = get_object_or_404(Usuario, pk=pk)
    if request.method != 'POST':
        return redirect(reverse('users:administracion') + '?pestana=usuarios')
    if usuario.pk == request.user.pk or not request.user.puede_editar_usuario(usuario):
        messages.error(request, "No puede cambiar el estado de ese usuario.")
        return redirect(reverse('users:administracion') + '?pestana=usuarios')

    antes = resumen_usuario(usuario)
    usuario.is_active = not usuario.is_active
    usuario.save(update_fields=['is_active'])
    registrar_auditoria(request.user, 'MODIFICACION', 'Usuario', usuario.pk, antes, resumen_usuario(usuario))
    estado = "activado" if usuario.is_active else "desactivado"
    messages.success(request, f"Usuario {usuario.get_full_name()} {estado}.")
    return redirect(reverse('users:administracion') + '?pestana=usuarios')

@login_required
def perfil_editar(request):
    """Cada usuario edita su propia foto, teléfono y correo."""
    usuario = request.user
    antes = resumen_usuario(usuario)
    if request.method == 'POST':
        form = PerfilForm(request.POST, request.FILES, instance=usuario)
        if form.is_valid():
            if form.cleaned_data.get('quitar_foto') and not request.FILES.get('foto'):
                usuario.foto = ''
            form.save()
            registrar_auditoria(usuario, 'MODIFICACION', 'Usuario', usuario.pk, antes, resumen_usuario(usuario))
            messages.success(request, "Perfil actualizado.")
            return redirect('actividades:mi_gestion')
    else:
        form = PerfilForm(instance=usuario)
    return render(request, 'users/perfil_form.html', {'form': form})


@login_required
def cambiar_clave(request):
    """Primer ingreso con contraseña temporal (settings.CONTRASENA_TEMPORAL): el usuario elige su contraseña.
    SetPasswordForm aplica los validadores de AUTH_PASSWORD_VALIDATORS; la sesión sigue abierta después del cambio."""
    from django.contrib.auth import update_session_auth_hash
    from django.contrib.auth.forms import SetPasswordForm
    if not request.user.debe_cambiar_clave:
        return redirect('actividades:mi_gestion')
    form = SetPasswordForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        usuario = form.save(commit=False)
        usuario.debe_cambiar_clave = False
        usuario.save()
        update_session_auth_hash(request, usuario)
        registrar_auditoria(usuario, 'MODIFICACION', 'Usuario', usuario.pk, 'Contraseña temporal',
                            'Contraseña cambiada en el primer ingreso')
        messages.success(request, "Contraseña actualizada. Bienvenido al SGR.")
        return redirect('actividades:mi_gestion')
    return render(request, 'users/cambiar_clave.html', {'form': form})
