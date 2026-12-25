FROM python:3.12-slim
WORKDIR /srv
COPY app ./app
RUN chmod -R a+rX /srv/app
ENV PYTHONUNBUFFERED=1
USER 568:568
EXPOSE 8790
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8790/health',timeout=4)"
CMD ["python", "-m", "app.main"]
