"""Cambio obligatorio de la contraseña temporal en el primer ingreso (settings.CONTRASENA_TEMPORAL).

Mientras el usuario tenga debe_cambiar_clave=True, cualquier pantalla lo lleva a "Cambiar contraseña". Solo quedan
libres esa pantalla, cerrar sesión y los archivos estáticos. Con CONTRASENA_TEMPORAL=False no hace nada.
"""
from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.cache import add_never_cache_headers


class CambioClaveObligatorioMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        usuario = getattr(request, 'user', None)
        if (settings.CONTRASENA_TEMPORAL and usuario is not None and usuario.is_authenticated
                and usuario.debe_cambiar_clave):
            libres = (reverse('users:cambiar_clave'), reverse('users:logout'), '/' + settings.STATIC_URL.lstrip('/'))
            if not request.path.startswith(libres):
                return redirect('users:cambiar_clave')
        return self.get_response(request)


class SinCachePrivadaMiddleware:
    """Las pantallas de un usuario con sesión no se guardan en la caché del navegador (Cache-Control: no-store).

    Sin esto, al volver con el botón "Atrás" el navegador podía mostrar la versión anterior de una pantalla (por
    ejemplo, la lista sin la actividad recién agregada o la meta con su valor antiguo), como si el cambio no se hubiera
    guardado. También evita que, en un computador compartido, alguien vea datos con "Atrás" después de cerrar sesión.
    No toca las respuestas que ya traen su propio Cache-Control (por ejemplo, las fotos de evidencia)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        respuesta = self.get_response(request)
        usuario = getattr(request, 'user', None)
        if usuario is not None and usuario.is_authenticated and not respuesta.has_header('Cache-Control'):
            add_never_cache_headers(respuesta)
        return respuesta
