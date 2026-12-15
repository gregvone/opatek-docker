FROM debian:bookworm-slim
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends cups cups-client cups-filters smbclient ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY cupsd.conf /etc/cups/cupsd.conf
COPY entrypoint.sh /usr/local/bin/opatek-cups-entrypoint
COPY m100smb /usr/lib/cups/backend/m100smb
RUN chmod 0755 /usr/local/bin/opatek-cups-entrypoint && chmod 0700 /usr/lib/cups/backend/m100smb
EXPOSE 631
ENTRYPOINT ["/usr/local/bin/opatek-cups-entrypoint"]
