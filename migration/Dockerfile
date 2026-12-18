FROM docker.io/library/python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV SQLITE_TMPDIR=/scratch TMPDIR=/scratch
ARG REVISION=local
LABEL org.opencontainers.image.source="https://github.com/harveyff/terminus-apps" \
      org.opencontainers.image.revision=$REVISION
WORKDIR /migration
COPY --chmod=0555 boot.py shared.py hermes.py oc.py ./
USER 1000:1000
ENTRYPOINT ["python3","-IB","/migration/boot.py"]
