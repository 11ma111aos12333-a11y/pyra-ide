FROM python:3.13-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb imagemagick xdotool fonts-dejavu fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
ENV PYRA_HOST=0.0.0.0
EXPOSE 8000
CMD ["python", "server.py", "--port", "8000"]
