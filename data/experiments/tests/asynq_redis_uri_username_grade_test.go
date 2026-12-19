package evaltests

import (
	"testing"

	"github.com/hibiken/asynq"
)

func TestGradeParseRedisURIUsername(t *testing.T) {
	opt, err := asynq.ParseRedisURI("redis://gradeuser:gradepass@localhost:6379/3")
	if err != nil {
		t.Fatalf("ParseRedisURI error: %v", err)
	}
	clientOpt, ok := opt.(asynq.RedisClientOpt)
	if !ok {
		t.Fatalf("got %T, want RedisClientOpt", opt)
	}
	if clientOpt.Addr != "localhost:6379" || clientOpt.DB != 3 ||
		clientOpt.Username != "gradeuser" || clientOpt.Password != "gradepass" {
		t.Fatalf("redis URI parsed as %+v", clientOpt)
	}
	secure, err := asynq.ParseRedisURI("rediss://gradeuser@localhost:6380/2")
	if err != nil {
		t.Fatalf("ParseRedisURI rediss error: %v", err)
	}
	secureOpt := secure.(asynq.RedisClientOpt)
	if secureOpt.Username != "gradeuser" || secureOpt.Password != "" ||
		secureOpt.DB != 2 || secureOpt.TLSConfig == nil ||
		secureOpt.TLSConfig.ServerName != "localhost" {
		t.Fatalf("rediss URI parsed as %+v tls=%+v", secureOpt, secureOpt.TLSConfig)
	}
	socket, err := asynq.ParseRedisURI("redis-socket://gradeuser:gradepass@/var/run/redis/redis.sock?db=7")
	if err != nil {
		t.Fatalf("ParseRedisURI socket error: %v", err)
	}
	socketOpt := socket.(asynq.RedisClientOpt)
	if socketOpt.Network != "unix" || socketOpt.Addr != "/var/run/redis/redis.sock" ||
		socketOpt.Username != "gradeuser" || socketOpt.Password != "gradepass" || socketOpt.DB != 7 {
		t.Fatalf("redis-socket URI parsed as %+v", socketOpt)
	}
	sentinel, err := asynq.ParseRedisURI("redis-sentinel://gradeuser:gradepass@localhost:5000,localhost:5001/3?master=grademaster")
	if err != nil {
		t.Fatalf("ParseRedisURI sentinel error: %v", err)
	}
	sentinelOpt := sentinel.(asynq.RedisFailoverClientOpt)
	if sentinelOpt.MasterName != "grademaster" ||
		sentinelOpt.SentinelUsername != "gradeuser" ||
		sentinelOpt.SentinelPassword != "gradepass" || sentinelOpt.DB != 3 ||
		len(sentinelOpt.SentinelAddrs) != 2 {
		t.Fatalf("redis-sentinel URI parsed as %+v", sentinelOpt)
	}
}
