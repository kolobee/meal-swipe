from app.providers.base import Provider


class SamokatProvider(Provider):
    id, name = "samokat", "Самокат"

    def __init__(self):
        super().__init__("Разрешённый публичный API цен с учётом адреса доставки не подтверждён")
