# Where the reports sent from fttune's page are kept (collector.py), beside the page at /report.
# Built from the repository's root: docker build -f tuner/deploy/report/Dockerfile .
# Its reports go in /data: give it a volume there. Reading them needs REPORT_PASSWORD.
FROM python:3.13-alpine
RUN adduser -D -H -u 10001 reports && mkdir /data && chown reports /data
COPY tuner/deploy/report/collector.py /app/collector.py
USER reports
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://127.0.0.1:8000/report/health || exit 1
CMD ["python", "-I", "-B", "/app/collector.py"]
