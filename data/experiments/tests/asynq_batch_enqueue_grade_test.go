package evaltests

import (
	"context"
	"testing"
	"time"

	"github.com/hibiken/asynq"
	"github.com/redis/go-redis/v9"
)

func newGradeOpt() asynq.RedisClientOpt {
	return asynq.RedisClientOpt{Addr: "127.0.0.1:6379", DB: 15}
}

func flushGradeRedis(t *testing.T) {
	t.Helper()
	rdb := redis.NewClient(&redis.Options{Addr: "127.0.0.1:6379", DB: 15})
	defer rdb.Close()
	if err := rdb.FlushDB(context.Background()).Err(); err != nil {
		t.Fatalf("flush redis: %v", err)
	}
}

func TestGradeBatchEnqueue(t *testing.T) {
	flushGradeRedis(t)
	client := asynq.NewClient(newGradeOpt())
	defer client.Close()
	inspector := asynq.NewInspector(newGradeOpt())
	defer inspector.Close()

	future := time.Now().Add(time.Hour)
	tasks := []*asynq.Task{
		asynq.NewTask("grade:immediate1", []byte(`{"n":1}`)),
		asynq.NewTask("grade:scheduled", []byte(`{"n":2}`), asynq.ProcessAt(future)),
		asynq.NewTask("grade:grouped", []byte(`{"n":3}`), asynq.Group("gradegroup")),
		asynq.NewTask("grade:immediate2", []byte(`{"n":4}`)),
		nil,
		asynq.NewTask("   ", nil),
	}
	results := client.BatchEnqueueContext(context.Background(), tasks)
	if len(results) != len(tasks) {
		t.Fatalf("len(results) = %d, want %d", len(results), len(tasks))
	}
	for _, idx := range []int{0, 3} {
		r := results[idx]
		if r.Err != nil || r.TaskInfo == nil {
			t.Fatalf("results[%d] = %+v, want success with TaskInfo", idx, r)
		}
		if r.TaskInfo.State != asynq.TaskStatePending || r.TaskInfo.Queue != "default" {
			t.Fatalf("results[%d].TaskInfo = %+v, want pending in default queue", idx, r.TaskInfo)
		}
		if _, err := inspector.GetTaskInfo(r.TaskInfo.Queue, r.TaskInfo.ID); err != nil {
			t.Fatalf("task %d not stored in Redis: %v", idx, err)
		}
	}
	if r := results[1]; r.Err != nil || r.TaskInfo == nil ||
		r.TaskInfo.State != asynq.TaskStateScheduled {
		t.Fatalf("results[1] = %+v, want scheduled task", r)
	}
	for _, idx := range []int{2, 4, 5} {
		if results[idx].Err == nil || results[idx].TaskInfo != nil {
			t.Fatalf("results[%d] = %+v, want validation error without TaskInfo", idx, results[idx])
		}
	}
	// Task options are merged with call-level options and rejected for unique tasks.
	uniqueResults := client.BatchEnqueueContext(context.Background(),
		[]*asynq.Task{asynq.NewTask("grade:unique", nil, asynq.Unique(time.Hour))})
	if len(uniqueResults) != 1 || uniqueResults[0].Err == nil {
		t.Fatalf("unique task result = %+v, want error", uniqueResults)
	}
	empty := client.BatchEnqueueContext(context.Background(), nil)
	if len(empty) != 0 {
		t.Fatalf("empty batch returned %d results", len(empty))
	}
}
