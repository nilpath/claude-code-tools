package watchpr

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"time"
)

type clock interface {
	now() float64
	observedAt() string
	sleep(float64)
}
type realClock struct{ start time.Time }

func (c realClock) now() float64     { return time.Since(c.start).Seconds() }
func (realClock) observedAt() string { return time.Now().UTC().Format("2006-01-02T15:04:05.000Z") }
func timerDelay(seconds float64) time.Duration {
	ms := seconds * 1000
	if ms < 1 || ms > math.MaxInt32 {
		ms = 1
	}
	return time.Duration(ms) * time.Millisecond
}
func (realClock) sleep(s float64)                   { time.Sleep(timerDelay(s)) }
func (o polling) expired(started, now float64) bool { return o.Timeout > 0 && now-started >= o.Timeout }
func backoff(interval float64, failures int) float64 {
	if failures >= 4 {
		return 300
	}
	return min(max(interval, 60)*math.Exp2(float64(failures-1)), 300)
}

type watcher struct {
	options
	clock
	run      runner
	out      io.Writer
	sequence int
}

func (w *watcher) emit(e event) error {
	w.sequence++
	e.Schema = 1
	e.Mode = w.Mode
	e.Sequence = w.sequence
	e.ObservedAt = w.observedAt()
	if w.Pretty {
		return writeLine(w.out, pretty(e))
	}
	var b bytes.Buffer
	enc := json.NewEncoder(&b)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(e); err != nil {
		return err
	}
	return writeLine(w.out, b.String())
}
func (w *watcher) simple(contexts []pr) (event, error) {
	rows := make([]snapshot, 0, len(contexts))
	for _, p := range contexts {
		s, err := w.run.snapshot(p, true)
		if err != nil {
			return event{}, err
		}
		rows = append(rows, s)
	}
	if w.StatusOnly {
		return event{Kind: "STATUS", Reason: "status-only", Rows: rows}.terminal(0), nil
	}
	if w.Mode == "stack" {
		if err := w.emit(event{Kind: "STATUS", Reason: "poll", Rows: rows}); err != nil {
			return event{}, err
		}
	}
	return decide(rows, w.Mode, w.Polling.AllowDraft), nil
}
func (w *watcher) queued(q *queueState) (event, bool, error) {
	p := q.next(w.now())
	s, err := w.run.snapshot(p, false)
	if err != nil {
		return event{}, false, err
	}
	if rows := q.apply(s, w.now(), w.Polling.SweepInterval); rows != nil {
		if err := w.emit(event{Kind: "STATUS", Reason: "whole-stack-sweep", Rows: rows}); err != nil {
			return event{}, false, err
		}
	}
	if len(q.sweep) > 0 {
		return event{}, false, nil
	}
	e, emit := q.evaluate(w.now(), w.Polling)
	return e, emit, nil
}
func (w *watcher) watch() (int, error) {
	contexts, err := w.run.contexts(w.options)
	if err != nil {
		var f *failure
		if !errors.As(err, &f) {
			return 1, err
		}
		return 7, w.emit(blocked(&blocker{Kind: "status-query", Failures: 1, Failure: f}))
	}
	var q *queueState
	if w.Mode == "queued-stack" && !w.StatusOnly {
		q = newQueue(contexts, w.now())
		if err := w.emit(event{Kind: "QUEUE", Queue: contexts}); err != nil {
			return 1, err
		}
	}
	started := w.now()
	failures := 0
	for {
		var e event
		emit := true
		if q == nil {
			e, err = w.simple(contexts)
		} else {
			e, emit, err = w.queued(q)
		}
		if err != nil {
			var f *failure
			if !errors.As(err, &f) {
				return 1, err
			}
			failures++
			if !f.Retryable || float64(failures) >= w.Polling.MaxErrors {
				return 7, w.emit(blocked(&blocker{Kind: "status-query", Failures: failures, Failure: f}))
			}
			delay := backoff(w.Polling.Interval, failures)
			if err := w.emit(event{Kind: "RETRY", Failure: f, Failures: failures, RetryIn: delay}); err != nil {
				return 1, err
			}
			if w.Polling.expired(started, w.now()) {
				return 5, w.emit(event{Kind: "TIMEOUT", Reason: reason{Kind: "status-unavailable", Failure: f}}.terminal(5))
			}
			w.sleep(delay)
			continue
		}
		failures = 0
		if emit {
			if err := w.emit(e); err != nil {
				return 1, err
			}
		}
		if e.Terminal {
			return *e.Exit, nil
		}
		if e.Kind == "WAITING" {
			if q == nil && w.Polling.expired(started, w.now()) {
				return 5, w.emit(event{Kind: "TIMEOUT", Reason: e.Reason}.terminal(5))
			}
			w.sleep(w.Polling.Interval)
		}
	}
}

func command(args []string, out, stderr io.Writer, run runner, c clock) int {
	o, err := parseArgs(args)
	if errors.Is(err, errHelp) {
		if err := writeLine(out, help); err != nil {
			fmt.Fprintln(stderr, err)
			return 1
		}
		return 0
	}
	if err != nil {
		fmt.Fprintln(stderr, "watch-pr: error:", err)
		return 64
	}
	w := watcher{options: o, clock: c, run: run, out: out}
	code, err := w.watch()
	if err != nil {
		fmt.Fprintln(stderr, "watch-pr:", err)
		return 1
	}
	return code
}

func Run(args []string, _ io.Reader, stdout, stderr io.Writer) int {
	return command(args, stdout, stderr, execute, realClock{time.Now()})
}
