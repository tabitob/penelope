FROM alpine:3.20
ARG TOOLS=""
RUN if [ -n "$TOOLS" ]; then apk add --no-cache $TOOLS; fi
