from app.providers.base import Provider


class DixyProvider(Provider):
    id, name = "dixy", "Дикси"

    def __init__(self):
        super().__init__("Открытый каталог API не подтверждён. Сторонние клиенты сообщают об ограничениях доступа")
