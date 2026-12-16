package reply

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"
)

type target struct {
	Hostname string      `json:"hostname"`
	Repo     string      `json:"repo"`
	PR       json.Number `json:"pr"`
	Root     json.Number `json:"root_comment_id,omitempty"` // Empty selects a top-level PR comment.
}

type options struct {
	target
	file  string
	model *string
}

type outcome string

const (
	notAttempted outcome = "not_attempted"
	uncertain    outcome = "uncertain"
	posted       outcome = "posted"
)

type result struct {
	target
	OK      bool     `json:"ok"`
	Outcome outcome  `json:"outcome"`
	Error   *failure `json:"error,omitempty"`
	Reply   *receipt `json:"reply,omitempty"`
}

const usage = `usage: nstack reply-thread [--hostname HOSTNAME] --repo OWNER/REPO --pr NUMBER
                           (--comment-id ROOT_ID | --top-level) --body-file FILE [--model MODEL]`

var hostLabel = regexp.MustCompile(`^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$`)
var repoSlug = regexp.MustCompile(`^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9_.-]+$`)
var digits = regexp.MustCompile(`^[0-9]+$`)
var negativeNumber = regexp.MustCompile(`^-(?:\p{Nd}+|\p{Nd}*\.\p{Nd}+)\n?$`)

const maxDecimalDigits = 4300 // CPython's integer conversion limit, before trimming leading zeroes.

func validHostname(value string) bool {
	host, port, hasPort := strings.Cut(value, ":")
	if len(host) > 253 {
		return false
	}
	for label := range strings.SplitSeq(host, ".") {
		if !hostLabel.MatchString(label) {
			return false
		}
	}
	if !hasPort {
		return true
	}
	n, err := strconv.ParseUint(port, 10, 16)
	return len(port) <= maxDecimalDigits && err == nil && n > 0
}

func parse(args []string) (opt options, help bool, err error) {
	opt.Hostname = "github.com"
	if host, ok := os.LookupEnv("GH_HOST"); ok {
		opt.Hostname = host
	}
	topLevel, hasFile := false, false
	for len(args) > 0 {
		arg, value, assigned := strings.Cut(args[0], "=")
		args = args[1:]
		if arg == "-h" {
			arg = "--help"
		}
		var name string
		if strings.HasPrefix(arg, "--") && len(arg) > 2 {
			for _, flag := range []string{"--help", "--hostname", "--repo", "--pr", "--comment-id", "--top-level", "--body-file", "--model"} {
				if strings.HasPrefix(flag, arg) {
					if name != "" {
						return opt, false, fmt.Errorf("ambiguous option: %s", arg)
					}
					name = flag
				}
			}
		}
		switch name {
		case "":
			return opt, false, fmt.Errorf("unrecognized argument")
		case "--top-level", "--help":
			if assigned {
				return opt, false, fmt.Errorf("%s takes no value", name)
			}
			if name == "--help" {
				return opt, true, nil
			}
			topLevel = true
		default:
			if !assigned {
				if len(args) == 0 || (len(args[0]) > 1 && strings.HasPrefix(args[0], "-") &&
					!negativeNumber.MatchString(args[0]) && !strings.Contains(args[0], " ")) {
					return opt, false, fmt.Errorf("%s requires a value", name)
				}
				value, args = args[0], args[1:]
			}
			switch name {
			case "--hostname":
				opt.Hostname = value
			case "--repo":
				if !repoSlug.MatchString(value) || strings.HasSuffix(value, "/.") || strings.HasSuffix(value, "/..") {
					return opt, false, fmt.Errorf("--repo must be an owner/repo slug")
				}
				opt.Repo = value
			case "--pr", "--comment-id":
				id := strings.TrimLeft(value, "0")
				if len(value) > maxDecimalDigits || !digits.MatchString(id) {
					return opt, false, fmt.Errorf("%s must be a positive integer database ID or PR number", name)
				}
				if name == "--pr" {
					opt.PR = json.Number(id)
				} else {
					opt.Root = json.Number(id)
				}
			case "--body-file":
				opt.file, hasFile = value, true
			case "--model":
				opt.model = &value
			}
		}
	}
	if opt.Repo == "" || opt.PR == "" || !hasFile || (opt.Root != "") == topLevel {
		return opt, false, fmt.Errorf("specify --repo, --pr, --body-file and exactly one of --comment-id and --top-level")
	}
	return opt, false, nil
}

func (opt options) run() result {
	r := result{target: opt.target, Outcome: notAttempted}
	if !validHostname(opt.Hostname) {
		r.Error = fail("invalid_input", "Hostname must be a DNS hostname with an optional numeric port from 1 to 65535.")
		return r
	}
	data, err := os.ReadFile(opt.file)
	if err != nil {
		r.Error = fail("invalid_input", err.Error())
		return r
	}
	if !utf8.Valid(data) {
		r.Error = fail("invalid_input", "Reply body must be valid UTF-8.")
		return r
	}
	body, err := attributedBody(string(data), opt.model)
	if err != nil {
		r.Error = fail("invalid_input", err.Error())
		return r
	}
	r.Reply, r.Error = opt.target.post(body)
	if r.Error == nil {
		r.OK, r.Outcome = true, posted
	} else if r.Error.outcome == uncertain {
		r.Outcome = uncertain
		r.Error.Repair = "Inspect the thread on the selected hostname before retrying. A reply may already exist."
		if opt.Root == "" {
			r.Error.Repair = "Inspect PR comments on the selected hostname before retrying. A comment may already exist."
		}
	}
	return r
}

func Run(args []string, _ io.Reader, stdout, stderr io.Writer) int {
	opt, help, err := parse(args)
	if err != nil {
		fmt.Fprintln(stderr, usage)
		fmt.Fprintln(stderr, "nstack reply-thread:", err)
		return 2
	}
	if help {
		fmt.Fprintln(stdout, usage)
		fmt.Fprintln(stdout, `
Post one attributed reply or PR comment using the current gh authentication.

  --hostname HOSTNAME   GitHub DNS hostname, optionally with a port (default GH_HOST, then github.com).
  --repo OWNER/REPO     Repository containing the pull request.
  --pr NUMBER           Pull request number.
  --comment-id ROOT_ID  Root review-comment database ID, not a reply ID or GraphQL node ID.
  --top-level           Post to the PR instead of replying to a review comment.
  --body-file FILE      UTF-8 prose file, never modified.
  --model MODEL         Optional actually observed executing model, supplied by the caller.
  -h, --help            Show this help and exit.`)
		return 0
	}
	r := opt.run()
	var buffer strings.Builder
	encoder := json.NewEncoder(&buffer)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(r); err != nil {
		fmt.Fprintln(stderr, "nstack reply-thread: could not encode result:", err)
		return 1
	}
	if _, err := io.WriteString(stdout, asciiJSON(buffer.String())); err != nil {
		fmt.Fprintln(stderr, "nstack reply-thread: could not write result:", err)
		return 1
	}
	if !r.OK {
		return 1
	}
	return 0
}
