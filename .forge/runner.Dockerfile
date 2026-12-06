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
FROM golang:1.23-bookworm@sha256:167053a2bb901972bf2c1611f8f52c44d5fe7e762e5cab213708d82c421614db AS go
FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS node
FROM eclipse-temurin:17-jre@sha256:d5ba8a33c5ed157816c148ec3010926438430d197cd435324c9ef17fd86df75f AS java
FROM temporalio/temporal:latest@sha256:b228dadf9cdb6c7c02a1394b89dd76f827aac9760e458fce42f0899a10141225 AS temporal
FROM openapitools/openapi-generator-cli:v7.28.0@sha256:249e571fca62e542534772bbc20a9f9f76bccedd3632c865a9c12a0450cbfb30 AS openapi-generator

FROM python:3.12-bookworm@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7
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
