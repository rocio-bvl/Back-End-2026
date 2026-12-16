"""Configuración SOLO para ejecutar pruebas. El sistema (runserver, gunicorn) nunca usa este archivo.

Es igual a config/settings.py, con un único cambio: las contraseñas de prueba se guardan con un método rápido.
El método normal (PBKDF2, 1.000.000 de repeticiones) protege las contraseñas reales, pero hace muy lentas las
pruebas, que crean varios usuarios en cada caso. Ninguna prueba depende de cómo se guarda la contraseña.

Uso:
    python manage.py test --settings=config.settings_pruebas
    python manage.py test pruebas_selenium --pattern="selenium_*.py" --settings=config.settings_pruebas
"""
from config.settings import *  # noqa: F401,F403

PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
