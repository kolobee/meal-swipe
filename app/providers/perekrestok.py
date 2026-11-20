from app.providers.base import Provider


class PerekrestokProvider(Provider):
    id, name = "perekrestok", "Перекрёсток"

    def __init__(self):
        super().__init__("Партнёрский доступ к розничному каталогу не подтверждён")
