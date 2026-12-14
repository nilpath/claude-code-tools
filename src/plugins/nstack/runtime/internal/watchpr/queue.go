package watchpr

import "fmt"

type queueState struct {
	queue     []pr
	rows      map[float64]snapshot
	sweep     []pr
	poll      *pr
	frontier  *pr
	nextSweep float64
	started   float64
	lastWait  string
}

func newQueue(queue []pr, now float64) *queueState {
	return &queueState{queue: queue, rows: map[float64]snapshot{}, sweep: queue, started: now}
}
func (q *queueState) ordered(activeOnly bool) []snapshot {
	rows := []snapshot{}
	for _, p := range q.queue {
		if s, ok := q.rows[p.Number]; ok && (!activeOnly || s.Kind != "merged") {
			rows = append(rows, s)
		}
	}
	return rows
}
func (q *queueState) next(now float64) pr {
	if q.poll != nil {
		return *q.poll
	}
	if len(q.sweep) == 0 {
		active := q.ordered(true)
		if now < q.nextSweep {
			q.poll = &active[0].Context
			return *q.poll
		}
		for _, s := range active {
			q.sweep = append(q.sweep, s.Context)
		}
	}
	return q.sweep[0]
}
func (q *queueState) apply(s snapshot, now, sweepInterval float64) []snapshot {
	q.rows[s.Context.Number] = s
	if q.poll != nil {
		q.poll = nil
		return nil
	}
	q.sweep = q.sweep[1:]
	if len(q.sweep) > 0 {
		return nil
	}
	q.nextSweep = now + sweepInterval
	return q.ordered(false)
}
func (q *queueState) evaluate(now float64, o polling) (event, bool) {
	active := q.ordered(true)
	if len(active) == 0 {
		merged := []contribution{}
		for _, s := range q.ordered(false) {
			merged = append(merged, s.contribution())
		}
		return event{Kind: "COMPLETE", Queue: q.queue, Merged: merged}.terminal(0), true
	}
	if b := firstBlocker(active, o.AllowDraft); b != nil {
		return blocked(b), true
	}
	row := active[0]
	frontier := row.Context
	previous := q.frontier
	q.frontier = &frontier
	if previous != nil && previous.Number != frontier.Number {
		q.lastWait = ""
		return event{Kind: "ADVANCE", Merged: *previous, Frontier: &frontier, Remaining: len(active)}, true
	}
	if o.expired(q.started, now) {
		return event{Kind: "TIMEOUT", Reason: reason{Kind: "queued-stack", Frontier: &frontier, Count: len(active)}}.terminal(5), true
	}
	why := reason{Kind: "merge-queue", Count: len(active)}
	n := len(active)
	if row.CI.Kind == "ci-pending" {
		why = reason{Kind: "pending-checks", Pending: row.CI.Pending}
		n = len(why.Pending)
	}
	key := fmt.Sprintf("%s:%s:%d", why.Kind, frontier.number(), n)
	emit := key != q.lastWait
	q.lastWait = key
	return event{Kind: "WAITING", Frontier: &frontier, Reason: why}, emit
}
