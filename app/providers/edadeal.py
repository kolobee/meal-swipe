from app.providers.base import Provider


class EdadealProvider(Provider):
    id, name, is_store = "edadeal", "Едадил", False

    def __init__(self):
        super().__init__("Экспериментальный адаптер. Публичный API чтения акций не подтверждён")
