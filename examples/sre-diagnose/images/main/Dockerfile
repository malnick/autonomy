FROM ghcr.io/build-trust/autonomy-python
COPY . .
RUN pip install --no-cache-dir -r requirements.txt
ENTRYPOINT ["python", "main.py"]
