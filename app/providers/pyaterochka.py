from app.providers.base import Provider


class PyaterochkaProvider(Provider):
    id, name = "pyaterochka", "Пятёрочка"

    def __init__(self):
        super().__init__("Изученные клиенты обращаются к внутренним интерфейсам. Открытый интерфейс каталога не подтверждён")
