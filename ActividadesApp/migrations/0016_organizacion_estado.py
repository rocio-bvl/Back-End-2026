from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ActividadesApp', '0015_alter_organizacion_numero_registro_pj'),
    ]

    operations = [
        migrations.AddField(
            model_name='organizacion',
            name='estado',
            field=models.CharField(choices=[('ACTIVO', 'Activo'), ('INACTIVO', 'Inactivo')], default='ACTIVO', max_length=10, verbose_name='Estado'),
        ),
    ]
