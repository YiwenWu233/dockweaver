FROM golang:1.23-alpine AS builder

WORKDIR /src

COPY go.* ./
RUN go mod download

COPY . .

RUN go mod tidy && \
    mkdir -p /out/app /out/work && \
    CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /out/app/pink main.go && \
    cp app-docker.yaml /out/app/app-docker.yaml && \
    touch /out/work/.keep

FROM gcr.io/distroless/static-debian12:nonroot

COPY --chown=nonroot:nonroot --from=builder /out/app /app
COPY --chown=nonroot:nonroot --from=builder /out/work /work

WORKDIR /work
USER nonroot:nonroot

EXPOSE 8001

ENTRYPOINT ["/app/pink", "-conf", "/app/app-docker.yaml"]