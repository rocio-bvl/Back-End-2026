"""Llave única de cada meta (periodo, cargo, ítem, delegación y funcionario).

Antes nada impedía dos metas iguales (por ejemplo, dos personas guardando la misma meta a la vez): el cálculo usaba
una y la pantalla podía modificar la otra. Esta migración junta las repetidas (queda la última guardada, la de id
mayor; los indicadores guardados de las otras pasan a ella) y después deja la columna como única."""
from django.db import migrations, models


def clave(meta):
    return f"{meta.periodo_id}:{meta.cargo_id}:{meta.item_id}:{meta.delegacion_id or '-'}:{meta.usuario_id or '-'}"


def completar_y_unir(apps, schema_editor):
    MetaDesempeno = apps.get_model('IndicadoresApp', 'MetaDesempeno')
    IndicadorDesempeno = apps.get_model('IndicadoresApp', 'IndicadorDesempeno')
    vistas = {}
    for meta in MetaDesempeno.objects.order_by('-pk'):
        llave = clave(meta)
        if llave in vistas:  # repetida y más antigua: sus indicadores pasan a la que queda
            IndicadorDesempeno.objects.filter(meta_id=meta.pk).update(meta_id=vistas[llave])
            print(f"\n  Meta repetida {meta.pk} unida a {vistas[llave]} ({llave})")
            meta.delete()
            continue
        vistas[llave] = meta.pk
        MetaDesempeno.objects.filter(pk=meta.pk).update(clave=llave)


class Migration(migrations.Migration):

    dependencies = [
        ('IndicadoresApp', '0008_meta_individual'),
    ]

    operations = [
        migrations.AddField(
            model_name='metadesempeno',
            name='clave',
            field=models.CharField(editable=False, max_length=80, null=True, verbose_name='Clave del alcance'),
        ),
        migrations.RunPython(completar_y_unir, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='metadesempeno',
            name='clave',
            field=models.CharField(editable=False, max_length=80, unique=True, verbose_name='Clave del alcance'),
        ),
    ]
