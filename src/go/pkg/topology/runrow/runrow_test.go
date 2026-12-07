package runrow

import "testing"

// The cases of topology_worker_decision (the PHP test of task 159 has the same table).
func TestDecision(t *testing.T) {
	now := int64(100000)
	cases := []struct {
		name string
		r    *Row
		want string
	}{
		{"no row", nil, "idle"},
		{"no request", &Row{}, "idle"},
		{"a user request, free", &Row{RequestedAt: now - 5, RequestedReason: "user"}, "start"},
		{"locked, heartbeat fresh", &Row{RequestedAt: now - 5, RequestedReason: "user", Owner: "x", Heartbeat: now - 10}, "locked"},
		{"lock of a dead run (heartbeat too old)", &Row{RequestedAt: now - 5, RequestedReason: "user", Owner: "x", Heartbeat: now - LockTimeout - 1}, "start"},
		{"data request soon after the last run", &Row{RequestedAt: now - 5, RequestedReason: "data", FinishedAt: now - 60}, "wait"},
		{"data request after the minimum interval", &Row{RequestedAt: now - 5, RequestedReason: "data", FinishedAt: now - WorkerMinInterval}, "start"},
		{"timer request soon after the last run", &Row{RequestedAt: now - 5, RequestedReason: "timer", FinishedAt: now - 60}, "start"},
		{"data request, never ran", &Row{RequestedAt: now - 5, RequestedReason: "data"}, "start"},
	}
	for _, c := range cases {
		if got := Decision(c.r, now, WorkerMinInterval); got != c.want {
			t.Errorf("%s: got %s, want %s", c.name, got, c.want)
		}
	}
}
