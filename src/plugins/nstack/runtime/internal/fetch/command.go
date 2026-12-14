// Package fetch reads a single file from nstack's rendered tree on main.
package fetch

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/url"
	"os"
	"os/exec"
	"regexp"
	"slices"
	"strings"
	"syscall"
	"time"
)

const usage = "usage: nstack fetch-nstack-trunk [-h] --harness {claude,copilot,codex} [--hostname HOSTNAME] [--ignore-env-token] path"

type options struct {
	harness, hostname, path string
	ignoreToken, help       bool
}

var negativeNumber = regexp.MustCompile(`^-(?:\p{Nd}+|\p{Nd}*\.\p{Nd}+)\n?$`)

func optionWord(s string) bool {
	return len(s) > 1 && s[0] == '-' && !strings.Contains(s, " ") && !negativeNumber.MatchString(s)
}

func parse(args []string) (options, error) {
	opt := options{hostname: "github.com"}
	var paths, extra []string
	for i := 0; i < len(args); i++ {
		arg := args[i]
		if arg == "--" {
			paths = append(paths, args[i+1:]...)
			break
		}
		if !optionWord(arg) {
			paths = append(paths, arg)
			continue
		}
		name, value, attached := strings.Cut(arg, "=")
		if strings.HasPrefix(name, "--") {
			var matches []string
			for _, flag := range []string{"--help", "--harness", "--hostname", "--ignore-env-token"} {
				if strings.HasPrefix(flag, name) {
					matches = append(matches, flag)
				}
			}
			if len(matches) > 1 {
				return opt, fmt.Errorf("ambiguous option: %s could match %s", arg, strings.Join(matches, ", "))
			}
			if len(matches) == 1 {
				name = matches[0]
			}
		}
		switch name {
		case "-h", "--help", "--ignore-env-token":
			if attached {
				return opt, fmt.Errorf("argument %s: ignored explicit argument '%s'", name, value)
			}
			if name != "--ignore-env-token" {
				opt.help = true
				return opt, nil
			}
			opt.ignoreToken = true
		case "--hostname", "--harness":
			if !attached {
				if i+1 == len(args) || optionWord(args[i+1]) {
					return opt, fmt.Errorf("argument %s: expected one argument", name)
				}
				i++
				value = args[i]
			}
			if name == "--hostname" {
				opt.hostname = value
			} else if value == "claude" || value == "copilot" || value == "codex" {
				opt.harness = value
			} else {
				return opt, fmt.Errorf("argument --harness: invalid choice: '%s' (choose from 'claude', 'copilot', 'codex')", value)
			}
		default:
			extra = append(extra, arg)
		}
	}
	var missing []string
	if len(paths) == 0 {
		missing = append(missing, "path")
	}
	if opt.harness == "" {
		missing = append(missing, "--harness")
	}
	if len(missing) != 0 {
		return opt, fmt.Errorf("the following arguments are required: %s", strings.Join(missing, ", "))
	}
	if rest := append(extra, paths[1:]...); len(rest) != 0 {
		return opt, fmt.Errorf("unrecognized arguments: %s", strings.Join(rest, " "))
	}
	opt.path = paths[0]
	return opt, nil
}

func endpoint(harness, path string) (string, bool) {
	path = strings.TrimLeft(path, "/")
	parts := strings.Split(path, "/")
	if path == "" || slices.Contains(parts, "..") {
		return "", false
	}
	for i, part := range parts {
		parts[i] = url.PathEscape(part)
	}
	return "repos/nilpath/nilpath-marketplace/contents/dist/" + harness + "/plugins/nstack/" + strings.Join(parts, "/") + "?ref=main", true
}

var tokenVars = []string{"GH_TOKEN", "GITHUB_TOKEN"}

func withoutTokens(env []string) []string {
	return slices.DeleteFunc(slices.Clone(env), func(entry string) bool {
		name, _, _ := strings.Cut(entry, "=")
		return slices.Contains(tokenVars, name)
	})
}

// Keep diagnostics useful without echoing token values supplied to this process.
func redact(s string) string {
	a, b := os.Getenv(tokenVars[0]), os.Getenv(tokenVars[1])
	if len(a) < len(b) {
		a, b = b, a
	}
	if b != "" {
		return strings.NewReplacer(a, "[REDACTED]", b, "[REDACTED]").Replace(s)
	}
	if a != "" {
		return strings.ReplaceAll(s, a, "[REDACTED]")
	}
	return s
}

func runGH(env []string, args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, "gh", args...)
	cmd.Env = env
	// A descendant holding an output pipe must not keep the read alive past the deadline.
	cmd.WaitDelay = time.Second
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output() // nil Stdin connects the child to the null device.
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	var exit *exec.ExitError
	if errors.As(err, &exit) {
		exit.Stderr = stderr.Bytes()
	}
	return out, err
}

func failureName(err error) string {
	if errors.Is(err, context.DeadlineExceeded) {
		return "TimeoutExpired"
	}
	if errors.Is(err, os.ErrNotExist) || errors.Is(err, exec.ErrNotFound) {
		return "FileNotFoundError"
	}
	if errors.Is(err, os.ErrPermission) {
		return "PermissionError"
	}
	return "OSError"
}

func savedLogin(host string, env []string) *string {
	out, err := runGH(withoutTokens(env), "auth", "status", "--hostname", host)
	if err != nil {
		return nil
	}
	saved := "logged in"
	for line := range strings.SplitSeq(string(out), "\n") {
		if strings.Contains(line, "Logged in to") {
			saved = redact(strings.TrimSpace(strings.TrimLeft(strings.TrimSpace(line), "✓")))
			break
		}
	}
	return &saved
}

func fail(w io.Writer, code, message string, details map[string]any) int {
	if details == nil {
		details = make(map[string]any)
	}
	details["error"], details["message"] = code, message
	json.NewEncoder(w).Encode(details)
	return 1
}

func Run(args []string, _ io.Reader, stdout, stderr io.Writer) int {
	opt, err := parse(args)
	if err != nil {
		fmt.Fprintf(stderr, "%s\nnstack fetch-nstack-trunk: error: %s\n", usage, redact(err.Error()))
		return 2
	}
	if opt.help {
		fmt.Fprintln(stdout, usage+"\n\nPrint one bundled nstack file from main. --hostname defaults to github.com.\n--ignore-env-token removes GH_TOKEN and GITHUB_TOKEN for this call.")
		return 0
	}
	target, ok := endpoint(opt.harness, opt.path)
	if !ok {
		return fail(stderr, "invalid_path", "Path must stay under plugins/nstack/.", nil)
	}
	env := os.Environ()
	if opt.ignoreToken {
		env = withoutTokens(env)
	}
	out, err := runGH(env, "api", "--hostname", opt.hostname, target, "-H", "Accept: application/vnd.github.raw+json")
	if err == nil {
		if _, err := stdout.Write(out); err != nil {
			fmt.Fprintln(stderr, "Could not write fetched file.")
			return 1
		}
		return 0
	}
	var exit *exec.ExitError
	if !errors.As(err, &exit) {
		return fail(stderr, "gh_failed", "Could not run gh api: "+failureName(err)+".", nil)
	}
	diagnostic := strings.TrimSpace(string(exit.Stderr))
	if !strings.Contains(diagnostic, "401") && !strings.Contains(diagnostic, "Bad credentials") {
		status := exit.ExitCode()
		if ws, ok := exit.Sys().(syscall.WaitStatus); ok && ws.Signaled() {
			status = -int(ws.Signal())
		}
		return fail(stderr, "gh_failed", "gh api exited unsuccessfully.", map[string]any{"returncode": status, "stderr": redact(diagnostic)})
	}
	present := []string{}
	for _, name := range tokenVars {
		if _, set := os.LookupEnv(name); set && !opt.ignoreToken {
			present = append(present, name)
		}
	}
	hint := "Run `gh auth login --hostname " + redact(opt.hostname) + "`."
	details := map[string]any{"env_tokens_set": present}
	if len(present) > 0 {
		saved := savedLogin(opt.hostname, env)
		details["saved_login"] = saved
		rejected := strings.Join(present, " or ") + " was rejected"
		if saved == nil {
			hint = rejected + " and no saved login works. " + hint
		} else {
			hint = rejected + ". If the saved login (" + *saved + ") is the intended account, rerun with --ignore-env-token."
		}
	}
	details["hint"] = hint
	return fail(stderr, "bad_credentials", "GitHub rejected the credentials.", details)
}
