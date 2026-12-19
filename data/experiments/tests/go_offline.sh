#!/bin/sh
# Run a Go command offline inside the grader container (#020).
# Usage: sh /grader/go_offline.sh '<shell command>'
set -eu
export PATH=/usr/local/go/bin:$PATH
export GOFLAGS=-mod=mod
export GOPROXY=off
export GOSUMDB=off
export GOTOOLCHAIN=local
export GOCACHE=/tmp/gocache
# Map every module in go.mod/go.sum to a read-only clone mounted at /mods.
mods="
go-cmp:github.com/google/go-cmp
uuid:github.com/google/uuid
go-redis:github.com/redis/go-redis/v9
cron:github.com/robfig/cron/v3
cast:github.com/spf13/cast
goleak:go.uber.org/goleak
x-sys:golang.org/x/sys
x-time:golang.org/x/time
protobuf-go:google.golang.org/protobuf
xxhash:github.com/cespare/xxhash/v2
go-rendezvous:github.com/dgryski/go-rendezvous
"
for entry in $mods; do
  dir=${entry%%:*}
  mod=${entry#*:}
  if [ -d "/mods/$dir" ]; then
    go mod edit -replace "$mod=/mods/$dir"
  fi
done
# Start a local Redis on loopback; network=none still has loopback (#011/020).
if [ -x /tools/redis-server ]; then
  /tools/redis-server --daemonize yes --save "" --appendonly no \
    --bind 127.0.0.1 --port 6379 --loglevel warning >/tmp/redis.log 2>&1 || true
  sleep 0.3
fi
exec sh -c "$1"
