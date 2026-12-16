package watchpr

import (
	"fmt"
	"strings"
)

type facts struct {
	Context    pr   `json:"context"`
	Mergeable  text `json:"mergeable"`
	MergeState text `json:"mergeStateStatus"`
	Review     text `json:"reviewDecision"`
	OID        text `json:"headRefOid"`
	Head       text `json:"headRefName"`
	Base       text `json:"baseRefName"`
	State      text `json:"state"`
	MergedAt   text `json:"mergedAt"`
	Draft      bool `json:"isDraft"`
}

func parsePR(v raw, p pr) (facts, error) {
	r := reader{}
	o := r.obj(v, "pull request")
	f := facts{Context: p, Draft: r.boolean(o["isDraft"], "pull request.isDraft")}
	f.Mergeable = r.enum(o["mergeable"], "pull request.mergeable", false, "MERGEABLE", "CONFLICTING", "UNKNOWN")
	f.MergeState = r.enum(o["mergeStateStatus"], "pull request.mergeStateStatus", false, "BEHIND", "BLOCKED", "CLEAN", "CONFLICTING", "DIRTY", "DRAFT", "HAS_HOOKS", "UNKNOWN", "UNSTABLE")
	if string(o["reviewDecision"]) != `""` {
		f.Review = r.enum(o["reviewDecision"], "pull request.reviewDecision", true, "APPROVED", "CHANGES_REQUESTED", "REVIEW_REQUIRED")
	}
	f.OID = r.str(o["headRefOid"], "pull request.headRefOid", true)
	f.Head = r.str(o["headRefName"], "pull request.headRefName", false)
	f.Base = r.str(o["baseRefName"], "pull request.baseRefName", false)
	f.State = r.enum(o["state"], "pull request.state", false, "OPEN", "CLOSED", "MERGED")
	f.MergedAt = r.str(o["mergedAt"], "pull request.mergedAt", true)
	return f, r.err
}

type assessment struct {
	Kind       string `json:"kind"`
	Basis      string `json:"basis,omitempty"`
	MergeState text   `json:"mergeStateStatus"`
	HeadState  text   `json:"headRollupState"`
}

func assess(merge, head text) *assessment {
	a := assessment{"allowed", "merge-state", merge, head}
	if merge.String() == "BLOCKED" {
		if head.String() == "FAILURE" || head.String() == "ERROR" {
			a.Kind = "refused"
			a.Basis = ""
		} else {
			a.Basis = "rollup"
		}
	}
	return &a
}

type ci struct {
	Source   string      `json:"source"`
	All      []check     `json:"all"`
	Previous bool        `json:"hadPreviousPassingCi"`
	Kind     string      `json:"kind"`
	Failed   []check     `json:"failed"`
	Pending  []check     `json:"pending"`
	GitHub   *assessment `json:"github,omitempty"`
}
type openSnapshot struct {
	Threads    []unresolved `json:"threads"`
	CI         ci           `json:"ci"`
	Automation bool         `json:"reviewAutomationRunning"`
}
type snapshot struct {
	Kind    string `json:"kind"`
	Context pr     `json:"context"`
	Facts   facts  `json:"facts"`
	*openSnapshot
}

func (run runner) history(f facts) (head text, previous bool, err error) {
	v, err := run.graphql(historyQuery, f.Context, "")
	if err != nil {
		return "", false, err
	}
	r := reader{}
	found := false
	for i, node := range r.commits(v) {
		prefix := fmt.Sprintf("commits[%d]", i)
		obj := r.obj(r.at(node, "commit"), prefix+".commit")
		oid := r.str(obj["oid"], prefix+".oid", false)
		var state text
		if v := obj["statusCheckRollup"]; string(v) != "null" {
			state = r.enum(r.at(v, "state"), prefix+".statusCheckRollup.state", true, "ERROR", "EXPECTED", "FAILURE", "PENDING", "SUCCESS")
		}
		if f.OID != "" && f.OID.String() == oid.String() {
			if !found {
				head = state
				found = true
			}
		} else if state.String() == "SUCCESS" {
			previous = true
		}
	}
	return head, previous, r.err
}
func (run runner) snapshot(p pr, includePendingHistory bool) (snapshot, error) {
	row := snapshot{Context: p}
	v, err := run.read("gh", "pr", "view", p.number(), "--repo", p.repo(), "--json", "mergeable,mergeStateStatus,reviewDecision,headRefOid,headRefName,baseRefName,state,mergedAt,isDraft")
	if err != nil {
		return row, err
	}
	f, err := parsePR(v, p)
	if err != nil {
		return row, err
	}
	row.Facts = f
	switch {
	case f.State.String() == "MERGED" || f.MergedAt != "":
		row.Kind = "merged"
		return row, nil
	case f.State.String() == "CLOSED":
		row.Kind = "closed"
		return row, nil
	}
	row.Kind = "open"
	threads, err := run.threads(p)
	if err != nil {
		return row, err
	}
	source, checks, err := run.checks(p)
	if err != nil {
		return row, err
	}
	row.openSnapshot = &openSnapshot{Threads: threads, CI: ci{Source: source, All: checks, Failed: []check{}, Pending: []check{}}}
	c := &row.CI
	for _, ch := range checks {
		switch ch.Kind {
		case "failed":
			c.Failed = append(c.Failed, ch)
		case "pending":
			c.Pending = append(c.Pending, ch)
			if containsAny(strings.ToLower(ch.Name.String()), "bugbot", "security review", "review automation") {
				row.Automation = true
			}
		}
	}
	if len(c.Failed) == 0 && len(c.Pending) > 0 && !includePendingHistory {
		c.Kind = "ci-pending"
		return row, nil
	}
	head, prev, err := run.history(f)
	if err != nil {
		return row, err
	}
	c.Previous = prev
	c.GitHub = assess(f.MergeState, head)
	switch {
	case len(c.Failed) > 0:
		c.Kind = "ci-failing"
	case c.GitHub.Kind == "refused":
		c.Kind = "ci-github-rejected"
	case len(c.Pending) > 0:
		c.Kind = "ci-pending"
		c.GitHub = nil
	default:
		c.Kind = "ci-clean"
	}
	return row, nil
}
