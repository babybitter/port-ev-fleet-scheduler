# Database image: the official PostgreSQL 17 image plus the extensions this project needs.
#
# The init script is baked into the image instead of being bind-mounted, so the stack has
# no dependency on the host directory layout.
FROM postgres:17.12-bookworm
COPY postgres/initdb/ /docker-entrypoint-initdb.d/
