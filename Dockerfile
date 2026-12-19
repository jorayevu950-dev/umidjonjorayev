FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DEBIAN_FRONTEND=noninteractive

# Fayl vositalari uchun: LibreOffice (konvertor, PDF vositalari), poppler (PDF -> rasm/matn),
# shriftlar va rasm kutubxonalari uchun tizim paketlari
RUN apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-writer libreoffice-impress libreoffice-calc \
        poppler-utils graphviz \
        fonts-liberation fonts-dejavu \
        libgl1 libglib2.0-0 libxcb1 libsm6 libxext6 libxrender1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt \
    && pip uninstall -y opencv-python opencv-contrib-python || true \
    && pip install --no-deps --force-reinstall opencv-python-headless numpy

COPY . .
CMD ["python", "bot.py"]
