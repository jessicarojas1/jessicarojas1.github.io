# Backup and restore tools. The client has the same major version as the database.
FROM postgres:16-alpine
RUN apk add --no-cache openssl
COPY scripts/backup.sh scripts/restore.sh deploy/backup-loop.sh /usr/local/bin/
USER postgres
ENTRYPOINT []
CMD ["backup-loop.sh"]
