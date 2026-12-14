package watchpr

import (
	"fmt"
	"strings"
)

func plural(n int, noun string) string {
	if n == 1 {
		return noun
	}
	return noun + "s"
}
func ciCell(s snapshot) string {
	if s.Kind != "open" {
		return "—"
	}
	c := s.CI
	was := ""
	if c.Previous {
		was = ", was ✅"
	}
	switch c.Kind {
	case "ci-clean":
		return "✅"
	case "ci-pending":
		return fmt.Sprintf("⏳ %d pending%s", len(c.Pending), was)
	case "ci-failing":
		pending := ""
		if len(c.Pending) > 0 {
			pending = fmt.Sprintf(", %d pending", len(c.Pending))
		}
		return fmt.Sprintf("❌ %d failed%s%s", len(c.Failed), pending, was)
	default:
		return "❌ GitHub reports failing checks" + was
	}
}
func reviewCell(s snapshot) string {
	if s.Kind != "open" {
		return "—"
	}
	if s.Automation {
		if len(s.Threads) > 0 {
			return fmt.Sprintf("🤖 running, %d open", len(s.Threads))
		}
		return "🤖 running"
	}
	if len(s.Threads) > 0 {
		return fmt.Sprintf("📝 %d open", len(s.Threads))
	}
	return "✅"
}
func mergeCell(s snapshot) string {
	switch {
	case s.Kind == "merged":
		return "✅ merged"
	case s.Kind == "closed":
		return "❌ closed"
	case s.Facts.Draft:
		return "⏸ draft"
	case s.Facts.Review.String() == "CHANGES_REQUESTED":
		return "⚠️ changes requested"
	case s.conflicts():
		return "⚠️ conflict"
	default:
		return "✅"
	}
}
func table(rows []snapshot) string {
	var s strings.Builder
	s.WriteString("| PR | CI | Review | Merge |\n| --- | --- | --- | --- |\n")
	for _, row := range rows {
		fmt.Fprintf(&s, "| [#%s](%s) | %s | %s | %s |\n", row.Context.number(), row.Context.url(), ciCell(row), reviewCell(row), mergeCell(row))
	}
	return s.String()
}
func show(s text, null string) string {
	if s == "" {
		return null
	}
	return s.String()
}
func prettyBlocker(b *blocker) string {
	var s strings.Builder
	fmt.Fprintf(&s, "BLOCKER: %s\n", b.Kind)
	switch b.Kind {
	case "status-query":
		fmt.Fprintf(&s, "failures=%d\ndetail=%s\naction=verify current PR context, GitHub authentication, and API availability, then rearm\n", b.Failures, b.Failure.Detail)
	case "merge-conflicts":
		fmt.Fprintf(&s, "pr=%s\nmergeable=%s\nmergeStateStatus=%s\naction=resolve merge conflicts before waiting for CI\n", b.PR.number(), b.Facts.Mergeable, b.Facts.MergeState)
	case "review-threads":
		fmt.Fprintf(&s, "pr=%s\nunresolved=%d\n", b.PR.number(), len(b.Threads))
		for _, t := range b.Threads {
			c := t.Comment
			if c == nil {
				c = &comment{}
			}
			line := "None"
			if c.Line != nil {
				line = numberText(*c.Line)
			}
			fmt.Fprintf(&s, "%s %s %s %s isBugBot=%t bugbotReviewPasses=%d %s\n", t.ID, show(c.Path, "None"), line, show(c.Author, "None"), t.Bugbot, t.Passes, firstLine(c.Body.String(), 180))
		}
	case "failing-checks":
		fmt.Fprintf(&s, "pr=%s\nfailed=%d\n", b.PR.number(), len(b.CI.Failed))
		for _, c := range b.CI.Failed {
			fmt.Fprintf(&s, "%s %s %s %s\n", c.Name, c.State, c.Description, c.Link)
		}
		if b.CI.Kind == "ci-github-rejected" {
			fmt.Fprintf(&s, "mergeStateStatus=%s\nheadRollupState=%s\n", b.CI.GitHub.MergeState, b.CI.GitHub.HeadState)
		}
	case "merge-gate":
		action := map[string]string{
			"closed-without-merge": "restore or remove the closed PR from the queued stack",
			"draft-pr":             "mark the PR ready for review before waiting for the merge queue",
			"changes-requested":    "resolve the changes-requested review before waiting for the merge queue",
		}[b.Reason]
		return fmt.Sprintf("BLOCKER: %s\npr=%s\naction=%s\n", b.Reason, b.PR.number(), action)
	}
	return s.String()
}
func pretty(e event) string {
	switch e.Kind {
	case "QUEUE":
		names := make([]string, len(e.Queue))
		for i, p := range e.Queue {
			names[i] = "#" + p.number()
		}
		return fmt.Sprintf("QUEUE: captured %d %s bottom-to-top: %s\n", len(names), plural(len(names), "PR"), strings.Join(names, ","))
	case "STATUS":
		return table(e.Rows)
	case "WAITING":
		r := e.Reason.(reason)
		if r.Kind == "pending-checks" {
			return fmt.Sprintf("WAITING: frontier=#%s; %d %s pending\n", e.Frontier.number(), len(r.Pending), plural(len(r.Pending), "check"))
		}
		return fmt.Sprintf("WAITING: frontier=#%s is blocker-free; waiting for merge queue (%d %s unmerged)\n", e.Frontier.number(), r.Count, plural(r.Count, "PR"))
	case "ADVANCE":
		return fmt.Sprintf("ADVANCE: merged #%s; next=#%s; remaining=%d\n", e.Merged.(pr).number(), e.Frontier.number(), e.Remaining)
	case "RETRY":
		return fmt.Sprintf("RETRY: GitHub status query failed; retrying in %ss\ndetail=%s\n", numberText(e.RetryIn), e.Failure.Detail)
	case "BLOCKER":
		return prettyBlocker(e.Blocker)
	case "READY":
		s := "READY: no merge conflicts, no unresolved review threads, no failing or pending checks"
		if p := e.Scope.PR; p != nil && p.Proof != nil {
			proof := p.Proof
			draft := proof.Gate.Draft == "draft-allowed"
			s += fmt.Sprintf("\nmergeStateStatus=%s\nreviewDecision=%s\nisDraft=%t", proof.CI.GitHub.MergeState, show(proof.Gate.Review, "null"), draft)
			if draft {
				s += "\nnote=draft allowed (--allow-draft); leave draft — do not mark ready"
			}
		}
		return s + "\n"
	case "COMPLETE":
		return fmt.Sprintf("COMPLETE: queued stack merged (%d %s)\n", len(e.Queue), plural(len(e.Queue), "PR"))
	case "TIMEOUT":
		r := e.Reason.(reason)
		switch r.Kind {
		case "pending-checks":
			return "TIMEOUT: checks still pending\n"
		case "status-unavailable":
			return "TIMEOUT: GitHub status remained unavailable\n"
		default:
			return fmt.Sprintf("TIMEOUT: queued stack still has %d %s unmerged; frontier=#%s\n", r.Count, plural(r.Count, "PR"), r.Frontier.number())
		}
	default:
		panic("unclassified event: " + e.Kind)
	}
}
