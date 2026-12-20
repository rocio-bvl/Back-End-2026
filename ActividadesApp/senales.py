"""Borrado de los archivos de una evidencia eliminada.

Django borra el registro de la base de datos, pero no el archivo: al eliminar una actividad (y con ella sus
evidencias), la fotografía y el documento PDF quedaban guardados en el servidor. Esas fotos pueden mostrar a vecinos,
así que se borran también.
- Se borran recién cuando la base de datos confirma la eliminación (transaction.on_commit): si la operación falla y
  se deshace, el archivo sigue en su lugar.
- Si otra evidencia usa el mismo archivo, no se borra.
"""
from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from ActividadesApp.models import Evidencia

CAMPOS_ARCHIVO = ('imagen', 'documento')


def borrar_si_nadie_lo_usa(campo, nombre, storage):
    if Evidencia.objects.filter(**{campo: nombre}).exists():
        return
    storage.delete(nombre)  # si el archivo ya no existe, no hace nada


@receiver(post_delete, sender=Evidencia, dispatch_uid='evidencia_borrar_archivos')
def borrar_archivos_de_evidencia(sender, instance, **kwargs):
    for campo in CAMPOS_ARCHIVO:
        archivo = getattr(instance, campo)
        if archivo and archivo.name:
            transaction.on_commit(
                lambda campo=campo, nombre=archivo.name, storage=archivo.storage:
                borrar_si_nadie_lo_usa(campo, nombre, storage))
