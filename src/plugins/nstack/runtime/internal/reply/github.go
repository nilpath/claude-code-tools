package reply

import (
	"bytes"
	"context"
	"encoding/json"
	"encoding/json/jsontext"
	"errors"
	"os/exec"
	"regexp"
	"strings"
	"syscall"
	"time"
)

type diagnostics struct {
	Returncode int    `json:"returncode"`
	Stdout     string `json:"stdout"`
	Stderr     string `json:"stderr"`
}

func (d diagnostics) redacted(body string) *diagnostics {
	d.Stdout, d.Stderr = redact(d.Stdout, body), redact(d.Stderr, body)
	return &d
}

type failure struct {
	Code    string `json:"code"`
	Message string `json:"message"`
	*diagnostics
	Repair  string `json:"repair,omitempty"`
	outcome outcome
}

func fail(code, message string) *failure {
	return &failure{Code: code, Message: message, outcome: notAttempted}
}

type receipt struct {
	ID      json.Number `json:"id"`
	HTMLURL string      `json:"html_url"`
	User    struct {
		Login string `json:"login"`
	} `json:"user"`
}

// Redact body fields even if a failed or truncated response rewrote the submitted body.
var bodyField = regexp.MustCompile(`("body"\s*:\s*")([^"\\]|\\.)*("|\\?$)`)

func redact(text, body string) string {
	const omitted = "[reply body omitted]"
	text = bodyField.ReplaceAllString(text, `${1}`+omitted+`"`)
	if body == "" || text == "" {
		return text
	}
	_, prose, _ := strings.Cut(body, "\n\n")
	var replacements []string
	add := func(s string) {
		if !nonblank(s) {
			return
		}
		quoted := quote(s)
		content := quoted[1 : len(quoted)-1]
		replacements = append(replacements, s, omitted, content, omitted, asciiJSON(content), omitted)
	}
	add(body)
	add(prose)
	for line := range strings.Lines(prose) {
		add(strings.TrimSpace(line))
	}
	return strings.NewReplacer(replacements...).Replace(text)
}

type response map[string]any

func (v response) text(field string) string {
	s, _ := v[field].(string)
	return s
}

func (t target) api(method, endpoint, body string) (response, *diagnostics, *failure) {
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	return t.request(ctx, method, endpoint, body)
}

func (t target) request(ctx context.Context, method, endpoint, body string) (response, *diagnostics, *failure) {
	args := []string{"api", "--hostname", t.Hostname, "--method", method, endpoint}
	if method == "POST" {
		args = append(args, "--input", "-")
	}
	cmd := exec.CommandContext(ctx, "gh", args...)
	if method == "POST" {
		cmd.Stdin = strings.NewReader(`{"body": ` + quote(body) + `}`)
	}
	var stdout, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	if err := cmd.Start(); err != nil {
		return nil, nil, fail("gh_launch_failed", err.Error())
	}
	state := notAttempted
	if method == "POST" {
		state = uncertain
	}
	err := cmd.Wait()
	status := cmd.ProcessState.ExitCode()
	if ws, ok := cmd.ProcessState.Sys().(syscall.WaitStatus); ok && ws.Signaled() {
		status = -int(ws.Signal())
	}
	diag := &diagnostics{status, stdout.String(), stderr.String()}
	failed := func(code, message string) (response, *diagnostics, *failure) {
		return nil, nil, &failure{Code: code, Message: message, outcome: state, diagnostics: diag.redacted(body)}
	}
	if err != nil {
		if errors.Is(ctx.Err(), context.DeadlineExceeded) {
			return failed("gh_timeout", "gh api timed out.")
		}
		var exit *exec.ExitError
		if errors.As(err, &exit) {
			return failed("gh_failed", "gh api exited unsuccessfully.")
		}
		return failed("gh_io_failed", err.Error())
	}
	data := stdout.Bytes()
	if !jsontext.Value(data).IsValid(jsontext.AllowDuplicateNames(true)) {
		return failed("invalid_response", "gh api did not return valid JSON.")
	}
	var reply response
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	if err := decoder.Decode(&reply); err != nil || reply == nil {
		return failed("invalid_response", "gh api did not return a JSON object.")
	}
	return reply, diag, nil
}

func (t target) post(body string) (*receipt, *failure) {
	pulls := "repos/" + t.Repo + "/pulls/"
	var root response
	if t.Root != "" {
		var err *failure
		root, _, err = t.api("GET", pulls+"comments/"+t.Root.String(), "")
		if err != nil {
			return nil, err
		}
		if root["id"] != t.Root {
			return nil, fail("wrong_comment", "The comment response does not match the requested root ID.")
		}
		if root["in_reply_to_id"] != nil {
			return nil, fail("not_root", "The comment is a reply. Supply the root review-comment database ID.")
		}
	}
	pull, _, err := t.api("GET", pulls+t.PR.String(), "")
	if err != nil {
		return nil, err
	}
	if pull["number"] != t.PR {
		return nil, fail("wrong_pr", "The pull request response does not match the requested PR number.")
	}
	urlField, canonical := "issue_url", pull.text("issue_url")
	endpoint := "repos/" + t.Repo + "/issues/" + t.PR.String() + "/comments"
	badReceipt := "The comment receipt is missing fields or does not match the PR and exact body."
	if t.Root != "" {
		urlField, canonical = "pull_request_url", pull.text("url")
		if !nonblank(canonical) || root.text(urlField) != canonical {
			return nil, fail("wrong_pull_resource", "The root comment does not belong to the canonical requested PR.")
		}
		endpoint = pulls + t.PR.String() + "/comments/" + t.Root.String() + "/replies"
		badReceipt = "The reply receipt is missing fields or does not match the root, PR and exact body."
	} else if !nonblank(canonical) {
		return nil, fail("wrong_pull_resource", "The pull request response lacks a canonical issue URL.")
	}
	reply, diag, err := t.api("POST", endpoint, body)
	if err != nil {
		return nil, err
	}
	id, _ := reply["id"].(json.Number)
	r := receipt{ID: id, HTMLURL: reply.text("html_url")}
	user, _ := reply["user"].(map[string]any)
	r.User.Login = response(user).text("login")
	if !digits.MatchString(id.String()) || id == "0" || !nonblank(r.HTMLURL) || !nonblank(r.User.Login) ||
		reply.text(urlField) != canonical || reply.text("body") != body || (t.Root != "" && reply["in_reply_to_id"] != t.Root) {
		return nil, &failure{Code: "invalid_receipt", Message: badReceipt, outcome: uncertain, diagnostics: diag.redacted(body)}
	}
	return &r, nil
}
