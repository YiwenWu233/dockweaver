FROM golang:1.23-alpine AS builder

WORKDIR /src

COPY go.mod go.sum ./
RUN go mod download

COPY . .

RUN mkdir -p /out && \
    CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/pink .

FROM gcr.io/distroless/static-debian12:nonroot

WORKDIR /tmp

COPY --from=builder --chown=65532:65532 /out/pink /app/pink
COPY --chown=65532:65532 app-docker.yaml /app/app-docker.yaml

USER 65532:65532

EXPOSE 8001

ENTRYPOINT ["/app/pink", "-conf", "/app/app-docker.yaml"]