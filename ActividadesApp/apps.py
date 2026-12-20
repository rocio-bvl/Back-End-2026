from django.apps import AppConfig


class ActividadesappConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ActividadesApp"

    def ready(self):
        # Al eliminar una evidencia (o la actividad completa), se borran también su fotografía y su documento PDF
        from ActividadesApp import senales  # noqa: F401
