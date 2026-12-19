package evaltests

import (
	"context"
	"errors"
	"testing"

	"github.com/hibiken/asynq"
	"github.com/redis/go-redis/v9"
)

func TestGradeQueueNotFound(t *testing.T) {
	rdb := redis.NewClient(&redis.Options{Addr: "127.0.0.1:6379", DB: 14})
	defer rdb.Close()
	if err := rdb.FlushDB(context.Background()).Err(); err != nil {
		t.Fatalf("flush redis: %v", err)
	}
	opt := asynq.RedisClientOpt{Addr: "127.0.0.1:6379", DB: 14}
	insp := asynq.NewInspector(opt)
	defer insp.Close()
	const q = "nonexistent-grade-queue"
	checks := []struct {
		name string
		err  error
	}{
		{"GetQueueInfo", func() error { _, err := insp.GetQueueInfo(q); return err }()},
		{"History", func() error { _, err := insp.History(q, 7); return err }()},
		{"DeleteAllScheduledTasks", func() error { _, err := insp.DeleteAllScheduledTasks(q); return err }()},
		{"DeleteAllRetryTasks", func() error { _, err := insp.DeleteAllRetryTasks(q); return err }()},
		{"DeleteAllArchivedTasks", func() error { _, err := insp.DeleteAllArchivedTasks(q); return err }()},
		{"DeleteAllCompletedTasks", func() error { _, err := insp.DeleteAllCompletedTasks(q); return err }()},
		{"RunAllScheduledTasks", func() error { _, err := insp.RunAllScheduledTasks(q); return err }()},
		{"RunAllRetryTasks", func() error { _, err := insp.RunAllRetryTasks(q); return err }()},
		{"RunAllArchivedTasks", func() error { _, err := insp.RunAllArchivedTasks(q); return err }()},
		{"ArchiveAllScheduledTasks", func() error { _, err := insp.ArchiveAllScheduledTasks(q); return err }()},
		{"ArchiveAllRetryTasks", func() error { _, err := insp.ArchiveAllRetryTasks(q); return err }()},
	}
	for _, tc := range checks {
		if tc.err == nil {
			t.Errorf("%s returned nil error, want ErrQueueNotFound", tc.name)
			continue
		}
		if !errors.Is(tc.err, asynq.ErrQueueNotFound) {
			t.Errorf("%s error = %v, want errors.Is(err, ErrQueueNotFound)", tc.name, tc.err)
		}
	}
}
