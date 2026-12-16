from collections import Counter
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, F, Value, Count, ProtectedError
from django.db.models.functions import Replace
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone

from ActividadesApp.choices import ESTADOS_PENDIENTES, MAX_GESTIONES_ATENCION, estados_tubo, ESTADOS_TUBO_ELEGIBLES
# validar_imagen se importa aquí porque las pruebas la usan como ActividadesApp.views.validar_imagen
from ActividadesApp.forms import (ActividadForm, EvidenciaForm, FechaRealizacionForm, ComentarioForm, EncargadoForm,
                                AtencionForm, OrganizacionForm, solicitudes_para, validar_imagen)
from ActividadesApp.models import (Actividad, Evidencia, Validacion, AtencionSocial, ComentarioActividad,
                                Territorio, Solicitante, Organizacion, DIAS_POR_VENCER)
from AuditoriaApp.registro import registrar_auditoria
from IndicadoresApp.calculos import indicadores_usuario, total_ponderado, ranking_cargo
from IndicadoresApp.models import periodo_vigente, estado_medicion
from UsuarioApp.funciones import opciones_delegacion, limpiar_rut
from UsuarioApp.funciones import delegacion_seleccionada, acceso_denegado, permiso_requerido
from UsuarioApp.models import Usuario


# ---------------------------------------------------------------------------
# Concurrencia: dos personas modificando la misma actividad a la vez
# ---------------------------------------------------------------------------
def actividad_para_modificar(request, pk):
    """La actividad que una vista va a modificar. En un POST se lee con SELECT ... FOR UPDATE: la fila queda
    bloqueada hasta que termina la petición (ATOMIC_REQUESTS), así dos cambios simultáneos se hacen uno después del
    otro y el segundo ve lo que guardó el primero. Sin esto, MySQL podía abortar uno con un deadlock (error 500) o
    un cambio podía pisar a otro (por ejemplo, la evidencia borraba el encargado recién asignado)."""
    actividades = Actividad.objects.select_for_update() if request.method == 'POST' else Actividad.objects
    return get_object_or_404(actividades, pk=pk)


# ---------------------------------------------------------------------------
# Reglas de acceso a una actividad (las usan las vistas y las plantillas)
# ---------------------------------------------------------------------------
def misma_delegacion(usuario, actividad):
    return usuario.delegacion_id is not None and usuario.delegacion_id == actividad.delegacion_id


def puede_ver_actividad(usuario, actividad):
    """La ven quien la registró, su encargado, el Admin, el Coordinador y los de su misma delegación."""
    if actividad.es_responsable(usuario) or usuario.tiene_rol(['Admin', 'Coordinador']):
        return True
    return misma_delegacion(usuario, actividad)


def puede_comentar(usuario, actividad):
    """Escriben en la bitácora: quien la registró, su encargado, el Delegado de la delegación y el Admin.
    El Coordinador solo visualiza."""
    if actividad.es_responsable(usuario) or usuario.es_administrador():
        return True
    return usuario.es_delegado() and misma_delegacion(usuario, actividad)


def puede_programar(usuario, actividad):
    """Asignan o cambian la fecha de una actividad pendiente: sus responsables, su Delegado y el Admin."""
    if not actividad.pendiente():
        return False
    return puede_comentar(usuario, actividad)


def puede_asignar_encargado(usuario, actividad):
    """El Administrador y el Delegado (en su delegación) asignan o cambian el encargado de una actividad sin evidencia.
    El Funcionario y el Coordinador no: ROLES_ASIGNAN_ENCARGADO y el permiso asignar_encargado. Las gestiones del
    Delegado no se asignan a otro (son suyas y no suman puntaje)."""
    if actividad.es_gestion:
        return False
    if not usuario.puede_asignar_encargado() or actividad.estado not in ESTADOS_PENDIENTES + ['RECHAZADA']:
        return False
    if usuario.es_delegado():
        return misma_delegacion(usuario, actividad)
    return True


def puede_cambiar_puntaje(usuario, actividad):
    """Cambian si una actividad validada suma puntaje: el Administrador y el Delegado de su delegación, nunca su
    propio responsable. Las gestiones del Delegado no suman nunca."""
    if not actividad.completada() or actividad.es_gestion or actividad.validacion_vigente() is None:
        return False
    if actividad.periodo.periodo_cerrado():
        return False  # RF-038: el resultado de un periodo cerrado no cambia
    if not usuario.puede_verificar() or actividad.es_responsable(usuario):
        return False
    return usuario.es_administrador() or misma_delegacion(usuario, actividad)


def candidatos_encargado(usuario, actividad):
    """Funcionarios activos que se pueden asignar: siempre los de la delegación de la actividad (donde se registró),
    así su avance suma en esa delegación. Vale para el Delegado y el Admin."""
    funcionarios = Usuario.objects.filter(is_active=True, roles_asignados__rol__codigo='Funcionario').select_related('delegacion')
    # El Delegado, además, solo llega aquí con actividades de su delegación (puede_asignar_encargado)
    funcionarios = funcionarios.filter(delegacion_id=actividad.delegacion_id)
    return funcionarios.distinct().order_by('delegacion__nombre', 'first_name', 'last_name')


def fila_actividad(actividad, usuario):
    """Adapta una actividad a los nombres que usan las tablas de las plantillas."""
    evidencia = actividad.evidencia_vigente()
    return {
        'id': actividad.pk,
        'folio': actividad.folio(),
        'fecha': actividad.fecha,
        'fecha_realizacion': actividad.fecha_realizacion,
        'solicitud_problema': actividad.solicitud_problema,
        'accion': actividad.accion,
        'item': actividad.item.nombre,
        'territorio': actividad.territorio or '-',
        'funcionario': actividad.usuario,
        'encargado': actividad.encargado,
        'delegacion': actividad.delegacion or 'General',
        'depende_externos': actividad.depende_externos,
        'seguimiento': actividad.seguimiento_tubo(),
        'seguimiento_texto': actividad.get_seguimiento_tubo_display(),
        'estado_codigo': actividad.estado,
        'estado': actividad.get_estado_display(),
        'vencido': actividad.vencido(),
        'proximo_a_vencer': actividad.proximo_a_vencer(),
        'tiene_foto': bool(evidencia and evidencia.imagen),
        'solicitud': actividad.solicitud,
        'puede_registrar_evidencia': actividad.puede_registrar_evidencia(usuario),
        'es_gestion': actividad.es_gestion,
        # Validada, pero quien validó marcó que no lleva punto (por ejemplo, la coordinación previa a un taller)
        'sin_puntaje': actividad.completada() and not actividad.es_gestion and not actividad.otorga_puntaje(),
    }


# ---------------------------------------------------------------------------
# Mi Gestión: todo lo del usuario conectado en una sola pantalla (avance, actividades, metas y mantenedores)
# ---------------------------------------------------------------------------
@permiso_requerido('ActividadesApp.view_actividad', 'Mi Gestión')
def mi_gestion(request):
    """Una sola vista para los cuatro roles. Lo que cambia entre roles no son plantillas distintas:
    son las consultas (qué actividades se traen) y los {% if %} de la plantilla (qué se muestra)."""
    if not request.user.is_authenticated:
        return redirect('users:login')

    from IndicadoresApp.views import periodo_consultado, periodos_consultables
    usuario = request.user
    hoy = timezone.localdate()
    # RF-008 y RF-028: el tablero muestra el periodo vigente o el anterior que se elija en ?periodo=. Un periodo
    # terminado se mide a su último día (fecha), así se ve su resultado final
    periodo = periodo_consultado(request, hoy)
    fecha = periodo.fecha_de_medicion(hoy) if periodo else hoy
    base = Actividad.objects.select_related('item', 'usuario', 'delegacion', 'encargado', 'territorio', 'solicitud')

    # 1. Mis actividades: las que registré y las que me asignaron como encargado.
    # La tabla se pagina (POR_PAGINA filas): con un año de registros, armar todas las filas en cada carga hacía la
    # página lenta y pesada (prueba de estrés). Los pendientes se consultan aparte, así no dependen de la página.
    mias = base.filter(Q(usuario=usuario) | Q(encargado=usuario))
    pagina_mias = Paginator(mias, POR_PAGINA).get_page(request.GET.get('pag_mias'))
    mis_actividades = [fila_actividad(a, usuario) for a in pagina_mias]
    pendientes = [fila_actividad(a, usuario) for a in mias.filter(estado__in=ESTADOS_PENDIENTES + ['RECHAZADA'])]
    pendientes.sort(key=lambda a: (a['fecha_realizacion'] is None, a['fecha_realizacion'] or hoy))

    # 2. Indicadores del perfil
    indicadores = indicadores_usuario(usuario, periodo, fecha)
    completadas = mias.filter(estado='VALIDADA')
    if periodo is not None:
        completadas = completadas.filter(periodo=periodo)
    cumplimiento = total_ponderado(indicadores)
    resumen = {
        'cumplimiento': cumplimiento,
        'barra': int(min(cumplimiento, 100)),  # ancho de la barra de progreso (máximo 100%)
        'tiene_metas': bool(indicadores), 'aviso_medicion': estado_medicion(usuario.cargo_id, periodo, usuario.delegacion_id, usuario.pk) if periodo and usuario.cargo_id else '',
        'completadas': completadas.count(),
        'pendientes': len(pendientes),
        'en_revision': mias.filter(estado='EVIDENCIA_INGRESADA').count(),
    }
    metas = [{
        'item_nombre': ind.meta.item.nombre,
        'ponderador': ind.meta.ponderador,
        'meta_trimestre': ind.meta.valor_objetivo,
        'meta_individual': bool(ind.meta.usuario_id),  # meta asignada a esta persona (no la de su cargo)
        # Meta ajustada a los días trabajados (vacaciones, días administrativos y licencias la reducen)
        'meta_ajustada': ind.objetivo_ajustado(),
        'avance_actual': ind.avance_actual,
        'porcentaje_cumplimiento': ind.cumplimiento,
        'cumplimiento_ponderado': ind.cumplimiento_ponderado,
        'en_tope': ind.en_tope(),
    } for ind in indicadores]
    dias_ausente = indicadores[0].dias_ausencia() if indicadores else 0

    # 3. Supervisión: Admin y Coordinador ven todas las delegaciones (o la que filtren); el Delegado, solo la suya
    vista_global = usuario.tiene_rol(['Admin', 'Coordinador'])
    ve_delegacion = vista_global or usuario.es_delegado()
    codigo, delegacion, nombre = delegacion_seleccionada(request)
    actividades_delegacion = []
    pagina_delegacion = None
    conteo_delegacion = {}
    funcionarios_delegacion = []
    filtro_funcionario = request.GET.get('funcionario', '')
    if ve_delegacion:
        de_la_delegacion = base
        if delegacion is not None:
            de_la_delegacion = de_la_delegacion.filter(delegacion=delegacion)
        elif usuario.es_delegado():
            de_la_delegacion = de_la_delegacion.none()
        funcionarios_delegacion = Usuario.objects.filter(pk__in=de_la_delegacion.values('usuario')).order_by('first_name')
        if filtro_funcionario.isdigit():
            de_la_delegacion = de_la_delegacion.filter(Q(usuario_id=filtro_funcionario) | Q(encargado_id=filtro_funcionario))
        pagina_delegacion = Paginator(de_la_delegacion, POR_PAGINA).get_page(request.GET.get('pag_delegacion'))
        actividades_delegacion = [fila_actividad(a, usuario) for a in pagina_delegacion]
        conteo_delegacion = conteo_por_estado(de_la_delegacion)

        if vista_global:
            # Admin y Coordinador no tienen actividades propias que medir: las tarjetas resumen lo que muestra la tabla
            completadas = de_la_delegacion.filter(estado='VALIDADA')
            if periodo is not None:
                completadas = completadas.filter(periodo=periodo)
            resumen = {
                'total': de_la_delegacion.count(),
                'completadas': completadas.count(),
                'pendientes': de_la_delegacion.filter(estado__in=ESTADOS_PENDIENTES + ['RECHAZADA']).count(),
                'en_revision': de_la_delegacion.filter(estado='EVIDENCIA_INGRESADA').count(),
            }

    data = {
        'resumen': resumen,
        'periodo': periodo,
        'metas': metas,
        'mis_actividades': mis_actividades,
        'pendientes': pendientes,
        # Admin y Coordinador no tienen pestañas propias: solo ven las actividades de todas las delegaciones
        'vista_global': vista_global,
        'muestra_mis_actividades': not vista_global and (usuario.puede_agregar_actividad() or mias.exists()),
        'pagina_mias': pagina_mias,
        'pagina_delegacion': pagina_delegacion,
        'enlace_mias': enlace_pagina(request, 'pag_mias', 'mias'),
        'enlace_delegacion': enlace_pagina(request, 'pag_delegacion', 'delegacion'),
        # Cantidad por estado de todas las actividades (no solo de la página), para el gráfico de estados
        'conteo_mias': conteo_por_estado(mias),
        'conteo_delegacion': conteo_delegacion,
        'metas_en_tope': [meta['item_nombre'] for meta in metas if meta['en_tope']],
        'dias_ausente': dias_ausente,
        'tope': periodo.tope_cumplimiento if periodo else None,
        've_delegacion': ve_delegacion,
        'actividades_delegacion': actividades_delegacion,
        'funcionarios_delegacion': funcionarios_delegacion,
        'filtro_funcionario': filtro_funcionario,
        'opciones_delegacion': opciones_delegacion(),
        'delegacion_activa': codigo,
        'delegacion_nombre': nombre,
        # Tabla lateral: Avance Actual de quienes tienen el mismo cargo (cualquier perfil con cargo asignado)
        'ranking_cargo': ranking_cargo(usuario, periodo, fecha),
        'periodos': periodos_consultables(hoy),
        'periodo_anterior': periodo is not None and periodo.fecha_termino < hoy,
    }
    # Tablero del perfil (lo que antes era Indicadores): tarjetas de avance y pestaña Resumen
    from IndicadoresApp.views import datos_tablero, comparacion_delegaciones
    data.update(datos_tablero(request))
    # Pestaña abierta (?pestana=): solo una de las que tiene el perfil; si no, la primera. El Resumen va arriba,
    # fuera de las pestañas: si quedara como opción, el Delegado abriría la página sin ninguna pestaña activa
    disponibles = []
    if data['muestra_mis_actividades']:
        disponibles += ['mias', 'pendientes']
    if not vista_global:
        disponibles.append('metas')
    if ve_delegacion:
        disponibles.append('delegacion')
    pedida = request.GET.get('pestana', '')
    data['pestana'] = pedida if pedida in disponibles else (disponibles[0] if disponibles else '')
    if data['tipo_tablero'] == 'admin':
        data['delegaciones'] = comparacion_delegaciones(periodo, fecha)  # para el gráfico por delegación
    data['graficos'] = datos_graficos(data)
    data.update(datos_tendencia(request, usuario, periodo, fecha, data['tipo_tablero'], delegacion, data['delegacion_actual']))
    data['graficos']['tendencia'] = data['tendencia']
    return render(request, 'actividades/mi_gestion.html', data)


# Filas por página en las tablas de actividades de Mi Gestión
POR_PAGINA = 25


def conteo_por_estado(consulta):
    """Cuántas actividades hay en cada estado, contadas en la base de datos (no fila por fila)."""
    return dict(consulta.order_by().values_list('estado').annotate(total=Count('id')))


def enlace_pagina(request, parametro, pestana):
    """Inicio del enlace a otra página de una tabla: conserva los filtros elegidos y abre la misma pestaña."""
    parametros = request.GET.copy()
    parametros.pop(parametro, None)
    parametros['pestana'] = pestana
    return '?' + parametros.urlencode() + '&' + parametro + '='


# Estados de las actividades en el gráfico de Mi Gestión: código, nombre y color
ESTADOS_GRAFICO = [
    ('PROGRAMADA', 'Programadas', '#3B7DDD'),
    ('EN_TUBO', 'En el Tubo', '#8B1D19'),
    ('EVIDENCIA_INGRESADA', 'Por validar', '#F2A900'),
    ('RECHAZADA', 'Rechazadas', '#DB3334'),
    ('VALIDADA', 'Completadas', '#2E9E5B'),
]


def datos_tendencia(request, usuario, periodo, hoy, tipo, delegacion, delegacion_actual):
    """Tendencia semanal de Mi Gestión (avance contra lo esperado al cierre de cada semana).
    - Funcionario: la suya.
    - Delegado, Coordinador y Admin: el puntaje colectivo de la delegación elegida (toda la municipalidad en GENERAL)
      o, si eligen a alguien en ?tendencia=, la de ese funcionario."""
    from IndicadoresApp.calculos import tendencia_semanal
    from IndicadoresApp.views import usuarios_evaluados
    if tipo == 'administrativo':
        return {'tendencia': {'titulo': 'Mi avance semana a semana', 'puntos': tendencia_semanal(periodo, hoy, [usuario])},
                'opciones_tendencia': [], 'tendencia_de': ''}
    equipo = usuarios_evaluados(delegacion).order_by('first_name', 'last_name')
    elegido = request.GET.get('tendencia', '')
    persona = equipo.filter(pk=elegido).first() if elegido.isdigit() else None
    if persona is not None:
        titulo = f"Avance de {persona.get_full_name() or persona.username} semana a semana"
        puntos = tendencia_semanal(periodo, hoy, [persona])
    else:
        lugar = 'toda la municipalidad' if delegacion is None else delegacion_actual
        titulo = f"Puntaje colectivo de {lugar} semana a semana"
        puntos = tendencia_semanal(periodo, hoy, equipo)
    return {'tendencia': {'titulo': titulo, 'puntos': puntos}, 'opciones_tendencia': list(equipo),
            'tendencia_de': str(persona.pk) if persona else ''}


def datos_graficos(data):
    """Datos de los gráficos de Mi Gestión. Se envían con json_script y static/js/graficos.js los dibuja con
    Chart.js. Solo números ya calculados por la vista: los gráficos no hacen consultas propias.
    - avance: medidor del avance (del funcionario, o de la delegación elegida) contra lo esperado a hoy;
    - estados: cuántas actividades hay en cada estado;
    - barras: cumplimiento por ítem (funcionario), puntaje por delegación (Admin y Coordinador) o los
      responsables con menor avance (Delegado), con una línea de referencia."""
    propias = data['tipo_tablero'] == 'administrativo'
    conteo = data['conteo_mias'] if propias else data['conteo_delegacion']
    estados = [{'etiqueta': nombre, 'valor': conteo.get(codigo, 0), 'color': color}
               for codigo, nombre, color in ESTADOS_GRAFICO]
    avance, barras = None, None
    if propias:
        mio = data.get('mi_avance')
        if mio:
            avance = {'valor': float(mio['avance_logrado']), 'objetivo': float(mio['objetivo_hoy']), 'color': mio['color']}
        if data['metas']:
            barras = {'titulo': 'Cumplimiento por ítem', 'referencia': 100, 'texto_referencia': 'Meta',
                      'filas': [{'etiqueta': meta['item_nombre'], 'valor': float(meta['porcentaje_cumplimiento'])}
                                for meta in data['metas']]}
    else:
        if data.get('periodo'):
            avance = {'valor': float(data.get('avance') or 0), 'objetivo': float(data.get('avance_esperado') or 0),
                      'color': data.get('semaforo_color', '')}
        if data.get('delegaciones'):
            barras = {'titulo': 'Puntaje colectivo por delegación', 'referencia': float(data.get('meta_colectiva') or 0),
                      'texto_referencia': 'Meta colectiva hoy',
                      'filas': [{'etiqueta': str(fila['delegacion']), 'valor': float(fila['puntaje_colectivo'])}
                                for fila in data['delegaciones']]}
        elif data.get('atrasados'):
            barras = {'titulo': 'Responsables con menor avance', 'referencia': float(data.get('avance_esperado') or 0),
                      'texto_referencia': 'Esperado hoy',
                      'filas': [{'etiqueta': fila['responsable'], 'valor': float(fila['avance_logrado'])}
                                for fila in data['atrasados']]}
    return {'avance': avance, 'estados': estados, 'total_estados': sum(conteo.values()), 'barras': barras}


# ---------------------------------------------------------------------------
# Registrar actividad
# ---------------------------------------------------------------------------
def fecha_de_texto(texto):
    """Convierte 'AAAA-MM-DD' en fecha. Devuelve None si viene vacío o mal escrito."""
    try:
        return date.fromisoformat(texto)
    except (TypeError, ValueError):
        return None


def guardar_evidencia(actividad, usuario, comentario, imagen, documento=None, es_avance=False):
    """Crea la evidencia (nueva versión si ya había uno) y deja la actividad en revisión. documento: PDF opcional
    que acompaña a la fotografía (RF-012). es_avance: avance de una actividad del Tubo, que no la saca del Tubo."""
    from django.db.models import Max
    anterior = None if es_avance else actividad.evidencia_vigente()
    version = (actividad.evidencias.aggregate(mayor=Max('version'))['mayor'] or 0) + 1
    evidencia = Evidencia.objects.create(
        actividad=actividad, comentario=comentario, imagen=imagen or '', documento=documento or '',
        version=version, reemplaza_a=anterior, es_avance=es_avance)
    registrar_auditoria(usuario, 'CREACION', 'Evidencia', evidencia.pk, '', evidencia)
    return evidencia


@permiso_requerido('ActividadesApp.add_actividad', 'Registrar Actividad')
def actividad_crear(request):
    return registrar_actividad(request, tubo=False)


@permiso_requerido('ActividadesApp.add_actividad', 'Agregar al Tubo de Trabajo')
def actividad_crear_tubo(request):
    """Formulario propio del Tubo de Trabajo: la actividad depende de factores externos (sin evidencia)."""
    return registrar_actividad(request, tubo=True)


def registrar_actividad(request, tubo):
    if not request.user.is_authenticated:
        return redirect('users:login')
    # Registran actividades el Funcionario y el Admin; el Delegado ingresa sus gestiones (sin puntaje).
    # El Coordinador solo supervisa.
    if not request.user.puede_agregar_actividad():
        return acceso_denegado(request, 'Registrar Actividad')

    periodo = periodo_vigente()
    if request.method == 'POST':
        form = ActividadForm(request.POST, request.FILES, usuario=request.user, tubo=tubo)
        if form.is_valid():
            datos = form.cleaned_data
            if periodo is None or periodo.periodo_cerrado():
                form.add_error(None, "No hay un periodo vigente abierto: no se pueden registrar actividades.")
            elif datos['fecha_realizacion'] is not None and datos['fecha_realizacion'] < periodo.fecha_inicio:
                form.add_error('fecha_realizacion', "La fecha es anterior al periodo vigente.")
        # add_error() deja el formulario inválido: el segundo is_valid() ya considera estas dos reglas
        if form.is_valid():
            datos = form.cleaned_data
            estado = form.estado_inicial()
            # El Admin la ingresa para un Funcionario: queda a nombre de él (su delegación, su avance y su Delegado
            # la valida). Que la ingresó el Admin queda en la auditoría
            titular, encargado = request.user, datos['encargado']
            if form.registra_para_funcionario():
                titular, encargado = datos['encargado'], None
            actividad = Actividad.objects.create(
                solicitud_problema=datos['solicitud_problema'].strip(),
                accion=datos['accion'].strip(),
                territorio=datos['territorio'],
                depende_externos=tubo,
                fecha_realizacion=datos['fecha_realizacion'],
                estado=estado,
                item=datos['item'],
                periodo=periodo,
                usuario=titular,
                encargado=encargado,
                solicitud=datos['solicitud'],
                solicitante=registrar_solicitante(form, request),
                es_gestion=form.es_gestion(),
            )
            registrar_auditoria(request.user, 'CREACION', 'Actividad', actividad.pk, '',
                                f"{actividad} [{actividad.estado}]" + (f" para {titular}" if titular != request.user else ''))
            if form.solicitud_encontrada is not None:
                messages.info(request, f"La persona atendida ya estaba en el Registro de Atenciones: la actividad quedó "
                                       f"vinculada a la solicitud {form.solicitud_encontrada.codigo()}.")
            avisar_tope(request, actividad)

            if estado == 'EVIDENCIA_INGRESADA':
                # Realizada: pasa a validación con la foto o sin ella
                guardar_evidencia(actividad, request.user, datos['comentario'].strip(), datos['imagen'],
                                  datos.get('documento'))
                actividad.sincronizar_estado()
                if actividad.es_gestion:
                    messages.success(request, f"Gestión {actividad.folio()} registrada. Las gestiones del Delegado no "
                                              "suman puntaje.")
                else:
                    messages.success(request, f"Actividad {actividad.folio()} registrada. Queda a la espera de "
                                              "su validación.")
                return redirect('actividades:mi_gestion')
            if tubo:
                messages.success(request, f"Actividad {actividad.folio()} agregada al Tubo de Trabajo.")
                return redirect('actividades:tubo_trabajo')
            messages.success(request, f"Actividad {actividad.folio()} programada para el "
                                    f"{actividad.fecha_realizacion:%d/%m/%Y}. Queda pendiente hasta que se realice.")
            return redirect('actividades:mi_gestion')
    else:
        inicial = {}
        if request.GET.get('solicitud', '').isdigit():
            inicial['solicitud'] = request.GET['solicitud']  # "Crear actividad" desde el Registro de Atenciones
        form = ActividadForm(usuario=request.user, initial=inicial, tubo=tubo)

    return render(request, 'actividades/actividad_form.html', {
        'form': form, 'hoy': timezone.localdate(), 'es_delegado': request.user.es_delegado(), 'tubo': tubo,
        'para_funcionario': form.registra_para_funcionario()})


def avisar_tope(request, actividad):
    """Si el ítem de la actividad ya llegó al tope (120%) para su responsable, se avisa: más actividades de ese
    ítem ya no suben el puntaje."""
    if actividad.es_gestion or actividad.periodo is None:
        return
    responsable = actividad.responsable()
    for indicador in indicadores_usuario(responsable, actividad.periodo, timezone.localdate()):
        if indicador.meta.item_id == actividad.item_id and indicador.en_tope():
            messages.warning(request, f"El ítem '{actividad.item.nombre}' ya llegó al tope de "
                                      f"{actividad.periodo.tope_cumplimiento:.0f}% para {responsable}: nuevas "
                                      "actividades de este ítem no suben el puntaje. Conviene enfocarse en los ítems "
                                      "con menor avance.")


# ---------------------------------------------------------------------------
# Editar actividad
# ---------------------------------------------------------------------------
@permiso_requerido('ActividadesApp.change_actividad', 'Editar Actividad')
def actividad_editar(request, pk):
    if not request.user.is_authenticated:
        return redirect('users:login')

    if not request.user.tiene_rol(['Admin']):
        return acceso_denegado(
            request, 'Editar Actividad'
        )
    actividad = actividad_para_modificar(request, pk)

    if actividad.completada():
        messages.error(
            request, 'Las actividades validadas no pueden modificarse.'
        )
        return redirect('actividades:mi_gestion')

    if request.method == 'POST':
        form = ActividadForm(
            request.POST,
            request.FILES,
            usuario=request.user,
            actividad=actividad,
            tubo=actividad.depende_externos
        )

        if form.is_valid():
            datos = form.cleaned_data
            antes = str(actividad)

            actividad.solicitud_problema = datos['solicitud_problema'].strip()
            actividad.accion = datos['accion'].strip()
            actividad.item = datos['item']
            actividad.territorio = datos['territorio']
            actividad.fecha_realizacion = datos['fecha_realizacion']
            actividad.encargado = datos['encargado']
            actividad.solicitud = datos['solicitud']
            actividad.solicitante = registrar_solicitante(form, request)
            actividad.save()
            # Fuera del Tubo, si queda con fecha de hoy o anterior y aún no se informaba realizada, pasa a validación
            if (not actividad.depende_externos and actividad.evidencia_vigente() is None
                    and actividad.fecha_realizacion <= timezone.localdate()):
                guardar_evidencia(actividad, request.user, datos['comentario'].strip(), datos['imagen'],
                                  datos.get('documento'))
            # El estado se recalcula según el Tubo, la fecha y la evidencia (EN_TUBO, PROGRAMADA, EVIDENCIA_INGRESADA...)
            actividad.sincronizar_estado()

            registrar_auditoria(
                request.user,
                'MODIFICACION',
                'Actividad',
                actividad.pk,
                antes,
                str(actividad)
            )
            messages.success(
                request, 'Actividad actualizada correctamente.'
            )
            return redirect('actividades:mi_gestion')
    else:
        form = ActividadForm(
            usuario=request.user,
            actividad=actividad,  # con ella se ofrecen los encargados de su delegación y se carga el solicitante
            tubo=actividad.depende_externos,
            initial={
                'solicitud_problema': actividad.solicitud_problema,
                'accion': actividad.accion,
                'item': actividad.item,
                'territorio': actividad.territorio,
                'fecha_realizacion': actividad.fecha_realizacion,
                'encargado': actividad.encargado,
                'solicitud': actividad.solicitud,
                'comentario': actividad.evidencia_vigente().comentario if actividad.evidencia_vigente() else '',
            })

    return render(request,
        'actividades/actividad_form.html',
        {
            'form': form,
            'actividad': actividad,
            'modo_edicion': True,
            'hoy': timezone.localdate(),
        }
    )


# ---------------------------------------------------------------------------
# Eliminar actividad
# ---------------------------------------------------------------------------
@permiso_requerido('ActividadesApp.delete_actividad', 'Eliminar Actividad')
def actividad_eliminar(request, pk):
    if not request.user.tiene_rol(["Admin"]):
        return acceso_denegado(
            request, "No tiene permisos para eliminar actividades."
        )

    actividad = actividad_para_modificar(request, pk)

    if actividad.completada():
        messages.error(
            request, "Una actividad validada no puede eliminarse."
        )
        return redirect(
            "actividades:mi_gestion"
        )
    # Solo se elimina con POST (formulario con confirmación); un link o una recarga no borran nada    
    if request.method != 'POST':        
        return redirect('actividades:actividad_detalle', pk=actividad.pk)    
    
    descripcion = str(actividad)    
    actividad.delete()    
    registrar_auditoria(request.user, 'ELIMINACION', 'Actividad', pk, descripcion, '')

    messages.success(
        request, "Actividad eliminada correctamente."
    )

    return redirect(
        "actividades:mi_gestion"
    )


# ---------------------------------------------------------------------------
# Detalle de la actividad: evidencias, fecha, encargado y bitácora
# ---------------------------------------------------------------------------
@permiso_requerido('ActividadesApp.view_actividad', 'Detalle Actividad')
def actividad_detalle(request, pk):
    if not request.user.is_authenticated:
        return redirect('users:login')
    actividad = get_object_or_404(Actividad.objects.select_related('usuario', 'item', 'periodo', 'encargado', 'territorio'), pk=pk)
    if not puede_ver_actividad(request.user, actividad):
        return acceso_denegado(request, f"la actividad {actividad.folio()}")

    evidencias = []
    for evidencia in actividad.evidencias.order_by('-version'):
        validacion = getattr(evidencia, 'validacion', None)
        evidencias.append({
            'codigo': evidencia.codigo(),
            'version': evidencia.version,
            'fecha': evidencia.fecha,
            'comentario': evidencia.comentario,
            'imagen': evidencia.imagen,
            'documento': evidencia.documento,
            'es_avance': evidencia.es_avance,
            'estado': evidencia.get_estado_revision_display(),
            'estado_codigo': evidencia.estado_revision,
            'observacion': validacion.observacion if validacion else '',
            'verificador': validacion.verificador if validacion else None,
        })

    usuario = request.user
    data = {
        'actividad': actividad,
        'evidencias': evidencias,
        'comentarios': actividad.comentarios.select_related('usuario'),
        'puede_registrar_evidencia': actividad.puede_registrar_evidencia(usuario),
        'puede_cerrar_tubo': puede_cerrar_tubo(usuario, actividad),
        'avances_pendientes': actividad.avances().filter(estado_revision='PENDIENTE').count(),
        'avances_total': actividad.avances().count(),
        'puede_comentar': puede_comentar(usuario, actividad),
        'puede_programar': puede_programar(usuario, actividad),
        'estados_tubo_elegibles': [(c, t) for c, t in estados_tubo if c in ESTADOS_TUBO_ELEGIBLES],
        'puede_asignar': puede_asignar_encargado(usuario, actividad),
        'puede_cambiar_puntaje': puede_cambiar_puntaje(usuario, actividad),
        'otorga_puntaje': actividad.otorga_puntaje(),
        'form_evidencia': EvidenciaForm(),
        'form_fecha': FechaRealizacionForm(initial={'fecha_realizacion': actividad.fecha_realizacion}),
        'form_comentario': ComentarioForm(),
        'form_encargado': EncargadoForm(candidatos=candidatos_encargado(usuario, actividad),
                                        initial={'encargado': actividad.encargado_id}),
        'hoy': timezone.localdate(),
    }
    return render(request, 'actividades/actividad_detalle.html', data)


def mostrar_errores(request, form):
    for errores in form.errors.values():
        for error in errores:
            messages.error(request, error)


@permiso_requerido('ActividadesApp.add_actividad', 'Agregar Evidencia')
def registrar_evidencia(request, pk):
    """Quien registró la actividad o su encargado informa que se realizó (foto opcional, con su descripción).
    Sirve para un compromiso, una actividad del Tubo o una evidencia rechazada."""
    if not request.user.is_authenticated:
        return redirect('users:login')
    actividad = actividad_para_modificar(request, pk)
    if request.method != 'POST':
        return redirect('actividades:actividad_detalle', pk=actividad.pk)
    if not actividad.puede_registrar_evidencia(request.user):
        messages.error(request, "Solo quien registró la actividad o su encargado agregan la evidencia, "
                                "y solo si está pendiente o fue rechazada.")
        return redirect('actividades:actividad_detalle', pk=actividad.pk)

    form = EvidenciaForm(request.POST, request.FILES)
    if not form.is_valid():
        mostrar_errores(request, form)
        return redirect('actividades:actividad_detalle', pk=actividad.pk)

    if actividad.estado == 'EN_TUBO':
        return registrar_avance(request, actividad, form.cleaned_data)

    estado_anterior = actividad.estado
    guardar_evidencia(actividad, request.user, form.cleaned_data['comentario'], form.cleaned_data['imagen'],
                      form.cleaned_data['documento'])
    if estado_anterior in ESTADOS_PENDIENTES:
        # Un compromiso cuenta en el periodo en que se realiza, y su fecha de realización es hoy
        periodo = periodo_vigente()
        if periodo is not None and not periodo.periodo_cerrado():
            actividad.periodo = periodo
        actividad.fecha_realizacion = timezone.localdate()
    actividad.sincronizar_estado()
    registrar_auditoria(request.user, 'MODIFICACION', 'Actividad', actividad.pk, estado_anterior, actividad.estado)

    if estado_anterior == 'RECHAZADA':
        messages.success(request, f"Nueva evidencia de {actividad.folio()} enviada a validación.")
    else:
        messages.success(request, f"Evidencia de {actividad.folio()} agregada: espera la validación del Delegado.")
    return redirect('actividades:actividad_detalle', pk=actividad.pk)


def registrar_avance(request, actividad, datos):
    """Tubo de Trabajo: cada evidencia es un avance. El Delegado lo revisa, pero la actividad sigue en el Tubo hasta
    que él decida cerrarla como realizada (cerrar_tubo). Así se pueden subir varias evidencias hasta su cumplimiento."""
    if not datos['imagen'] and not datos['documento']:
        messages.error(request, "Para agregar un avance, adjunte una fotografía o un documento.")
        return redirect('actividades:actividad_detalle', pk=actividad.pk)
    evidencia = guardar_evidencia(actividad, request.user, datos['comentario'], datos['imagen'], datos['documento'],
                                  es_avance=True)
    if actividad.estado_tubo in ('INGRESADO', 'PENDIENTE'):
        anterior = actividad.estado_tubo
        actividad.estado_tubo = 'EN_PROCESO'
        actividad.save(update_fields=['estado_tubo'])
        registrar_auditoria(request.user, 'MODIFICACION', 'Actividad', actividad.pk, f"Tubo: {anterior}", "Tubo: EN_PROCESO")
    messages.success(request, f"Avance {evidencia.codigo()} agregado a {actividad.folio()}: el Delegado lo revisará. "
                              "La actividad sigue en el Tubo hasta que el Delegado la cierre como realizada.")
    return redirect('actividades:actividad_detalle', pk=actividad.pk)


def puede_cerrar_tubo(usuario, actividad):
    """Cierra una actividad del Tubo como realizada quien valida (Delegado de su delegación o Administrador), nunca
    su propio responsable, y solo si el periodo vigente está abierto."""
    if actividad.estado != 'EN_TUBO' or actividad.es_gestion:
        return False
    if not usuario.puede_verificar() or actividad.es_responsable(usuario):
        return False
    return usuario.es_administrador() or misma_delegacion(usuario, actividad)


@permiso_requerido('ActividadesApp.validar_evidencia', 'Cerrar actividad del Tubo')
def cerrar_tubo(request, pk):
    """El Delegado decide, según los avances, las actualizaciones y los comentarios, que la actividad del Tubo se
    realizó. Queda validada y, si él lo indica, suma puntaje una sola vez (RF-020)."""
    actividad = actividad_para_modificar(request, pk)
    destino = redirect('actividades:actividad_detalle', pk=actividad.pk)
    if request.method != 'POST':
        return destino
    if not puede_cerrar_tubo(request.user, actividad):
        messages.error(request, "No puede cerrar esta actividad del Tubo de Trabajo.")
        return destino
    pendientes = actividad.avances().filter(estado_revision='PENDIENTE').count()
    if pendientes:
        messages.error(request, f"Hay {pendientes} avance{'s' if pendientes > 1 else ''} sin revisar: revíselos en "
                                "Verificación antes de cerrar la actividad.")
        return destino
    puntaje = request.POST.get('otorga_puntaje', '')
    if puntaje not in ['SI', 'NO']:
        messages.error(request, "Indique si la actividad suma puntaje (Sí o No).")
        return destino
    periodo = periodo_vigente()
    if periodo is None or periodo.periodo_cerrado():
        messages.error(request, "No hay un periodo vigente abierto: no se puede cerrar la actividad.")
        return destino
    observacion = (request.POST.get('observacion') or '').strip()[:1000]
    otorga = puntaje == 'SI'
    cierre = guardar_evidencia(actividad, request.user, f"Cierre del Tubo de Trabajo{': ' + observacion if observacion else ''}",
                               None)
    cierre.estado_revision = 'APROBADA'
    cierre.save(update_fields=['estado_revision'])
    Validacion.objects.create(evidencia=cierre, decision='APROBAR', observacion=observacion, verificador=request.user,
                              otorga_puntaje=otorga)
    anterior = f"{actividad.estado} / Tubo: {actividad.estado_tubo}"
    actividad.estado_tubo = 'REALIZADO'
    actividad.periodo = periodo  # cuenta en el periodo en que se cumple
    actividad.fecha_realizacion = timezone.localdate()
    actividad.save(update_fields=['estado_tubo', 'periodo', 'fecha_realizacion'])
    actividad.sincronizar_estado()
    registrar_auditoria(request.user, 'MODIFICACION', 'Actividad', actividad.pk, anterior,
                        f"{actividad.estado} / Tubo: REALIZADO (suma puntaje: {'Sí' if otorga else 'No'})")
    messages.success(request, f"{actividad.folio()} cerrada como realizada: queda completada y "
                              f"{'suma' if otorga else 'no suma'} puntaje.")
    return destino


@permiso_requerido('ActividadesApp.view_actividad', 'Asignar Fecha')
def asignar_fecha(request, pk):
    """Asigna la fecha a una actividad del Tubo (sigue en el Tubo) o cambia la de un compromiso."""
    if not request.user.is_authenticated:
        return redirect('users:login')
    actividad = actividad_para_modificar(request, pk)
    if request.method != 'POST':
        return redirect('actividades:actividad_detalle', pk=actividad.pk)
    if not puede_programar(request.user, actividad):
        messages.error(request, "No puede asignar la fecha de esta actividad.")
        return redirect('actividades:actividad_detalle', pk=actividad.pk)

    form = FechaRealizacionForm(request.POST)
    if not form.is_valid():
        mostrar_errores(request, form)
        return redirect('actividades:actividad_detalle', pk=actividad.pk)

    antes = f"{actividad.estado} {actividad.fecha_realizacion or 'sin fecha'}"
    actividad.fecha_realizacion = form.cleaned_data['fecha_realizacion']
    actividad.estado = 'EN_TUBO' if actividad.depende_externos else 'PROGRAMADA'
    actividad.save()
    registrar_auditoria(request.user, 'MODIFICACION', 'Actividad', actividad.pk, antes,
                        f"{actividad.estado} {actividad.fecha_realizacion}")
    messages.success(request, f"Fecha de realización de {actividad.folio()}: {actividad.fecha_realizacion:%d/%m/%Y}.")
    return redirect('actividades:actividad_detalle', pk=actividad.pk)


@permiso_requerido('ActividadesApp.view_actividad', 'Seguimiento del Tubo')
def cambiar_estado_tubo(request, pk):
    """Etapa de una actividad del Tubo (Ingresado, Pendiente, En proceso). Lo cambian quienes pueden programarla
    (sus responsables, su Delegado y el Admin) mientras esté pendiente. Realizado no se elige: llega al registrar la
    ejecución. La observación opcional queda en la bitácora (guía 4.2: observaciones de avance)."""
    actividad = actividad_para_modificar(request, pk)
    volver = request.POST.get('volver') or ''
    destino = volver if volver.startswith('/actividades/') else reverse('actividades:actividad_detalle', args=[actividad.pk])
    if request.method != 'POST':
        return redirect(destino)
    nuevo = request.POST.get('estado_tubo', '')
    if not actividad.depende_externos or not puede_programar(request.user, actividad):
        messages.error(request, "No puede cambiar el seguimiento de esta actividad.")
        return redirect(destino)
    if nuevo not in ESTADOS_TUBO_ELEGIBLES:
        messages.error(request, "Elija Ingresado, Pendiente o En proceso. Realizado se marca al registrar la ejecución.")
        return redirect(destino)
    anterior = actividad.estado_tubo
    if nuevo != anterior:
        actividad.estado_tubo = nuevo
        actividad.save(update_fields=['estado_tubo'])
        registrar_auditoria(request.user, 'MODIFICACION', 'Actividad', actividad.pk, f"Tubo: {anterior}", f"Tubo: {nuevo}")
    observacion = (request.POST.get('observacion') or '').strip()
    if observacion:
        ComentarioActividad.objects.create(actividad=actividad, usuario=request.user,
                                           texto=f"[{dict(estados_tubo)[nuevo]}] {observacion}"[:2000])
    messages.success(request, f"{actividad.folio()}: seguimiento {dict(estados_tubo)[nuevo]}.")
    return redirect(destino)


@permiso_requerido('ActividadesApp.asignar_encargado', 'Asignar Encargado')
def asignar_encargado(request, pk):
    if not request.user.is_authenticated:
        return redirect('users:login')
    actividad = actividad_para_modificar(request, pk)
    if request.method != 'POST':
        return redirect('actividades:actividad_detalle', pk=actividad.pk)
    if not puede_asignar_encargado(request.user, actividad):
        messages.error(request, "No puede asignar encargado a esta actividad.")
        return redirect('actividades:actividad_detalle', pk=actividad.pk)

    form = EncargadoForm(request.POST, candidatos=candidatos_encargado(request.user, actividad))
    if not form.is_valid():
        messages.error(request, "Elija un Funcionario de la lista.")
        return redirect('actividades:actividad_detalle', pk=actividad.pk)

    antes = str(actividad.encargado or 'sin encargado')
    actividad.encargado = form.cleaned_data['encargado']
    actividad.save(update_fields=['encargado'])
    registrar_auditoria(request.user, 'MODIFICACION', 'Actividad', actividad.pk, f"encargado={antes}",
                        f"encargado={actividad.encargado}")
    messages.success(request, f"{actividad.encargado} queda a cargo de {actividad.folio()}.")
    return redirect('actividades:actividad_detalle', pk=actividad.pk)


@permiso_requerido('ActividadesApp.add_comentarioactividad', 'Comentar Actividad')
def comentar_actividad(request, pk):
    if not request.user.is_authenticated:
        return redirect('users:login')
    actividad = get_object_or_404(Actividad.objects.select_related('usuario'), pk=pk)
    if request.method != 'POST':
        return redirect('actividades:actividad_detalle', pk=actividad.pk)
    if not puede_comentar(request.user, actividad):
        messages.error(request, "No puede agregar actualizaciones a esta actividad.")
        return redirect('actividades:actividad_detalle', pk=actividad.pk)

    form = ComentarioForm(request.POST)
    if not form.is_valid():
        mostrar_errores(request, form)
        return redirect('actividades:actividad_detalle', pk=actividad.pk)

    comentario = ComentarioActividad.objects.create(actividad=actividad, usuario=request.user,
                                                    texto=form.cleaned_data['texto'])
    registrar_auditoria(request.user, 'CREACION', 'ComentarioActividad', comentario.pk, '', comentario.texto[:200])
    messages.success(request, "Actualización agregada a la bitácora.")
    return redirect(reverse('actividades:actividad_detalle', args=[actividad.pk]) + '#bitacora')


# ---------------------------------------------------------------------------
# Tubo de Trabajo: actividades que dependen de factores externos
# ---------------------------------------------------------------------------
ESTADOS_FILTRO_TUBO = [
    ('', 'Pendientes (con y sin fecha)'),
    ('SIN_FECHA', 'Sin fecha de realización'),
    ('CON_FECHA', 'Con fecha de realización'),
    ('VENCIDOS', 'Con fecha vencida'),
    ('CON_EVIDENCIA', 'Por validar'),
    ('COMPLETADAS', 'Completadas (validadas)'),
    ('TODOS', 'Todas'),
]


# Estados en que la actividad del Tubo ya está realizada (ejecución registrada)
REALIZADAS_TUBO = ['EVIDENCIA_INGRESADA', 'VALIDADA']


def resumen_tubo(actividades, periodo, por_funcionario=True):
    """Consolidado del Tubo (guía 4.2, punto 5): cuántas actividades del Tubo hay en cada etapa y qué porcentaje
    está realizado, en la delegación y por funcionario (responsable = encargado o quien la registró). Se cuentan los
    actividades del Tubo del periodo vigente; sin periodo, todas."""
    if periodo is not None:
        actividades = actividades.filter(periodo=periodo)
    conteo = Counter()
    personas = {}
    for actividad in actividades.select_related('usuario', 'encargado'):
        estado = actividad.seguimiento_tubo()
        conteo[estado] += 1
        if por_funcionario:
            persona = actividad.responsable()
            fila = personas.setdefault(persona.pk, {'nombre': persona.get_full_name() or persona.username, 'total': 0, 'realizados': 0})
            fila['total'] += 1
            fila['realizados'] += estado == 'REALIZADO'
    total = sum(conteo.values())
    filas = sorted(personas.values(), key=lambda f: (f['realizados'] / f['total'], f['nombre']))
    for fila in filas:
        fila['porcentaje'] = round(100 * fila['realizados'] / fila['total'], 1)
    return {
        'total': total,
        'estados': [{'codigo': c, 'texto': t, 'cantidad': conteo.get(c, 0)} for c, t in estados_tubo],
        'porcentaje': round(100 * conteo.get('REALIZADO', 0) / total, 1) if total else None,
        'por_funcionario': filas,
        'periodo': periodo,
    }


@permiso_requerido('ActividadesApp.view_actividad', 'Tubo de Trabajo')
def tubo_trabajo(request):
    if not request.user.is_authenticated:
        return redirect('users:login')
    if not request.user.tiene_rol(['Admin', 'Coordinador', 'Delegado', 'Funcionario']):
        return acceso_denegado(request, 'Tubo de Trabajo')

    codigo, delegacion, nombre = delegacion_seleccionada(request)
    usuario = request.user
    # Agenda colectiva: todos los funcionarios de la delegación consultan su Tubo (si uno falta, otro ve en qué
    # está), pero cada uno modifica solo lo suyo (puede_programar y puede_registrar_evidencia lo controlan).
    # Admin y Coordinador ven todo o la delegación elegida arriba; Delegado y Funcionario, la de ellos.
    actividades = Actividad.objects.filter(depende_externos=True).select_related('usuario', 'encargado', 'territorio', 'item')
    solo_lo_suyo = False
    if usuario.tiene_rol(['Admin', 'Coordinador']):
        if delegacion is not None:
            actividades = actividades.filter(delegacion=delegacion)
    elif usuario.delegacion_id is not None:
        actividades = actividades.filter(delegacion_id=usuario.delegacion_id)
    else:
        # Sin delegación asignada: solo lo propio
        solo_lo_suyo = True
        actividades = actividades.filter(Q(usuario=usuario) | Q(encargado=usuario))

    alcance = actividades  # lo que este usuario ve del Tubo, antes de los filtros (para el resumen)
    filtros = {
        'responsable': request.GET.get('responsable', '').strip(),
        'estado': request.GET.get('estado', ''),
        'seguimiento': request.GET.get('seguimiento', ''),
        'territorio': request.GET.get('territorio', ''),
        'mios': request.GET.get('mios', '')
    }
    if solo_lo_suyo:
        filtros.update({'responsable': '', 'territorio': '', 'mios': ''})

    # Territorios del filtro: los de la delegación elegida, o los de todas si está en GENERAL
    territorios = Territorio.objects.filter(estado='ACTIVO').select_related('delegacion')
    if delegacion is not None:
        territorios = territorios.filter(delegacion=delegacion)
    elif not usuario.tiene_rol(['Admin', 'Coordinador']) and usuario.delegacion_id is not None:
        territorios = territorios.filter(delegacion_id=usuario.delegacion_id)
    territorios = territorios.order_by('delegacion__nombre_visible', 'nombre')

    hoy = timezone.localdate()
    if filtros['responsable']:
        # Buscador: nombre, apellido o RUT de quien la registró o de su encargado
        texto = filtros['responsable']
        actividades = actividades.filter(
            Q(usuario__first_name__icontains=texto) | Q(usuario__last_name__icontains=texto) |
            Q(usuario__username__icontains=texto) | Q(encargado__first_name__icontains=texto) |
            Q(encargado__last_name__icontains=texto) | Q(encargado__username__icontains=texto)).distinct()
    if filtros['estado'] == 'SIN_FECHA':
        actividades = actividades.filter(estado='EN_TUBO', fecha_realizacion__isnull=True)
    elif filtros['estado'] == 'CON_FECHA':
        actividades = actividades.filter(estado='EN_TUBO', fecha_realizacion__isnull=False)
    elif filtros['estado'] == 'VENCIDOS':
        actividades = actividades.filter(estado='EN_TUBO', fecha_realizacion__lt=hoy)
    elif filtros['estado'] == 'CON_EVIDENCIA':
        actividades = actividades.filter(estado__in=['EVIDENCIA_INGRESADA', 'RECHAZADA'])
    elif filtros['estado'] == 'COMPLETADAS':
        actividades = actividades.filter(estado='VALIDADA')
    elif filtros['estado'] != 'TODOS' and filtros['seguimiento'] != 'REALIZADO':
        actividades = actividades.filter(estado__in=ESTADOS_PENDIENTES)
    # Etapa de la actividad del Tubo (Ingresado, Pendiente, En proceso, Realizado): ver Actividad.seguimiento_tubo()
    if filtros['seguimiento'] == 'REALIZADO':
        actividades = actividades.filter(estado__in=REALIZADAS_TUBO)
    elif filtros['seguimiento'] in ESTADOS_TUBO_ELEGIBLES:
        actividades = actividades.exclude(estado__in=REALIZADAS_TUBO).filter(estado_tubo=filtros['seguimiento'])
    if filtros['territorio'].isdigit():
        actividades = actividades.filter(territorio_id=filtros['territorio'])
    if filtros['mios'] == '1':
        actividades = actividades.filter(Q(usuario=request.user) | Q(encargado=request.user))

    # Primero las que tienen fecha (la más próxima arriba); al final, las que aún no tienen fecha de realización
    actividades = actividades.select_related('solicitud').order_by(F('fecha_realizacion').asc(nulls_last=True), 'fecha')
    lista = []
    for a in actividades:
        fila = fila_actividad(a, request.user)
        fila['puede_seguimiento'] = puede_programar(request.user, a)
        lista.append(fila)
    data = {
        'actividades': lista,
        'delegacion_actual': f"Delegación {nombre}",
        'codigo_delegacion': codigo,
        'filtros': filtros,
        'territorios': territorios,
        'estados_filtro': ESTADOS_FILTRO_TUBO,
        'estados_tubo': estados_tubo,
        'estados_tubo_elegibles': [(c, t) for c, t in estados_tubo if c in ESTADOS_TUBO_ELEGIBLES],
        'resumen_tubo': resumen_tubo(alcance, periodo_vigente(hoy), por_funcionario=not solo_lo_suyo),
        'solo_lo_suyo': solo_lo_suyo,
        'por_delegacion': delegacion is None,  # en GENERAL los territorios se agrupan por delegación
    }
    return render(request, 'actividades/tubo_trabajo.html', data)


# ---------------------------------------------------------------------------
# Hitos: los compromisos (actividades PROGRAMADA) ordenados por fecha límite, con su responsable
# ---------------------------------------------------------------------------
DIAS_HITOS_PROXIMOS = 7  # "Esta semana": compromisos que vencen dentro de este número de días


@permiso_requerido('ActividadesApp.view_actividad', 'Hitos')
def hitos(request):
    """Fechas importantes de la delegación: cada compromiso con su fecha límite y su responsable, agrupados en
    vencidos, esta semana y más adelante. Admin y Coordinador ven todo o la delegación elegida arriba; el Delegado
    y el Funcionario, los de su delegación (los mismos que pueden abrir: puede_ver_actividad)."""
    usuario = request.user
    codigo, delegacion, nombre = delegacion_seleccionada(request)
    compromisos = Actividad.objects.filter(estado='PROGRAMADA', fecha_realizacion__isnull=False).select_related(
        'usuario', 'delegacion', 'encargado', 'territorio', 'item')
    if usuario.tiene_rol(['Admin', 'Coordinador']):
        if delegacion is not None:
            compromisos = compromisos.filter(delegacion=delegacion)
    elif usuario.delegacion_id is not None:
        compromisos = compromisos.filter(delegacion_id=usuario.delegacion_id)
    else:
        compromisos = compromisos.filter(Q(usuario=usuario) | Q(encargado=usuario))
    solo_mios = request.GET.get('mios') == '1'
    if solo_mios:
        compromisos = compromisos.filter(Q(usuario=usuario) | Q(encargado=usuario))

    hoy = timezone.localdate()
    grupos = {'vencidos': [], 'semana': [], 'despues': []}
    for actividad in compromisos.order_by('fecha_realizacion', 'fecha'):
        dias = (actividad.fecha_realizacion - hoy).days
        responsable = actividad.responsable()
        hito = {
            'actividad': actividad,
            'responsable': responsable,
            'es_encargado': actividad.encargado_id is not None,
            'iniciales': f"{responsable.first_name[:1]}{responsable.last_name[:1]}".upper() or responsable.username[:2],
            'dias': dias,
            'dias_abs': abs(dias),
            'es_mio': actividad.es_responsable(usuario),
        }
        grupos['vencidos' if dias < 0 else 'semana' if dias <= DIAS_HITOS_PROXIMOS else 'despues'].append(hito)
    data = {
        'grupos': [
            {'clave': 'vencidos', 'titulo': 'Vencidos', 'icono': 'bi-exclamation-octagon', 'hitos': grupos['vencidos']},
            {'clave': 'semana', 'titulo': f'Próximos {DIAS_HITOS_PROXIMOS} días', 'icono': 'bi-hourglass-split', 'hitos': grupos['semana']},
            {'clave': 'despues', 'titulo': 'Más adelante', 'icono': 'bi-calendar-event', 'hitos': grupos['despues']},
        ],
        'total': sum(len(g) for g in grupos.values()),
        'delegacion_actual': f"Delegación {nombre}",
        'codigo_delegacion': codigo,
        'solo_mios': solo_mios,
    }
    return render(request, 'actividades/hitos.html', data)


# ---------------------------------------------------------------------------
# Registro de Atenciones (Gestión Social)
# ---------------------------------------------------------------------------
def atenciones_visibles(usuario, delegacion):
    """Admin y Coordinador: todas (o la delegación elegida arriba). Delegado y Funcionario: las de su delegación."""
    atenciones = AtencionSocial.objects.select_related('usuario', 'usuario__delegacion', 'tipo_atencion', 'subtipo_atencion',
                                                       'solicitante')
    if usuario.tiene_rol(['Admin', 'Coordinador']):
        if delegacion is not None:
            atenciones = atenciones.filter(usuario__delegacion=delegacion)
    else:
        atenciones = atenciones.filter(usuario__delegacion_id=usuario.delegacion_id)
    return atenciones


def puede_ver_atencion(usuario, atencion):
    """Ver el detalle: Admin y Coordinador, todas; Delegado, las de su delegación; Funcionario, las que registró."""
    if usuario.tiene_rol(['Admin', 'Coordinador']):
        return True
    if usuario.es_delegado():
        return atencion.usuario is not None and atencion.usuario.delegacion_id == usuario.delegacion_id
    return atencion.usuario_id == usuario.pk


def puede_editar_atencion(usuario, atencion):
    """La modifica quien la registró o el Administrador."""
    return usuario.es_administrador() or (usuario.puede_registrar() and atencion.usuario_id == usuario.pk)


@permiso_requerido('ActividadesApp.view_atencionsocial', 'Gestión Social')
def gestion_social(request):
    if not request.user.is_authenticated:
        return redirect('users:login')
    if not request.user.tiene_rol(['Admin', 'Coordinador', 'Delegado', 'Funcionario']):
        return acceso_denegado(request, 'Registro de Atenciones')

    codigo, delegacion, nombre = delegacion_seleccionada(request)
    atenciones = atenciones_visibles(request.user, delegacion).prefetch_related('actividades')
    # "Ver solicitud" desde una actividad: muestra solo esa
    solicitud_id = request.GET.get('solicitud', '')
    if solicitud_id.isdigit():
        atenciones = atenciones.filter(pk=solicitud_id)
    texto = request.GET.get('q', '').strip()
    if texto:
        atenciones = atenciones.filter(Q(solicitante__nombre__icontains=texto) | Q(solicitante__rut__icontains=texto))

    lista = []
    for atencion in atenciones:
        fila = {
            'id': atencion.pk,
            'fecha_atencion': atencion.fecha,
            'registrada_por': atencion.usuario,
            'tipo_atencion': atencion.tipo_atencion.nombre,
            'sub_atencion': atencion.subtipo_atencion or '-',
            'nombre_usuario': atencion.solicitante.nombre,
            'rut_usuario': atencion.solicitante.rut,
            'fono': atencion.solicitante.telefono,
            'requiere_visita': atencion.requiere_visita,
            'codigo': atencion.codigo(),
            'estado': atencion.estado(),
            'estado_texto': atencion.get_estado_display(),
            'actividades': list(atencion.actividades.all()),
            'editable': puede_editar_atencion(request.user, atencion),
            'visible': puede_ver_atencion(request.user, atencion),
            'eliminable': request.user.es_administrador(),
        }
        lista.append(fila)

    data = {
        'atenciones': lista,
        'filtro_solicitud': solicitud_id if solicitud_id.isdigit() else '',
        'q': texto,
        'delegacion_actual': nombre,
    }
    return render(request, 'actividades/gestion_social.html', data)


def puede_gestionar_organizacion(usuario, organizacion):
    """Admin y Coordinador gestionan todas; el Delegado, solo las de su propia delegación."""
    if usuario.tiene_rol(['Admin', 'Coordinador']):
        return True
    return (usuario.es_delegado() and usuario.delegacion_id is not None
            and organizacion.delegacion_id == usuario.delegacion_id)


def resumen_organizacion(organizacion):
    """Texto breve para la auditoría: qué organización, delegación y estado se modificó."""
    return (f"{organizacion.nombre} | {organizacion.delegacion or 'Sin delegación'} | "
            f"{organizacion.get_estado_display()} | PJ {organizacion.numero_registro_pj}")


@login_required
def organizaciones(request):
    """Listado y gestión de organizaciones comunitarias (juntas de vecinos, clubes y agrupaciones).
    Admin y Coordinador ven todas o la delegación que elijan; el Delegado, exclusivamente la suya.
    El Funcionario no tiene acceso a esta sección."""
    if not request.user.tiene_rol(['Admin', 'Coordinador', 'Delegado']):
        return acceso_denegado(request, 'Organizaciones')

    es_administracion = request.user.tiene_rol(['Admin', 'Coordinador'])
    consulta = Organizacion.objects.select_related('delegacion').order_by('nombre')
    if es_administracion:
        codigo, delegacion, nombre = delegacion_seleccionada(request)
    elif request.user.delegacion_id:
        delegacion = request.user.delegacion
        codigo, nombre = delegacion.nombre, str(delegacion)
    else:
        delegacion = None
        codigo, nombre = 'GENERAL', 'General'

    if delegacion is not None:
        consulta = consulta.filter(delegacion=delegacion)
    elif not es_administracion:
        # Un Delegado sin delegación asignada no debe ver organizaciones de toda la municipalidad.
        consulta = consulta.none()

    estado_filtro = request.GET.get('estado', 'ACTIVO').upper()
    if estado_filtro not in ('ACTIVO', 'INACTIVO', 'TODOS'):
        estado_filtro = 'ACTIVO'
    if estado_filtro != 'TODOS':
        consulta = consulta.filter(estado=estado_filtro)

    texto = request.GET.get('q', '').strip()
    if texto:
        consulta = consulta.filter(Q(nombre__icontains=texto) | Q(domicilio_legal__icontains=texto)
                                   | Q(numero_registro_pj__icontains=texto))

    paginador = Paginator(consulta, 50)
    pagina = paginador.get_page(request.GET.get('page'))
    for organizacion in pagina:
        organizacion.puede_editar = puede_gestionar_organizacion(request.user, organizacion)
        organizacion.puede_desactivar = organizacion.puede_editar and organizacion.estado == 'ACTIVO'
        # Activar queda reservado a Admin y Coordinador; el Delegado solo desactiva.
        organizacion.puede_activar = es_administracion and organizacion.estado == 'INACTIVO'
        organizacion.puede_eliminar = es_administracion

    data = {
        'page_obj': pagina,
        'q': texto,
        'delegacion_actual': nombre,
        'codigo_delegacion': codigo,
        'estado_filtro': estado_filtro,
        'total': paginador.count,
    }
    return render(request, 'actividades/organizaciones.html', data)


@login_required
def organizacion_editar(request, pk):
    """Edita una organización. Admin y Coordinador editan cualquiera; el Delegado, solo las de su delegación
    y sin poder moverla a otra."""
    organizacion = get_object_or_404(Organizacion, pk=pk)
    if not puede_gestionar_organizacion(request.user, organizacion):
        return acceso_denegado(request, 'Editar Organización')

    es_administracion = request.user.tiene_rol(['Admin', 'Coordinador'])
    antes = resumen_organizacion(organizacion)
    if request.method == 'POST':
        form = OrganizacionForm(request.POST, instance=organizacion,
                                puede_cambiar_delegacion=es_administracion)
        if form.is_valid():
            organizacion = form.save(commit=False)
            if not es_administracion:
                # El Delegado no puede trasladar la organización fuera de su delegación.
                organizacion.delegacion = request.user.delegacion
            organizacion.save()
            registrar_auditoria(request.user, 'MODIFICACION', 'Organizacion', organizacion.pk,
                                antes, resumen_organizacion(organizacion))
            messages.success(request, f"Organización {organizacion.nombre} actualizada.")
            return redirect('actividades:organizaciones')
    else:
        form = OrganizacionForm(instance=organizacion, puede_cambiar_delegacion=es_administracion)

    return render(request, 'actividades/organizacion_form.html', {
        'form': form,
        'object': organizacion,
        'puede_cambiar_delegacion': es_administracion,
    })


@login_required
def organizacion_estado(request, pk):
    """Activa o desactiva una organización. El Delegado solo puede desactivar las de su delegación; para
    volver a activarlas se requiere Admin o Coordinador."""
    organizacion = get_object_or_404(Organizacion, pk=pk)
    if not puede_gestionar_organizacion(request.user, organizacion):
        return acceso_denegado(request, 'Cambiar Estado de Organización')
    if request.method != 'POST':
        return redirect('actividades:organizaciones')

    es_administracion = request.user.tiene_rol(['Admin', 'Coordinador'])
    if organizacion.estado == 'INACTIVO' and not es_administracion:
        messages.error(request, "Solo el Administrador o el Coordinador pueden activar una organización.")
        return redirect('actividades:organizaciones')

    antes = resumen_organizacion(organizacion)
    organizacion.estado = 'INACTIVO' if organizacion.estado == 'ACTIVO' else 'ACTIVO'
    organizacion.save(update_fields=['estado'])
    registrar_auditoria(request.user, 'MODIFICACION', 'Organizacion', organizacion.pk,
                        antes, resumen_organizacion(organizacion))
    accion = "desactivada" if organizacion.estado == 'INACTIVO' else "activada"
    messages.success(request, f"Organización {organizacion.nombre} {accion}.")
    return redirect('actividades:organizaciones')


@login_required
def organizacion_eliminar(request, pk):
    """Elimina una organización. Solo Admin y Coordinador; el Delegado nunca puede borrar."""
    organizacion = get_object_or_404(Organizacion, pk=pk)
    if not request.user.tiene_rol(['Admin', 'Coordinador']):
        return acceso_denegado(request, 'Eliminar Organización')
    if request.method != 'POST':
        return redirect('actividades:organizaciones')

    antes = resumen_organizacion(organizacion)
    nombre = organizacion.nombre
    try:
        organizacion.delete()
    except ProtectedError:
        messages.error(request, f"La organización {nombre} tiene registros asociados y no se puede eliminar. "
                                "Desactívela en su lugar.")
        return redirect('actividades:organizaciones')

    registrar_auditoria(request.user, 'ELIMINACION', 'Organizacion', pk, antes, '')
    messages.success(request, f"Organización {nombre} eliminada.")
    return redirect('actividades:organizaciones')


def actividades_vinculables(usuario, atencion):
    """Actividades que se pueden vincular a la atención: sin solicitud todavía y de la misma delegación que la
    atención (el Delegado, además, solo las de su delegación)."""
    actividades = Actividad.objects.filter(solicitud__isnull=True).select_related('usuario', 'item')
    delegacion = atencion.delegacion()
    if usuario.es_delegado():
        actividades = actividades.filter(delegacion_id=usuario.delegacion_id)
    if delegacion is not None:
        actividades = actividades.filter(delegacion=delegacion)
    return actividades


def buscar_para_vincular(usuario, atencion, q):
    """Buscador del detalle de la atención: folio (ACT12 o 12), acción, problema o nombre/RUT de quien la registró."""
    filtro = (Q(accion__icontains=q) | Q(solicitud_problema__icontains=q) | Q(usuario__first_name__icontains=q)
              | Q(usuario__last_name__icontains=q) | Q(usuario__username__icontains=q))
    digitos = ''.join(c for c in q if c.isdigit())
    if q.upper() == 'ACT':  # solo el prefijo del folio: todas las que se pueden vincular
        filtro = Q()
    elif q.upper().startswith('ACT') and digitos:
        filtro = Q(pk=int(digitos))
    elif digitos and digitos == q:
        filtro = filtro | Q(pk=int(digitos))
    return actividades_vinculables(usuario, atencion).filter(filtro).order_by('-fecha')[:20]


@permiso_requerido('ActividadesApp.view_atencionsocial', 'Vincular Actividad')
def atencion_vincular(request, pk):
    """Vincula una actividad ya registrada a la atención (Admin, Coordinador y Delegado). En el POST la atención se
    bloquea (FOR UPDATE): dos vínculos simultáneos no pueden pasar juntos el máximo de gestiones."""
    atencion = get_object_or_404(AtencionSocial.objects.select_for_update() if request.method == 'POST'
                                 else AtencionSocial.objects, pk=pk)
    detalle = reverse('actividades:atencion_detalle', args=[atencion.pk])
    if request.method != 'POST':
        return redirect(detalle)
    if not request.user.puede_vincular_atenciones() or not puede_ver_atencion(request.user, atencion):
        return acceso_denegado(request, 'Vincular Actividad')
    if not atencion.admite_gestion():
        # RF-015: hasta 3 gestiones por atención social
        messages.error(request, f"La atención {atencion.codigo()} ya tiene {MAX_GESTIONES_ATENCION} gestiones, el máximo permitido.")
        return redirect(detalle)
    actividad = actividades_vinculables(request.user, atencion).filter(pk=request.POST.get('actividad', '0') or 0).first()
    if actividad is None:
        messages.error(request, "Esa actividad no se puede vincular: ya tiene una solicitud o es de otra delegación.")
        return redirect(detalle)
    actividad.solicitud = atencion
    actividad.save(update_fields=['solicitud'])
    registrar_auditoria(request.user, 'MODIFICACION', 'Actividad', actividad.pk, 'Sin solicitud social',
                        f"Vinculada a {atencion.codigo()}")
    messages.success(request, f"Actividad {actividad.folio()} vinculada a la atención {atencion.codigo()}.")
    return redirect(detalle)


@permiso_requerido('ActividadesApp.view_atencionsocial', 'Detalle de Atención Social')
def atencion_detalle(request, pk):
    """Ficha de una solicitud social: datos de la persona, quién la registró, su estado y las actividades con que
    se atiende."""
    atencion = get_object_or_404(AtencionSocial.objects.select_related(
        'usuario', 'usuario__delegacion', 'tipo_atencion', 'subtipo_atencion'), pk=pk)
    if not puede_ver_atencion(request.user, atencion):
        return acceso_denegado(request, f"la atención {atencion.codigo()}")
    actividades = atencion.actividades.select_related('usuario', 'encargado', 'item', 'territorio').order_by('fecha')
    # RF-015: con 3 gestiones la atención ya no admite otra (no se ofrece vincular ni crear una nueva)
    admite_gestion = atencion.admite_gestion()
    puede_vincular = request.user.puede_vincular_atenciones() and admite_gestion
    q = request.GET.get('q', '').strip()
    data = {
        'atencion': atencion,
        'actividades': actividades,
        'admite_gestion': admite_gestion,
        'max_gestiones': MAX_GESTIONES_ATENCION,
        'puede_vincular': puede_vincular,
        'q': q,
        'candidatas': buscar_para_vincular(request.user, atencion, q) if puede_vincular and q else None,
        'editable': puede_editar_atencion(request.user, atencion),
        'eliminable': request.user.es_administrador(),
    }
    return render(request, 'actividades/atencion_detalle.html', data)


def registrar_solicitante(form, request):
    """Guarda el solicitante del formulario (nuevo o con datos corregidos) y lo deja en la auditoría."""
    solicitante = form.guardar_solicitante()
    if form.cambio_solicitante is not None:
        evento, antes, despues = form.cambio_solicitante
        registrar_auditoria(request.user, evento, 'Solicitante', solicitante.pk, antes, despues)
    return solicitante


@login_required
def buscar_solicitante(request):
    """Datos de un solicitante por RUT, para completar los formularios (responde en JSON)."""
    rut = limpiar_rut(request.GET.get('rut', ''))
    solicitante = Solicitante.objects.filter(rut=rut).prefetch_related('cargos__organizacion').first() if rut else None
    if solicitante is None:
        return JsonResponse({'encontrado': False, 'rut': rut})
    return JsonResponse({
        'encontrado': True, 'rut': solicitante.rut, 'nombre': solicitante.nombre, 'telefono': solicitante.telefono,
        'cargos': [f"{c.get_cargo_display()} de {c.organizacion}" for c in solicitante.cargos.all()],
    })


# Sugerencias al escribir: desde 4 caracteres y a lo más 5 personas, para no exponer la lista completa
SUGERENCIAS_MINIMO = 4
SUGERENCIAS_MAXIMO = 5


@login_required
def sugerir_solicitantes(request):
    """Solicitantes registrados cuyo RUT o nombre empieza con lo escrito (responde en JSON).
    Con dígitos busca por RUT, con o sin puntos y guion (12.345 o 12345); con letras, por nombre."""
    texto = request.GET.get('q', '').strip()
    limpio = texto.replace('.', '').replace('-', '').replace(' ', '').upper()
    if len(limpio) < SUGERENCIAS_MINIMO:
        return JsonResponse({'sugerencias': []})
    if limpio[:-1].isdigit() or limpio.isdigit():
        # El RUT se guarda con guion (12345678-5): se compara sin él para que 123456785 también calce
        solicitantes = (Solicitante.objects.annotate(rut_sin_guion=Replace('rut', Value('-'), Value('')))
                        .filter(rut_sin_guion__startswith=limpio).order_by('rut'))
    else:
        solicitantes = Solicitante.objects.filter(nombre__istartswith=texto).order_by('nombre')
    sugerencias = [{'rut': s.rut, 'nombre': s.nombre, 'telefono': s.telefono}
                   for s in solicitantes[:SUGERENCIAS_MAXIMO]]
    return JsonResponse({'sugerencias': sugerencias})


def atencion_form(request, atencion=None):
    nueva = atencion is None
    if request.method == 'POST':
        form = AtencionForm(request.POST, instance=atencion)
        if form.is_valid():
            antes = '' if nueva else f"{atencion}"
            atencion = form.save(commit=False)
            if nueva:
                atencion.usuario = request.user  # queda registrada a nombre de quien inició sesión
            atencion.solicitante = registrar_solicitante(form, request)
            atencion.save()
            registrar_auditoria(request.user, 'CREACION' if nueva else 'MODIFICACION', 'AtencionSocial', atencion.pk,
                                antes, f"{atencion}")
            messages.success(request, f"Atención {atencion.codigo()} {'registrada' if nueva else 'actualizada'}.")
            return redirect('actividades:gestion_social')
    else:
        form = AtencionForm(instance=atencion)
    return render(request, 'actividades/atencion_form.html', {'form': form, 'object': atencion})


@permiso_requerido('ActividadesApp.add_atencionsocial', 'Crear Atención Social')
def atencion_crear(request):
    if not request.user.is_authenticated:
        return redirect('users:login')
    # Agregan atenciones el Funcionario y el Administrador; el Delegado y el Coordinador solo las visualizan
    if not request.user.puede_registrar():
        return acceso_denegado(request, 'Agregar Atención')
    return atencion_form(request)


@permiso_requerido('ActividadesApp.add_atencionsocial', 'Editar Atención Social')
def atencion_editar(request, pk):
    if not request.user.is_authenticated:
        return redirect('users:login')
    atencion = get_object_or_404(AtencionSocial, pk=pk)
    if not puede_editar_atencion(request.user, atencion):
        return acceso_denegado(request, f"la atención {atencion.codigo()}")
    return atencion_form(request, atencion)


@permiso_requerido('ActividadesApp.delete_atencionsocial', 'Eliminar Atención Social')
def atencion_eliminar(request, pk):
    if not request.user.is_authenticated:
        return redirect('users:login')
    if not request.user.es_administrador():
        return acceso_denegado(request, 'Eliminar Atención')
    atencion = get_object_or_404(AtencionSocial, pk=pk)
    if request.method == 'POST':
        descripcion = f"{atencion}"
        atencion.delete()  # las actividades vinculadas quedan, sin solicitud
        registrar_auditoria(request.user, 'ELIMINACION', 'AtencionSocial', pk, descripcion, '')
        messages.success(request, "Atención eliminada.")
    return redirect('actividades:gestion_social')


# ---------------------------------------------------------------------------
# Verificación de evidencias
# ---------------------------------------------------------------------------
@permiso_requerido('ActividadesApp.validar_evidencia', 'Verificación')
def verificacion(request):
    if not request.user.is_authenticated:
        return redirect('users:login')
    if not request.user.puede_verificar():
        return acceso_denegado(request, 'Verificación')

    codigo, delegacion, nombre = delegacion_seleccionada(request)
    # Las gestiones del Delegado no se validan: no suman puntaje
    pendientes = Evidencia.objects.filter(estado_revision='PENDIENTE', actividad__es_gestion=False).select_related(
        'actividad__solicitante',         'actividad', 'actividad__usuario', 'actividad__item', 'actividad__encargado').order_by('fecha')
    # Buscador por funcionario: nombre, apellido o RUT de quien la registró o de su encargado
    q = request.GET.get('q', '').strip()
    if q:
        pendientes = pendientes.filter(
            Q(actividad__usuario__first_name__icontains=q) | Q(actividad__usuario__last_name__icontains=q)
            | Q(actividad__usuario__username__icontains=q) | Q(actividad__encargado__first_name__icontains=q)
            | Q(actividad__encargado__last_name__icontains=q) | Q(actividad__encargado__username__icontains=q))
    if not request.user.es_administrador():
        # El Delegado verifica solo las actividades de su delegación
        if request.user.delegacion is None:
            messages.warning(request, "No tiene delegación asignada: no hay evidencias que pueda verificar.")
            pendientes = pendientes.none()
        else:
            pendientes = pendientes.filter(actividad__delegacion=request.user.delegacion)
    elif delegacion is not None:
        pendientes = pendientes.filter(actividad__delegacion=delegacion)

    lista = []
    seleccionada = None
    id_seleccionada = request.GET.get('evidencia_id', '')
    hoy = timezone.localdate()
    for evidencia in pendientes:
        fila = {
            'id': evidencia.pk,
            'codigo': evidencia.codigo(),
            'fecha_registro': evidencia.fecha,
            'funcionario': evidencia.actividad.usuario,
            'item': evidencia.actividad.item.nombre,
            'descripcion': evidencia.actividad.solicitud_problema,
            'accion': evidencia.actividad.accion,
            'actividad_id': evidencia.actividad_id,
            'folio': evidencia.actividad.folio(),
            'version': evidencia.version,
            'comentario': evidencia.comentario,
            'depende_externos': evidencia.actividad.depende_externos,
            'fecha_realizacion': evidencia.actividad.fecha_realizacion,
            'encargado': evidencia.actividad.encargado,
            'imagen': evidencia.imagen,
            'documento': evidencia.documento,
            'es_avance': evidencia.es_avance,
            'solicitante': evidencia.actividad.solicitante,
            'dias_sin_validar': (hoy - timezone.localtime(evidencia.fecha).date()).days,
        }
        lista.append(fila)
        if str(evidencia.pk) == id_seleccionada:
            seleccionada = fila

    data = {
        'evidencias_pendientes': lista,
        'evidencia_seleccionada': seleccionada,
        'q': q,
    }
    return render(request, 'actividades/verificacion.html', data)


@permiso_requerido('ActividadesApp.validar_evidencia', 'Validar Evidencia')
def validar_evidencia(request, pk):
    if not request.user.is_authenticated:
        return redirect('users:login')
    if not request.user.puede_verificar():
        return acceso_denegado(request, 'Verificación')
    if request.method != 'POST':
        return redirect('actividades:verificacion')

    evidencia = get_object_or_404(Evidencia, pk=pk)
    # Se bloquea la actividad y se vuelve a leer la evidencia: si dos verificadores deciden a la vez, el segundo
    # espera, ve la primera validación y recibe "Evidencia Revisada" (antes: deadlock o error 500 por duplicado)
    actividad_para_modificar(request, evidencia.actividad_id)
    evidencia = Evidencia.objects.select_for_update().get(pk=evidencia.pk)
    if not request.user.es_administrador():
        delegacion_actividad = evidencia.actividad.delegacion_id
        if request.user.delegacion_id is None or request.user.delegacion_id != delegacion_actividad:
            messages.error(request, "Solo puede verificar evidencias de funcionarios de su delegación.")
            return redirect('actividades:verificacion')
    decision = request.POST.get('decision', '')
    observacion = request.POST.get('observacion', '').strip()

    if evidencia.estado_revision != 'PENDIENTE' or Validacion.objects.filter(evidencia=evidencia).exists():
        messages.error(request, "Evidencia Revisada")
        return redirect('actividades:verificacion')
    if evidencia.actividad.es_responsable(request.user):
        messages.error(request, "No puede validar una actividad que usted registró o tiene a su cargo.")
        return redirect('actividades:verificacion')
    if evidencia.actividad.periodo.periodo_cerrado():
        # RF-038: validar ahora cambiaría el resultado de un periodo ya cerrado
        messages.error(request, f"El periodo {evidencia.actividad.periodo} está cerrado: sus resultados ya no cambian. "
                                "Para validar esta evidencia, el Coordinador o el Administrador debe reabrirlo.")
        return redirect('actividades:verificacion')
    # Rechazar invalida la evidencia, no la actividad: se debe cumplir igual y el funcionario la resube
    if decision not in ['APROBAR', 'RECHAZAR']:
        messages.error(request, "Decisión no válida.")
        return redirect('actividades:verificacion')
    if decision == 'RECHAZAR' and not observacion:
        messages.error(request, "Para rechazar la evidencia debe escribir una observación que explique el motivo.")
        return redirect(reverse('actividades:verificacion') + f"?evidencia_id={evidencia.pk}")
    if evidencia.es_avance:
        # Avance del Tubo: se aprueba o rechaza, pero la actividad sigue en el Tubo hasta su cierre
        Validacion.objects.create(evidencia=evidencia, decision=decision, observacion=observacion,
                                  verificador=request.user, otorga_puntaje=False)
        anterior = evidencia.estado_revision
        evidencia.estado_revision = 'APROBADA' if decision == 'APROBAR' else 'RECHAZADA'
        evidencia.save(update_fields=['estado_revision'])
        registrar_auditoria(request.user, 'MODIFICACION', 'Evidencia', evidencia.pk, anterior,
                            f"{evidencia.estado_revision} (avance del Tubo)")
        messages.success(request, f"Avance {evidencia.codigo()} de {evidencia.actividad.folio()} "
                                  f"{'aprobado' if decision == 'APROBAR' else 'rechazado'}. La actividad sigue en el "
                                  "Tubo hasta que la cierre como realizada desde su detalle.")
        return redirect('actividades:verificacion')
    # Al validar, el Delegado decide si la actividad suma puntaje: la acción realizada sí, la coordinación previa no
    puntaje = request.POST.get('otorga_puntaje', '')
    if decision == 'APROBAR' and puntaje not in ['SI', 'NO']:
        messages.error(request, "Indique si la actividad suma puntaje (Sí o No).")
        return redirect(reverse('actividades:verificacion') + f"?evidencia_id={evidencia.pk}")

    otorga = decision == 'APROBAR' and puntaje == 'SI'
    Validacion.objects.create(evidencia=evidencia, decision=decision, observacion=observacion, verificador=request.user,
                              otorga_puntaje=otorga)
    nuevos_estados = {'APROBAR': 'APROBADA', 'RECHAZAR': 'RECHAZADA'}
    anterior = evidencia.estado_revision
    evidencia.estado_revision = nuevos_estados[decision]
    evidencia.save()
    evidencia.actividad.sincronizar_estado()
    nuevo = evidencia.estado_revision + (f" (suma puntaje: {'Sí' if otorga else 'No'})" if decision == 'APROBAR' else '')
    registrar_auditoria(request.user, 'MODIFICACION', 'Evidencia', evidencia.pk, anterior, nuevo)

    if decision == 'APROBAR':
        texto = "suma puntaje" if otorga else "no suma puntaje"
        messages.success(request, f"Actividad {evidencia.actividad.folio()} validada: queda completada y {texto}.")
    else:
        messages.success(request, f"Evidencia {evidencia.codigo()} rechazada: el funcionario debe agregarla de nuevo.")
        from ActividadesApp.avisos import aviso_rechazo  # aviso por correo con el motivo
        aviso_rechazo(evidencia, observacion, request.user)
    return redirect('actividades:verificacion')


@permiso_requerido('ActividadesApp.validar_evidencia', 'Puntaje de la actividad')
def cambiar_puntaje(request, pk):
    """Después de validar, el Delegado de la delegación (o el Administrador) puede cambiar si la actividad suma
    puntaje. El cambio queda en la auditoría."""
    actividad = actividad_para_modificar(request, pk)
    if request.method != 'POST':
        return redirect('actividades:actividad_detalle', pk=actividad.pk)
    if not puede_cambiar_puntaje(request.user, actividad):
        messages.error(request, "No puede cambiar el puntaje de esta actividad.")
        return redirect('actividades:actividad_detalle', pk=actividad.pk)
    puntaje = request.POST.get('otorga_puntaje', '')
    if puntaje not in ['SI', 'NO']:
        messages.error(request, "Indique si la actividad suma puntaje (Sí o No).")
        return redirect('actividades:actividad_detalle', pk=actividad.pk)
    validacion = actividad.validacion_vigente()
    antes = 'Sí' if validacion.otorga_puntaje else 'No'
    validacion.otorga_puntaje = puntaje == 'SI'
    validacion.save(update_fields=['otorga_puntaje'])
    despues = 'Sí' if validacion.otorga_puntaje else 'No'
    registrar_auditoria(request.user, 'MODIFICACION', 'Validacion', validacion.pk, f"Suma puntaje: {antes}",
                        f"Suma puntaje: {despues}")
    messages.success(request, f"Actividad {actividad.folio()}: suma puntaje = {despues}.")
    return redirect('actividades:actividad_detalle', pk=actividad.pk)

