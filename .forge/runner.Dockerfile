# The image every Forge run of this repository runs in.
#
# Every tool is copied from an image, so no RUN line reaches the network:
#   Go 1.23      backend/, database/cmd/migrate, go-jsonschema (make generate)
#   Python 3.12  orchestrator/, database/check_schema.py, datamodel-codegen (make generate)
#   Node 22/npm  frontend/, the openapi-generator-cli npx wrapper (make generate)
#   Java 17      the openapi-generator jar (make generate)
#   temporal     the dev server orchestrator/tests/test_workflow.py starts; that file skips
#                every test when no `temporal` is on PATH
# The base, python:3.12-bookworm (Debian 12, glibc 2.36, built on buildpack-deps), already holds
# bash, coreutils, ca-certificates, git, make and curl.
FROM golang:1.23-bookworm AS go
FROM node:22-bookworm-slim AS node
FROM eclipse-temurin:17-jre AS java
FROM temporalio/temporal:latest AS temporal
FROM openapitools/openapi-generator-cli:v7.28.0 AS openapi-generator

FROM python:3.12-bookworm
LABEL com.forge.harness=mounted

COPY --from=go /usr/local/go /usr/local/go
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
COPY --from=java /opt/java/openjdk /opt/java/openjdk
# A static (CGO_ENABLED=0) build, so it runs on this glibc base although its image is Alpine.
COPY --from=temporal /usr/local/bin/temporal /usr/local/bin/temporal
# The generator version openapitools.json pins. The gate's codegen-jar step puts it at
# .tools/openapi-generator/7.28.0.jar, where the npx wrapper looks before it downloads the jar
# from Maven Central. Bump this tag, the file name and that step with openapitools.json.
COPY --from=openapi-generator /opt/openapi-generator/modules/openapi-generator-cli/target/openapi-generator-cli.jar /opt/openapi-generator/openapi-generator-cli-7.28.0.jar

# -modcacherw: module cache files stay deletable, so a shared GOMODCACHE folder can be pruned.
ENV JAVA_HOME=/opt/java/openjdk \
    PATH=/usr/local/go/bin:/opt/java/openjdk/bin:$PATH \
    GOFLAGS=-modcacherw

RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && groupadd --gid 1001 runner \
 && useradd --uid 1001 --gid 1001 --create-home --shell /bin/bash runner \
 && mkdir -p /work /pnpm-store \
 && chown runner:runner /work /pnpm-store

WORKDIR /work
USER runner
