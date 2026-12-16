"""Regresión: un comentario {# ... #} de Django que ocupa más de una línea no es comentario, se muestra como texto
(pasó en la animación de cierre de sesión). Se ejecutan con: python manage.py test UsuarioApp.test_plantillas"""
import re
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse


class ComentariosDePlantillaTest(TestCase):

    def test_ninguna_plantilla_tiene_comentarios_de_varias_lineas(self):
        con_error = []
        for plantilla in Path(settings.BASE_DIR, 'templates').rglob('*.html'):
            texto = plantilla.read_text(encoding='utf-8')
            for comentario in re.finditer(r'\{#(.*?)#\}', texto, re.S):
                if '\n' in comentario.group(1):
                    con_error.append(f"{plantilla.relative_to(settings.BASE_DIR)}:{texto[:comentario.start()].count(chr(10)) + 1}")
        self.assertEqual(con_error, [], 'Use {% comment %} para comentarios de varias líneas')

    def test_la_pagina_de_sesion_cerrada_no_muestra_comentarios(self):
        respuesta = self.client.get(reverse('users:sesion_cerrada'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, '{#')
        self.assertNotContains(respuesta, 'Respaldo sin JavaScript')
