from app.providers.base import Provider


class MagnitProvider(Provider):
    id, name = "magnit", "Магнит"

    def __init__(self):
        super().__init__("Доступ к розничному каталогу для использования агрегатором требует подтверждения")
