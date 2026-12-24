FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY . .
# Build the demo index into the image. Change TARGET to showcase another repository.
ARG TARGET=https://github.com/django/django.git
RUN pip install --no-cache-dir . \
 && git clone "$TARGET" /srv/target \
 && graveyard --db /app/data/graveyard.db index /srv/target \
 && graveyard --db /app/data/graveyard.db check "warm the search cache"
EXPOSE 8000
CMD ["graveyard", "--db", "/app/data/graveyard.db", "serve", "--host", "0.0.0.0", "--port", "8000"]
