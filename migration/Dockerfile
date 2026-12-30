FROM docker.io/library/python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV SQLITE_TMPDIR=/scratch TMPDIR=/scratch
ARG REVISION=local
LABEL org.opencontainers.image.source="https://github.com/harveyff/terminus-apps" \
      org.opencontainers.image.revision=$REVISION
WORKDIR /migration
COPY --chmod=0555 boot.py snapshot.py recovery.py shared.py hermes.py oc.py ./
ARG TARGETARCH
COPY --chmod=0555 supervise.py ./
COPY --chmod=0444 ttyd.LICENSE ./
COPY --chmod=0555 ttyd-${TARGETARCH} /migration/ttyd
RUN case "$TARGETARCH" in \
      amd64) hash=8a217c968aba172e0dbf3f34447218dc015bc4d5e59bf51db2f2cd12b7be4f55 ;; \
      arm64) hash=b38acadd89d1d396a0f5649aa52c539edbad07f4bc7348b27b4f4b7219dd4165 ;; \
      *) exit 1 ;; esac && echo "$hash  /migration/ttyd" | sha256sum -c -
USER 1000:1000
ENTRYPOINT ["python3","-IB","/migration/boot.py"]
