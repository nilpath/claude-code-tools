package watchpr

type blocker struct {
	Kind     string       `json:"kind"`
	PR       *pr          `json:"pr,omitempty"`
	Facts    *facts       `json:"facts,omitempty"`
	Threads  []unresolved `json:"threads,omitempty"`
	CI       *ci          `json:"ci,omitempty"`
	Reason   string       `json:"reason,omitempty"`
	Failures int          `json:"failures,omitempty"`
	Failure  *failure     `json:"failure,omitempty"`
}

func (b blocker) exit() int {
	switch b.Kind {
	case "merge-conflicts":
		return 2
	case "review-threads":
		return 3
	case "failing-checks":
		return 4
	case "merge-gate":
		return 6
	case "status-query":
		return 7
	default:
		panic("unclassified blocker: " + b.Kind)
	}
}
func (s snapshot) conflicts() bool {
	return s.Kind == "open" && (s.Facts.Mergeable.String() == "CONFLICTING" || s.Facts.MergeState.String() == "DIRTY" || s.Facts.MergeState.String() == "CONFLICTING")
}
func (s snapshot) gate(allowDraft bool) string {
	switch {
	case s.Kind == "closed":
		return "closed-without-merge"
	case s.Kind != "open":
		return ""
	case s.Facts.Draft && !allowDraft:
		if s.CI.Kind == "ci-pending" {
			return ""
		}
		return "draft-pr"
	case s.Facts.Review.String() == "CHANGES_REQUESTED":
		return "changes-requested"
	default:
		return ""
	}
}

// A conflict in any row outranks threads, checks and gates in earlier rows.
func firstBlocker(rows []snapshot, allowDraft bool) *blocker {
	for _, s := range rows {
		if s.conflicts() {
			return &blocker{Kind: "merge-conflicts", PR: &s.Context, Facts: &s.Facts}
		}
	}
	for _, s := range rows {
		if s.Kind == "open" && len(s.Threads) > 0 {
			return &blocker{Kind: "review-threads", PR: &s.Context, Threads: s.Threads}
		}
	}
	for _, s := range rows {
		if s.Kind == "open" && (s.CI.Kind == "ci-failing" || s.CI.Kind == "ci-github-rejected") {
			return &blocker{Kind: "failing-checks", PR: &s.Context, CI: &s.CI}
		}
	}
	for _, s := range rows {
		if reason := s.gate(allowDraft); reason != "" {
			return &blocker{Kind: "merge-gate", PR: &s.Context, Reason: reason}
		}
	}
	return nil
}

type gate struct {
	State  string `json:"state"`
	Review text   `json:"reviewDecision"`
	Draft  string `json:"draft"`
}
type proof struct {
	Mergeability string       `json:"mergeability"`
	Threads      []unresolved `json:"threads"`
	CI           ci           `json:"ci"`
	Gate         gate         `json:"gate"`
}
type contribution struct {
	Kind     string `json:"kind"`
	Context  pr     `json:"context"`
	MergedAt *text  `json:"mergedAt,omitempty"`
	Proof    *proof `json:"proof,omitempty"`
}

func (s snapshot) contribution() contribution {
	if s.Kind == "merged" {
		return contribution{Kind: "merged-pr", Context: s.Context, MergedAt: &s.Facts.MergedAt}
	}
	draft := "not-draft"
	if s.Facts.Draft {
		draft = "draft-allowed"
	}
	return contribution{Kind: "ready-pr", Context: s.Context, Proof: &proof{"clear", s.Threads, s.CI, gate{"OPEN", s.Facts.Review, draft}}}
}

type scope struct {
	Kind string         `json:"kind"`
	PR   *contribution  `json:"pr,omitempty"`
	PRs  []contribution `json:"prs,omitempty"`
}
type reason struct {
	Kind     string   `json:"kind"`
	Pending  []check  `json:"pending,omitempty"`
	Failure  *failure `json:"failure,omitempty"`
	Count    int      `json:"unmergedCount,omitempty"`
	Frontier *pr      `json:"frontier,omitempty"`
}
type event struct {
	Schema     int        `json:"schemaVersion"`
	Sequence   int        `json:"sequence"`
	ObservedAt string     `json:"observedAt"`
	Mode       string     `json:"mode"`
	Kind       string     `json:"kind"`
	Terminal   bool       `json:"terminal"`
	Exit       *int       `json:"exitCode,omitempty"`
	Reason     any        `json:"reason,omitempty"` // STATUS has a string reason; waiting and timeout carry evidence.
	Rows       []snapshot `json:"rows,omitempty"`
	Scope      *scope     `json:"scope,omitempty"`
	Blocker    *blocker   `json:"blocker,omitempty"`
	Frontier   *pr        `json:"frontier,omitempty"`
	Queue      []pr       `json:"queue,omitempty"`
	Merged     any        `json:"merged,omitempty"`
	Remaining  int        `json:"remaining,omitempty"`
	Failure    *failure   `json:"failure,omitempty"`
	Failures   int        `json:"consecutiveFailures,omitempty"`
	RetryIn    float64    `json:"retryInSeconds,omitempty"`
}

func (e event) terminal(code int) event {
	e.Terminal = true
	e.Exit = &code
	return e
}
func blocked(b *blocker) event { return event{Kind: "BLOCKER", Blocker: b}.terminal(b.exit()) }

func decide(rows []snapshot, mode string, allowDraft bool) event {
	if b := firstBlocker(rows, allowDraft); b != nil {
		return blocked(b)
	}
	for _, s := range rows {
		if s.Kind == "open" && s.CI.Kind == "ci-pending" {
			return event{Kind: "WAITING", Frontier: &s.Context, Reason: reason{Kind: "pending-checks", Pending: s.CI.Pending}}
		}
	}
	sc := &scope{Kind: mode}
	if mode == "single" {
		c := rows[0].contribution()
		sc.PR = &c
	} else {
		for _, s := range rows {
			sc.PRs = append(sc.PRs, s.contribution())
		}
	}
	return event{Kind: "READY", Scope: sc}.terminal(0)
}
