package watchpr

import (
	"fmt"
	"strings"
)

type check struct {
	Name        text   `json:"name"`
	Description text   `json:"description"`
	Link        text   `json:"link"`
	Workflow    text   `json:"workflow"`
	Kind        string `json:"kind"`
	State       string `json:"reportedState"`
}

func (r *reader) checkDetails(obj map[string]raw, key string) check {
	empty := quoted("")
	return check{Name: r.str(obj[key], key, false), Description: optional(obj["description"], empty),
		Link: optional(obj["link"], optional(obj["detailsUrl"], empty)), Workflow: optional(obj["workflow"], empty)}
}
func (c *check) gateOr(kind string) {
	c.Kind = kind
	if c.Name.String() == "Code Review Gate" {
		c.Kind = "code-review-gate"
	}
}
func (r *reader) fastCheck(v raw) check {
	obj := r.obj(v, "check")
	c := r.checkDetails(obj, "name")
	c.State = strings.ToUpper(r.str(obj["state"], "check.state", false).String())
	bucket := r.str(obj["bucket"], "check.bucket", false).String()
	switch {
	case c.State == "ACTION_REQUIRED":
		c.gateOr("failed")
	case bucket == "fail" || c.State == "FAILURE" || c.State == "ERROR":
		c.Kind = "failed"
	case bucket == "pending":
		c.gateOr("pending")
	case bucket == "pass":
		c.Kind = "passed"
	case bucket == "skipping":
		c.Kind = "skipped"
	default:
		c.Kind = "failed"
	}
	return c
}
func (r *reader) rollupNode(v raw) *check {
	obj := r.obj(v, "rollup node")
	t := optional(obj["__typename"], "").String()
	var c check
	switch t {
	case "CheckRun":
		c = r.checkDetails(obj, "name")
		c.State = strings.ToUpper(optional(obj["conclusion"], "").String())
		switch {
		case strings.ToUpper(optional(obj["status"], "").String()) != "COMPLETED":
			c.State = "PENDING"
			c.gateOr("pending")
		case c.State == "SUCCESS":
			c.Kind = "passed"
		case c.State == "NEUTRAL" || c.State == "SKIPPED":
			c.Kind = "skipped"
		case c.State == "ACTION_REQUIRED":
			c.gateOr("failed")
		default:
			c.Kind = "failed"
			c.State = "FAILURE"
		}
	case "StatusContext":
		c = r.checkDetails(obj, "context")
		c.State = strings.ToUpper(optional(obj["state"], "").String())
		switch c.State {
		case "PENDING", "EXPECTED":
			c.State = "PENDING"
			c.gateOr("pending")
		case "SUCCESS":
			c.Kind = "passed"
		default:
			c.Kind = "failed"
			if c.State == "" {
				c.State = "FAILURE"
			}
		}
	default:
		return nil
	}
	c.Link = optional(obj["targetUrl"], c.Link)
	return &c
}
func (r *reader) commits(v raw) []raw {
	return r.list(r.at(v, "data", "repository", "pullRequest", "commits", "nodes"), "commits.nodes")
}
func (run runner) checks(p pr) (string, []check, error) {
	out, err := run("gh", "pr", "checks", p.number(), "--repo", p.repo(), "--json", "name,state,description,link,workflow,bucket")
	if err != nil {
		return "", nil, err
	}
	directEmpty := false
	if out.code == 0 || out.code == 1 || out.code == 8 {
		if v, err := parseJSON(out.stdout, "gh pr checks"); err == nil {
			r := reader{}
			var fast []check
			for _, node := range r.list(v, "checks") {
				fast = append(fast, r.fastCheck(node))
			}
			if r.err == nil {
				if len(fast) > 0 {
					return "gh-pr-checks", fast, nil
				}
				directEmpty = true
			}
		}
	}
	var checks []check
	for after := ""; ; {
		v, err := run.graphql(checkRollupQuery, p, after)
		if err != nil {
			return "", nil, err
		}
		r := reader{}
		commits := r.commits(v)
		after = ""
		if len(commits) > 0 {
			last := r.at(commits[len(commits)-1], "commit")
			commit := r.obj(last, "commit")
			if string(commit["statusCheckRollup"]) != "null" {
				contexts := r.obj(r.at(last, "statusCheckRollup", "contexts"), "contexts")
				for _, node := range r.list(contexts["nodes"], "contexts.nodes") {
					if c := r.rollupNode(node); c != nil {
						checks = append(checks, *c)
					}
				}
				after = r.cursor(contexts, "contexts").String()
			}
		}
		if r.err != nil {
			return "", nil, r.err
		}
		if after == "" {
			break
		}
	}
	if len(checks) > 0 {
		return "graphql-rollup", checks, nil
	}
	msg := quoted("could not read PR checks: fast path and GraphQL rollup were empty")
	if !directEmpty {
		msg = quoted(fmt.Sprintf("could not read PR checks: fast path exit=%d; GraphQL rollup was empty", out.code))
		if s := firstLine(strings.Trim(out.stderr, jsSpace), 240); s.String() != "" {
			msg = msg[:len(msg)-1] + "; " + s[1:]
		}
	}
	return "", nil, &failure{Kind: "checks-unavailable", Retryable: true, Detail: msg}
}
