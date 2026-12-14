package publish

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"os/exec"
	"slices"
	"strconv"
	"strings"
	"time"
)

type publisher struct{ stdin io.Reader }

func onExit(err error, f *failure) error {
	var exit *exec.ExitError
	if errors.As(err, &exit) {
		return f
	}
	return err
}

func (p publisher) run(name string, args ...string) (string, error) {
	cmd := exec.Command(name, args...)
	cmd.Stdin = p.stdin
	var stdout, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	err := cmd.Run()
	out := strings.TrimSpace(stdout.String())
	if err != nil {
		if stderr.Len() != 0 {
			out = strings.TrimSpace(stderr.String())
		}
		return out, fmt.Errorf("%s %s: %w: %s", name, args[0], err, out)
	}
	return out, nil
}

func (p publisher) preflight(base, body, remote string) (branch, head string, dirty bool, err error) {
	inside, err := p.run("git", "rev-parse", "--is-inside-work-tree")
	var exit *exec.ExitError
	if err != nil && !errors.As(err, &exit) {
		return "", "", false, err
	}
	if inside != "true" || err != nil {
		return "", "", false, &failure{Code: "not_a_repo", Message: "The current directory is not inside a git repository."}
	}
	branch, err = p.run("git", "branch", "--show-current")
	if err != nil {
		return "", "", false, err
	}
	if branch == "" {
		return "", "", false, &failure{Code: "detached_head", Message: "HEAD is detached.", Repair: "Create or switch to a feature branch first."}
	}
	if branch == base {
		return "", "", false, &failure{Code: "on_base_branch", Message: fmt.Sprintf("The current branch is the base branch '%s'.", base), Repair: "Create a feature branch for the change, commit there, and publish again."}
	}
	remotes, err := p.run("git", "remote")
	if err != nil {
		return "", "", false, err
	}
	if remote == "" || !slices.Contains(strings.Split(remotes, "\n"), remote) {
		return "", "", false, &failure{Code: "unknown_remote", Message: fmt.Sprintf("Git remote '%s' does not exist.", remote)}
	}
	info, err := os.Stat(body)
	if err != nil || !info.Mode().IsRegular() {
		return "", "", false, &failure{Code: "missing_body", Message: fmt.Sprintf("Pull request body file not found: %s.", body)}
	}
	file, err := os.Open(body)
	if err != nil {
		return "", "", false, &failure{Code: "missing_body", Message: fmt.Sprintf("Cannot read pull request body file: %s.", body)}
	}
	if err := file.Close(); err != nil {
		return "", "", false, err
	}
	var baseRef string
	for _, ref := range []string{"refs/remotes/" + remote + "/" + base, "refs/heads/" + base} {
		if _, err := p.run("git", "rev-parse", "--verify", "--quiet", ref); err == nil {
			baseRef = ref
			break
		} else if !errors.As(err, &exit) || exit.ExitCode() != 1 {
			return "", "", false, err
		}
	}
	if baseRef == "" {
		return "", "", false, &failure{Code: "unknown_base", Message: fmt.Sprintf("Base branch '%s' was not found locally or on '%s'.", base, remote)}
	}
	ahead, err := p.run("git", "rev-list", "--count", baseRef+"..HEAD")
	if err != nil {
		return "", "", false, err
	}
	if ahead == "0" {
		return "", "", false, &failure{Code: "nothing_to_publish", Message: fmt.Sprintf("'%s' has no commits ahead of '%s'.", branch, base), Repair: "Commit the verified change first."}
	}
	status, err := p.run("git", "status", "--porcelain", "--untracked-files=no")
	if err != nil {
		return "", "", false, err
	}
	if _, err := exec.LookPath("gh"); err != nil {
		return "", "", false, &failure{Code: "gh_missing", Message: "The GitHub CLI (gh) is not installed.", Repair: "Install gh and authenticate."}
	}
	if _, err := p.run("gh", "auth", "status"); err != nil {
		return "", "", false, onExit(err, &failure{Code: "gh_unauthenticated", Message: "gh is not authenticated.", Repair: "Run `gh auth login`, then publish again."})
	}
	head, err = p.run("git", "rev-parse", "HEAD")
	return branch, head, status != "", err
}

func (p publisher) ghRead(args ...string) (string, error) {
	out, err := p.run("gh", args...)
	if err != nil {
		return "", onExit(err, &failure{Code: "gh_failed", Message: fmt.Sprintf("`gh %s %s` failed: %s", args[0], args[1], out), Repair: "Check the gh error above, then publish again."})
	}
	return out, nil
}

func (p publisher) findOpenPR(branch string) (string, error) {
	args := []string{"pr", "list", "--head", branch, "--state", "open", "--json", "number,url,isDraft,baseRefName,isCrossRepository"}
	// A full result can hide another same-name PR behind 30 forks (gh's default limit).
	for limit := 30; ; limit *= 2 {
		query := args
		if limit > 30 {
			query = append(query, "--limit", strconv.Itoa(limit))
		}
		out, err := p.ghRead(query...)
		if err != nil {
			return "", err
		}
		ref, count, err := qualifyingPR(out, branch)
		if err != nil || count < limit {
			return ref, err
		}
	}
}

func qualifyingPR(out, branch string) (string, int, error) {
	var prs []struct {
		Number            int   `json:"number"`
		IsCrossRepository *bool `json:"isCrossRepository"`
	}
	if err := json.Unmarshal([]byte(out), &prs); err != nil {
		return "", 0, fmt.Errorf("decode gh pr list: %w", err)
	}
	if prs == nil {
		return "", 0, errors.New("gh pr list did not return an array")
	}
	ref := ""
	for _, pr := range prs {
		if pr.IsCrossRepository == nil || pr.Number <= 0 {
			return "", 0, errors.New("gh pr list returned a pull request without repository identity or number")
		}
		if *pr.IsCrossRepository {
			continue
		}
		if ref != "" {
			return "", 0, &failure{Code: "ambiguous_pr", Message: fmt.Sprintf("Several open pull requests use '%s' as head.", branch), Repair: "Ask the user which one to use."}
		}
		ref = strconv.Itoa(pr.Number)
	}
	return ref, len(prs), nil
}

func prNumber(text string) string {
	for _, token := range slices.Backward(strings.Fields(text)) {
		if !strings.Contains(token, "/pull/") {
			continue
		}
		token = strings.TrimRight(token, "/")
		n := token[strings.LastIndexByte(token, '/')+1:]
		if n != "" && strings.Trim(n, "0123456789") == "" {
			return n
		}
	}
	return ""
}

type prView struct {
	Number int    `json:"number"`
	URL    string `json:"url"`
	Draft  *bool  `json:"isDraft"`
	Head   string `json:"headRefOid"`
	Base   string `json:"baseRefName"`
	State  string `json:"state"`
}

func envOr(key, fallback string) string {
	if v, ok := os.LookupEnv(key); ok {
		return strings.TrimSpace(v)
	}
	return fallback
}

func (p publisher) verify(ref, head string, created bool) (prView, error) {
	var view prView
	attempts, err := strconv.Atoi(envOr("NSTACK_PUBLISH_ATTEMPTS", "5"))
	if err != nil {
		return view, fmt.Errorf("NSTACK_PUBLISH_ATTEMPTS: %w", err)
	}
	delay, err := strconv.ParseFloat(envOr("NSTACK_PUBLISH_RETRY_DELAY", "2"), 64)
	if err != nil {
		return view, fmt.Errorf("NSTACK_PUBLISH_RETRY_DELAY: %w", err)
	}
	raw := "{}"
	for i := range attempts {
		raw, err = p.ghRead("pr", "view", ref, "--json", "number,url,isDraft,headRefOid,baseRefName,state")
		if err != nil {
			return view, err
		}
		view = prView{}
		if !strings.HasPrefix(raw, "{") {
			return view, errors.New("gh pr view did not return an object")
		}
		if err := json.Unmarshal([]byte(raw), &view); err != nil {
			return view, fmt.Errorf("decode gh pr view: %w", err)
		}
		if view.Head == head {
			break
		}
		if i+1 < attempts {
			if delay < 0 || math.IsNaN(delay) || delay >= float64(math.MaxInt64)/float64(time.Second) {
				return view, errors.New("NSTACK_PUBLISH_RETRY_DELAY is not a valid sleep duration")
			}
			time.Sleep(time.Duration(delay * float64(time.Second)))
		}
	}
	var problems []string
	if view.Head != head {
		got := view.Head
		if got == "" {
			got = "None"
		}
		problems = append(problems, fmt.Sprintf("pull request head %s does not match local HEAD %s", got, head))
	}
	if view.State != "OPEN" {
		state := view.State
		if state == "" {
			state = "None"
		}
		problems = append(problems, "pull request state is "+state)
	}
	if created && (view.Draft == nil || !*view.Draft) {
		problems = append(problems, "pull request is not a draft")
	}
	if len(problems) > 0 {
		return view, &failure{Code: "verification_failed", Message: strings.Join(problems, "; ") + ".", Repair: "Inspect the pull request before reporting it.", PR: json.RawMessage(raw)}
	}
	if strconv.Itoa(view.Number) != ref || view.URL == "" || view.Base == "" || view.Draft == nil {
		return view, errors.New("gh pr view did not identify the requested pull request, base, URL and draft state")
	}
	return view, nil
}

func (p publisher) publish(base, title, body, remote string) (any, error) {
	branch, head, dirty, err := p.preflight(base, body, remote)
	if err != nil {
		return nil, err
	}
	ref := "refs/heads/" + branch
	if out, err := p.run("git", "push", "--set-upstream", "--no-follow-tags", "--recurse-submodules=no", "--", remote, ref+":"+ref); err != nil {
		return nil, onExit(err, &failure{Code: "push_rejected", Message: "git push failed: " + out, Repair: "Reconcile the branch with its remote without force-pushing, or ask the user how to proceed."})
	}
	pr, err := p.findOpenPR(branch)
	if err != nil {
		return nil, err
	}
	action := "existing"
	if pr == "" {
		action = "created"
		out, err := p.run("gh", "pr", "create", "--draft", "--base", base, "--head", branch, "--title", title, "--body-file", body)
		if err != nil {
			return nil, onExit(err, &failure{Code: "pr_create_failed", Message: "gh pr create failed: " + out, Repair: "The branch is pushed; report the failure and the branch name.", Branch: branch})
		}
		pr = prNumber(out)
		if pr == "" {
			return nil, &failure{Code: "verification_failed", Message: fmt.Sprintf("gh pr create did not report a pull request URL: '%s'.", out), Repair: "Inspect the repository's pull requests before reporting a result.", Branch: branch}
		}
	}
	view, err := p.verify(pr, head, action == "created")
	if err != nil {
		return nil, err
	}
	note := ""
	if action == "existing" {
		note = "An open pull request already existed for this branch; the push updated it instead of creating another."
		if view.Base != base {
			note += fmt.Sprintf(" Its base is '%s', not '%s'.", view.Base, base)
		}
	}
	return struct {
		OK     bool   `json:"ok"`
		Action string `json:"action"`
		URL    string `json:"url"`
		Number int    `json:"number"`
		Draft  bool   `json:"is_draft"`
		Base   string `json:"base"`
		Branch string `json:"branch"`
		Head   string `json:"head_sha"`
		Dirty  bool   `json:"uncommitted_changes_left"`
		Note   string `json:"note,omitempty"`
	}{true, action, view.URL, view.Number, *view.Draft, view.Base, branch, head, dirty, note}, nil
}
