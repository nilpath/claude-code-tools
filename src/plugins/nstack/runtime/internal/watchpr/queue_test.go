package watchpr

import "testing"

func TestFrontierRetryAcrossSweepDeadline(t *testing.T) {
	first, second := pr{"o", "r", 1}, pr{"o", "r", 2}
	q := newQueue([]pr{first, second}, 0)
	o := polling{Timeout: 60, SweepInterval: 20}
	open := func(p pr) snapshot {
		return snapshot{Kind: "open", Context: p, openSnapshot: &openSnapshot{CI: ci{Kind: "ci-clean"}}}
	}
	for _, p := range []pr{first, second} {
		q.apply(open(p), 0, o.SweepInterval)
	}
	e, _ := q.evaluate(0, o)
	if e.Kind != "WAITING" || *e.Frontier != first {
		t.Fatal(e)
	}

	// The first attempt failed. Backoff crosses the sweep deadline, but the
	// retry must finish this same frontier poll rather than start a full sweep.
	if q.next(10) != first || q.next(70) != first {
		t.Fatal("retried a different PR")
	}
	if rows := q.apply(snapshot{Kind: "merged", Context: first}, 70, o.SweepInterval); rows != nil {
		t.Fatal("retry emitted a sweep")
	}
	e, _ = q.evaluate(70, o)
	if e.Kind != "ADVANCE" || e.Merged != first || *e.Frontier != second {
		t.Fatal(e)
	}
	if q.next(70) != second {
		t.Fatal("did not skip the merged predecessor")
	}
	if rows := q.apply(snapshot{Kind: "merged", Context: second}, 70, o.SweepInterval); len(rows) != 2 {
		t.Fatal("missing full sweep")
	}
	e, _ = q.evaluate(70, o)
	if e.Kind != "COMPLETE" || *e.Exit != 0 {
		t.Fatal(e)
	}
}

func TestPendingDraftDefersOnlyDraftGate(t *testing.T) {
	s := snapshot{Kind: "open", Facts: facts{Draft: true, Review: quoted("CHANGES_REQUESTED")}, openSnapshot: &openSnapshot{CI: ci{Kind: "ci-pending"}}}
	if got := decide([]snapshot{s}, "single", false); got.Kind != "WAITING" {
		t.Fatal(got)
	}
	if got := decide([]snapshot{s}, "single", true); got.Blocker == nil || got.Blocker.Reason != "changes-requested" {
		t.Fatal(got)
	}
}
