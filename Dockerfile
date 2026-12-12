FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn
COPY hp_scan.py hp_scan_ui.py ./
COPY static static
EXPOSE 5000
# one worker: scan state is in-process
CMD ["gunicorn", "-w", "1", "--threads", "4", "--timeout", "300", "-b", "0.0.0.0:5000", "hp_scan_ui:app"]
