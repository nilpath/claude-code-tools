package watchpr

import (
	"bytes"
	"errors"
	"fmt"
	"io"
	"net/url"
	"os/exec"
	"regexp"
	"sort"
	"strings"
	"unicode/utf8"
)

type result struct {
	code           int
	stdout, stderr string
}
type runner func(...string) (result, error)

func decodeOutput(b []byte) string {
	if utf8.Valid(b) {
		return string(b)
	}
	var s strings.Builder
	for len(b) > 0 {
		r, n := utf8.DecodeRune(b)
		if r == utf8.RuneError && n == 1 {
			// Replace one malformed sequence, not a whole run of bad bytes.
			for n < len(b) && !utf8.FullRune(b[:n+1]) {
				n++
			}
		}
		s.WriteRune(r)
		b = b[n:]
	}
	return s.String()
}

func execute(args ...string) (result, error) {
	cmd := exec.Command(args[0], args[1:]...)
	var stdout, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	err := cmd.Run()
	code := 0
	if err != nil {
		var exit *exec.ExitError
		if !errors.As(err, &exit) {
			return result{}, err
		}
		code = exit.ExitCode()
	}
	return result{code, decodeOutput(stdout.Bytes()), decodeOutput(stderr.Bytes())}, nil
}
func (run runner) read(args ...string) (raw, error) {
	out, err := run(args...)
	if err != nil {
		return nil, err
	}
	label := strings.Join(args, " ")
	if out.code != 0 {
		detail := firstLine(strings.Trim(out.stderr, jsSpace), 240)
		if detail.String() == "" {
			detail = quoted(fmt.Sprintf("%s exited %d", label, out.code))
		}
		return nil, &failure{Kind: "command-exit", Retryable: true, Code: &out.code, Detail: detail}
	}
	return parseJSON(out.stdout, label)
}

type pr struct {
	Owner  string  `json:"owner"`
	Repo   string  `json:"repo"`
	Number float64 `json:"number"`
}

func (p pr) number() string { return numberText(p.Number) }
func (p pr) repo() string   { return p.Owner + "/" + p.Repo }
func (p pr) url() string    { return "https://github.com/" + p.repo() + "/pull/" + p.number() }
func (run runner) graphql(query string, p pr, after string) (raw, error) {
	args := []string{"gh", "api", "graphql", "-f", "query=" + query, "-f", "owner=" + p.Owner, "-f", "repo=" + p.Repo, "-F", "pr=" + p.number()}
	if after != "" {
		args = append(args, "-f", "after="+after)
	}
	return run.read(args...)
}

var httpsURL = regexp.MustCompile(`^(?i:https):/*([^/?#]+)([^?#]*)(?:\?([^#]*))?(?:#(.*))?$`)

func githubParts(value string, remote bool) ([]string, error) {
	s := value
	if remote {
		s = strings.Trim(s, jsSpace)
		for _, prefix := range []string{"git@github.com:", "ssh://git@github.com/"} {
			if strings.HasPrefix(s, prefix) {
				s = "https://github.com/" + strings.TrimPrefix(s, prefix)
				break
			}
		}
	}
	s = strings.TrimFunc(s, func(r rune) bool { return r <= 32 })
	s = strings.NewReplacer("\t", "", "\n", "", "\r", "", "\\", "/").Replace(s)
	m := httpsURL.FindStringSubmatch(s)
	if m == nil || m[3] != "" || m[4] != "" {
		return nil, nil
	}
	authority := m[1]
	if i := strings.LastIndexByte(authority, '@'); i >= 0 {
		if authority[:i] != "" && authority[:i] != ":" {
			return nil, nil
		}
		authority = authority[i+1:]
	}
	host, port, _ := strings.Cut(authority, ":")
	host, err := url.PathUnescape(host)
	if err != nil || !utf8.ValidString(host) || strings.ContainsAny(host, "#%/:<>?@[\\]^|") ||
		strings.ContainsFunc(host, func(r rune) bool { return r <= 32 || r == 127 }) {
		return nil, fmt.Errorf(`"%s" cannot be parsed as a URL.`, value)
	}
	host = strings.Map(func(r rune) rune {
		switch {
		case r == '。' || r == '｡':
			return '.'
		case r >= 0xff01 && r <= 0xff5e:
			return r - 0xfee0
		}
		return r
	}, host)
	if !strings.EqualFold(host, "github.com") || (port != "" && strings.TrimLeft(port, "0") != "443") {
		return nil, nil
	}
	var parts []string
	path := strings.Split(m[2], "/")
	for i, part := range path {
		switch strings.ReplaceAll(strings.ToLower(part), "%2e", ".") {
		case "..":
			if len(parts) > 0 {
				parts = parts[:len(parts)-1]
			}
			fallthrough
		case ".":
			if i == len(path)-1 {
				parts = append(parts, "")
			}
		default:
			parts = append(parts, part)
		}
	}
	if remote && len(parts) > 0 {
		parts[len(parts)-1] = strings.TrimSuffix(parts[len(parts)-1], ".git")
	}
	out := []string{}
	for _, s := range parts {
		if s == "" {
			continue
		}
		var b strings.Builder
		for i := 0; i < len(s); i++ {
			c := s[i]
			if c <= 32 || c > 126 || strings.IndexByte("\"<>^`{}", c) >= 0 {
				fmt.Fprintf(&b, "%%%02X", c)
			} else {
				b.WriteByte(c)
			}
		}
		out = append(out, b.String())
	}
	return out, nil
}

func (run runner) resolve(o options) (pr, error) {
	n := o.PR
	if n == nil && len(o.StackPRs) > 0 {
		n = &o.StackPRs[0]
	}
	overlay := func(p pr) pr {
		if o.Owner != nil {
			p.Owner = *o.Owner
		}
		if o.Repo != nil {
			p.Repo = *o.Repo
		}
		return p
	}
	args := []string{"gh", "pr", "view"}
	if n != nil {
		if o.Owner != nil && o.Repo != nil {
			return overlay(pr{Number: *n}), nil
		}
		origin, err := run("git", "remote", "get-url", "origin")
		if err != nil {
			return pr{}, err
		}
		if origin.code == 0 {
			if parts, _ := githubParts(origin.stdout, true); len(parts) == 2 {
				return overlay(pr{parts[0], parts[1], *n}), nil
			}
		}
		args = append(args, numberText(*n))
	}
	v, err := run.read(append(args, "--json", "number,url")...)
	if err != nil {
		return pr{}, err
	}
	r := reader{}
	obj := r.obj(v, "current PR")
	s := r.str(obj["url"], "current PR.url", false).String()
	if r.err != nil {
		return pr{}, r.err
	}
	parts, err := githubParts(s, false)
	if err == nil {
		if len(parts) != 4 || parts[2] != "pull" {
			err = errors.New("not a canonical GitHub pull URL")
		} else if !positiveInt(number(parts[3])) {
			err = errors.New("PR number must be a positive integer")
		}
	}
	if err != nil {
		return pr{}, &failure{Kind: "invalid-context-url", Detail: quoted(fmt.Sprintf("could not infer owner/repo from PR URL: %s (%s)", s, err)), RawValue: &s}
	}
	if n == nil {
		parsed := number(string(obj["number"]))
		if !positiveInt(parsed) {
			return pr{}, errors.New("current PR.number must be a positive integer")
		}
		n = &parsed
	}
	return overlay(pr{parts[0], parts[1], *n}), nil
}

type branch struct {
	Number float64 `json:"number"`
	Head   string  `json:"headRefName"`
	Base   string  `json:"baseRefName"`
}

func orderStack(seed pr, open []branch) ([]pr, error) {
	byNumber := map[float64]branch{}
	byHead := map[string]branch{}
	children := map[string][]branch{}
	for _, b := range open {
		byNumber[b.Number] = b
		byHead[b.Head] = b
		children[b.Base] = append(children[b.Base], b)
	}
	start, ok := byNumber[seed.Number]
	if !ok {
		return []pr{seed}, nil
	}
	seen := map[float64]bool{start.Number: true}
	down := []pr{}
	for curr := start; ; {
		parent, ok := byHead[curr.Base]
		if !ok {
			break
		}
		if seen[parent.Number] {
			return nil, errors.New("cycle in open PR stack")
		}
		seen[parent.Number] = true
		down = append(down, pr{seed.Owner, seed.Repo, parent.Number})
		curr = parent
	}
	out := make([]pr, 0, len(down)+1)
	for i := len(down) - 1; i >= 0; i-- {
		out = append(out, down[i])
	}
	out = append(out, seed)
	var visit func(branch)
	visit = func(b branch) {
		cs := children[b.Head]
		sort.SliceStable(cs, func(i, j int) bool { return cs[i].Number < cs[j].Number })
		for _, c := range cs {
			if !seen[c.Number] {
				seen[c.Number] = true
				out = append(out, pr{seed.Owner, seed.Repo, c.Number})
				visit(c)
			}
		}
	}
	visit(start)
	return out, nil
}
func (run runner) contexts(o options) ([]pr, error) {
	p, err := run.resolve(o)
	if err != nil {
		return nil, err
	}
	if len(o.StackPRs) > 0 {
		out := []pr{}
		for _, n := range o.StackPRs {
			out = append(out, pr{p.Owner, p.Repo, n})
		}
		return out, nil
	}
	if o.Mode == "single" {
		return []pr{p}, nil
	}
	v, err := run.read("gh", "pr", "list", "--repo", p.repo(), "--state", "open", "--limit", "300", "--json", "number,headRefName,baseRefName")
	if err != nil {
		return nil, err
	}
	r := reader{}
	var open []branch
	for i, v := range r.list(v, "open PRs") {
		path := fmt.Sprintf("open PRs[%d]", i)
		obj := r.obj(v, path)
		if r.err != nil {
			return nil, r.err
		}
		n := number(string(obj["number"]))
		if !positiveInt(n) {
			return nil, fmt.Errorf("%s.number must be a positive integer", path)
		}
		open = append(open, branch{n, r.str(obj["headRefName"], path+".headRefName", false).String(), r.str(obj["baseRefName"], path+".baseRefName", false).String()})
		if r.err != nil {
			return nil, r.err
		}
	}
	if r.err != nil {
		return nil, r.err
	}
	return orderStack(p, open)
}

func writeLine(w io.Writer, line string) error {
	if _, err := io.WriteString(w, line); err != nil {
		return err
	}
	if f, ok := w.(interface{ Flush() error }); ok {
		return f.Flush()
	}
	return nil
}
