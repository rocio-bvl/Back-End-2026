"""Cada actividad guarda la delegación donde se registró (antes se tomaba la delegación ACTUAL de su titular, así que
al cambiar a un funcionario de delegación todo su historial se iba con él).

Para las actividades que ya existen se usa la delegación de su territorio (el territorio es de la delegación donde
se registró); si no tiene territorio o el territorio no tiene delegación, la delegación actual de quien la registró."""
from django.db import migrations, models
import django.db.models.deletion


def completar(apps, schema_editor):
    Actividad = apps.get_model('ActividadesApp', 'Actividad')
    for actividad in Actividad.objects.select_related('territorio', 'usuario').iterator():
        delegacion = actividad.territorio.delegacion_id if actividad.territorio_id else None
        Actividad.objects.filter(pk=actividad.pk).update(delegacion_id=delegacion or actividad.usuario.delegacion_id)


class Migration(migrations.Migration):

    dependencies = [
        ('ActividadesApp', '0018_merge_organizacion_y_tubo'),
        ('UsuarioApp', '0012_indices_busquedas_frecuentes'),
    ]

    operations = [
        migrations.AddField(
            model_name='actividad',
            name='delegacion',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='actividades_registradas', to='UsuarioApp.delegacion',
                                    verbose_name='Delegación (al registrarla)'),
        ),
        migrations.RunPython(completar, migrations.RunPython.noop),
    ]
