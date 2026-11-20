FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY scripts/install_translation_models.py ./install_translation_models.py
RUN python install_translation_models.py
RUN useradd --system --no-create-home meals
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
USER meals
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
