package orch

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

const safeInteger = 9007199254740991

func parseJSON(raw string) (any, bool) {
	if !json.Valid([]byte(raw)) {
		return nil, false
	}
	d := json.NewDecoder(strings.NewReader(raw))
	d.UseNumber()
	var v any
	err := d.Decode(&v)
	return v, err == nil
}
func integer(v any) (int64, bool) {
	n, ok := v.(json.Number)
	if !ok {
		return 0, false
	}
	f, err := n.Float64()
	if err != nil || f < -safeInteger || f > safeInteger || float64(int64(f)) != f {
		return 0, false
	}
	return int64(f), true
}

type prRow struct {
	PR       int64        `json:"pr"`
	Branch   frontierText `json:"branches"`
	SHA      frontierText `json:"sha"`
	State    string       `json:"state"`
	readBack bool
}

func (r prRow) MarshalJSON() ([]byte, error) {
	// The historical reader reconstructs rows in a different member order
	// than the frontier writer. Both orders are visible in --json.
	if r.readBack {
		v := struct {
			Branch frontierText `json:"branches"`
			SHA    frontierText `json:"sha"`
			State  string       `json:"state"`
			PR     int64        `json:"pr"`
		}{r.Branch, r.SHA, r.State, r.PR}
		text, err := encode(v, false)
		return []byte(text), err
	}
	type plain prRow
	text, err := encode(plain(r), false)
	return []byte(text), err
}

type frontier struct {
	Generation int64   `json:"generation"`
	PRs        []prRow `json:"prs"`
	Lowest     *int64  `json:"lowestUnmerged"`
}

func (f frontier) lowest() string {
	if f.Lowest == nil {
		return "none"
	}
	return strconv.FormatInt(*f.Lowest, 10)
}
func (f frontier) compact() string {
	parts := []string{}
	for _, r := range f.PRs {
		parts = append(parts, fmt.Sprintf("%s#%d@%s:%s", r.Branch.text, r.PR, r.SHA.text, r.State))
	}
	if len(parts) == 0 {
		parts = append(parts, "none")
	}
	return fmt.Sprintf("generation=%d prs=%s lowest-unmerged=%s", f.Generation, strings.Join(parts, ","), f.lowest())
}
func (s *store) readFrontier() (frontier, error) {
	f := frontier{PRs: []prRow{}}
	text, err := s.read("frontier.json")
	if err != nil {
		return f, err
	}
	if !json.Valid([]byte(text)) {
		return f, errors.New("frontier.json is not valid JSON")
	}
	var m map[string]json.RawMessage
	if json.Unmarshal([]byte(text), &m) != nil || m == nil {
		return f, errors.New("frontier.json must contain an object")
	}
	if len(m) == 0 {
		return f, nil
	}
	rawInt := func(raw json.RawMessage) (int64, bool) { return integer(json.Number(raw)) }
	gen, okGen := rawInt(m["generation"])
	var prs []json.RawMessage
	okPRs := json.Unmarshal(m["prs"], &prs) == nil && prs != nil
	low, okLow := m["lowestUnmerged"]
	if okLow && string(low) != "null" {
		var n int64
		n, okLow = rawInt(low)
		f.Lowest = &n
	}
	if !okGen || gen < 0 || !okPRs || !okLow {
		return f, errors.New("frontier.json has an invalid shape")
	}
	f.Generation = gen
	for _, item := range prs {
		var r map[string]json.RawMessage
		if json.Unmarshal(item, &r) != nil {
			return f, errors.New("frontier.json has an invalid PR row")
		}
		n, okN := rawInt(r["pr"])
		branch, okBranch := storedText(r["branches"])
		sha, okSHA := storedText(r["sha"])
		var state string
		if !okN || n < 1 || !okBranch || branch.text == "" || !okSHA || json.Unmarshal(r["state"], &state) != nil || !(state == "OPEN" || state == "MERGED" || state == "CLOSED") {
			return f, errors.New("frontier.json has an invalid PR row")
		}
		f.PRs = append(f.PRs, prRow{n, branch, sha, state, true})
	}
	return f, nil
}

func tool(repo, command string, args ...string) (string, error) {
	cmd := exec.Command(command, args...)
	cmd.Dir = repo
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	var failure *exec.ExitError
	if errors.As(err, &failure) {
		detail := strings.TrimSpace(decodeText(stderr.Bytes()))
		if detail == "" {
			quoted := make([]string, 0, len(args)+1)
			for _, arg := range append([]string{command}, args...) {
				quoted = append(quoted, pyRepr(arg))
			}
			detail = fmt.Sprintf("Command '[%s]' returned non-zero exit status %d.", strings.Join(quoted, ", "), failure.ExitCode())
		}
		return "", &toolFailure{fmt.Sprintf("%s %s failed: %s", command, strings.Join(args, " "), detail)}
	}
	return decodeText(out), err
}

type toolFailure struct{ message string }

func (e *toolFailure) Error() string { return e.message }

type pr struct {
	n                   int64
	branch, base, state string
}

func pullRequests(repo, forge, filter, branch string) ([]pr, error) {
	state, head, base := "state", "headRefName", "baseRefName"
	states := map[string]string{"OPEN": "OPEN", "MERGED": "MERGED", "CLOSED": "CLOSED"}
	if forge == "origin" {
		state, head, base = "status", "headRef", "baseRef"
		states = map[string]string{"open": "OPEN", "draft": "OPEN", "merged": "MERGED", "closed": "CLOSED"}
	}
	raw, err := tool(repo, forge, "pr", "list", filter, branch, "--state", "all", "--json", strings.Join([]string{"number", state, head, base}, ","))
	if err != nil {
		return nil, err
	}
	prefix := forge + " pr list " + filter + " " + branch + " output "
	v, ok := parseJSON(raw)
	if !ok {
		return nil, errors.New(prefix + "is not valid JSON")
	}
	list, ok := v.([]any)
	if !ok {
		return nil, errors.New(prefix + "is not a JSON array")
	}
	result := make([]pr, 0, len(list))
	for _, item := range list {
		r, _ := item.(map[string]any)
		n, ok := integer(r["number"])
		h, _ := r[head].(string)
		b, _ := r[base].(string)
		s, _ := r[state].(string)
		if !ok || n <= 0 || h == "" || b == "" || states[s] == "" {
			return nil, errors.New(prefix + "has an invalid PR row")
		}
		result = append(result, pr{n, h, b, states[s]})
	}
	return result, nil
}
func branchPR(repo, forge, branch string) (pr, error) {
	rs, err := pullRequests(repo, forge, "--head", branch)
	if err != nil {
		return pr{}, err
	}
	switch len(rs) {
	case 0:
		return pr{}, fmt.Errorf("branch %s has no pull request; open one with %s pr create, or resolve the frontier from a branch whose chain is fully submitted", branch, forge)
	case 1:
		return rs[0], nil
	default:
		names := make([]string, len(rs))
		for i, r := range rs {
			names[i] = fmt.Sprintf("#%d", r.n)
		}
		return pr{}, fmt.Errorf("branch %s has multiple pull requests (%s); close the stale ones first", branch, strings.Join(names, ", "))
	}
}

var shaPattern = regexp.MustCompile(`^[0-9a-fA-F]{40,64}$`)

func resolveFrontier(repo, forge string) ([]prRow, error) {
	ref, err := tool(repo, "git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
	trunk := strings.TrimPrefix(trim(ref), "origin/")
	if err != nil {
		var failure *toolFailure
		if !errors.As(err, &failure) {
			return nil, err
		}
		trunk = "main"
	}
	ref, err = tool(repo, "git", "symbolic-ref", "--short", "HEAD")
	if err != nil {
		return nil, err
	}
	current := trim(ref)
	if current == trunk {
		return []prRow{}, nil
	}
	seen := map[string]bool{}
	chain := []pr{}
	for b := current; b != trunk; {
		if seen[b] {
			return nil, fmt.Errorf("pull request base chain loops at branch %s", b)
		}
		seen[b] = true
		r, err := branchPR(repo, forge, b)
		if err != nil {
			return nil, err
		}
		chain = append(chain, r)
		b = r.base
	}
	slices.Reverse(chain)
	for tip := current; ; {
		rs, err := pullRequests(repo, forge, "--base", tip)
		if err != nil {
			return nil, err
		}
		rs = slices.DeleteFunc(rs, func(r pr) bool { return r.state != "OPEN" })
		if len(rs) == 0 {
			break
		}
		if len(rs) > 1 {
			names := make([]string, len(rs))
			for i, r := range rs {
				names[i] = r.branch
			}
			return nil, fmt.Errorf("stack is not linear: branches %s all target %s", strings.Join(names, ", "), tip)
		}
		next := rs[0]
		tip = next.branch
		if seen[tip] {
			return nil, fmt.Errorf("pull request base chain loops at branch %s", tip)
		}
		seen[tip] = true
		chain = append(chain, next)
	}
	ids := map[int64]bool{}
	for _, r := range chain {
		if ids[r.n] {
			return nil, errors.New("pull request base chain contains duplicate pull requests")
		}
		ids[r.n] = true
	}
	rows := make([]prRow, 0, len(chain))
	for _, r := range chain {
		raw, err := tool(repo, "git", "rev-parse", r.branch)
		if err != nil {
			return nil, err
		}
		sha := trim(raw)
		if !shaPattern.MatchString(sha) {
			return nil, fmt.Errorf("git rev-parse %s returned an invalid SHA", r.branch)
		}
		rows = append(rows, prRow{r.n, frontierText{text: r.branch}, frontierText{text: sha}, r.state, false})
	}
	return rows, nil
}
func validatePin(rows []prRow, pins []string) error {
	actual := make([]string, len(rows))
	for i, r := range rows {
		actual[i] = strconv.FormatInt(r.PR, 10)
	}
	if slices.Equal(actual, pins) {
		return nil
	}
	var diff []string
	for _, side := range []struct {
		a, b  []string
		label string
	}{{pins, actual, "missing from resolved chain: "}, {actual, pins, "extra in resolved chain: "}} {
		var missing []string
		for _, p := range side.a {
			if !slices.Contains(side.b, p) {
				missing = append(missing, p)
			}
		}
		if len(missing) > 0 {
			diff = append(diff, side.label+strings.Join(missing, ","))
		}
	}
	if len(diff) == 0 {
		diff = append(diff, "order differs: expected "+strings.Join(pins, ",")+"; resolved "+strings.Join(actual, ","))
	}
	return errors.New("frontier pin mismatch: " + strings.Join(diff, "; "))
}
func (s *store) frontier(action string, a values) (result, error) {
	var pins []string
	if action == "set" {
		if err := a.clean(true, "repo"); err != nil {
			return result{}, err
		}
		if v, ok := a["prs"]; ok {
			pins = strings.Split(v, ",")
			seen := map[string]bool{}
			for _, p := range pins {
				if seen[p] {
					return result{}, errors.New("--prs must not contain duplicates")
				}
				seen[p] = true
			}
		}
	}
	f, err := s.readFrontier()
	if err != nil {
		return result{}, err
	}
	if action == "set" {
		repo, err := filepath.Abs(a["repo"])
		if err != nil {
			return result{}, err
		}
		rs, err := resolveFrontier(repo, a["forge"])
		if err != nil {
			return result{}, err
		}
		if pins != nil {
			if err := validatePin(rs, pins); err != nil {
				return result{}, err
			}
		}
		f = frontier{Generation: f.Generation + 1, PRs: rs}
		for i := range rs {
			if rs[i].State == "OPEN" {
				f.Lowest = &rs[i].PR
				break
			}
		}
		text, err := encode(f, true)
		if err != nil {
			return result{}, err
		}
		if err := s.write("frontier.json", text+"\n"); err != nil {
			return result{}, err
		}
	}
	return result{f, f.compact()}, nil
}
