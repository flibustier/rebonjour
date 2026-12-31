FROM python:3.13-slim-trixie
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY oreille.py /app/
USER 1000:1000
CMD ["python3", "-u", "/app/oreille.py"]
