// Package config owns nstack model configuration and the three hook protocols.
package config

import (
	"fmt"
	"io"
	"regexp"
	"slices"
	"strings"
	"unicode"
)

var commands = []string{"roles", "status", "configure", "record-verification", "hook", "session-start", "post-tool-failure"}

const configureUsage = "[-h] --input INPUT (--dry-run | --apply) [--plan-id PLAN_ID]"
const recordUsage = "[-h] --role ROLE [--seat SEAT] --status {verified,failed} --evidence EVIDENCE"

func usage(command string) string {
	switch command {
	case "":
		return "usage: nstack config [-h] {" + strings.Join(commands, ",") + "} ..."
	case "configure":
		return "usage: nstack config configure " + configureUsage
	case "record-verification":
		return "usage: nstack config record-verification " + recordUsage
	default:
		return "usage: nstack config " + command + " [-h]"
	}
}

func help(command string) string {
	text := usage(command) + "\n\n"
	switch command {
	case "":
		text += `nstack model management

  roles                print the role catalog and built-in defaults
  status               print the effective model per role and seat (read-only)
  configure            preview or apply model overrides
  record-verification  record what the client showed for a dispatch probe
  hook                 pre-tool hook; reads the client's payload on stdin
  session-start        session-start hook; prints the panel context
  post-tool-failure    Copilot post-failure hook; emits recovery additionalContext JSON

`
	case "configure":
		text += `  --input INPUT      JSON file with role overrides
  --dry-run          preview changes without writing
  --apply            apply a previewed plan
  --plan-id PLAN_ID  plan id from the preview (required with --apply)

`
	}
	return text + "  -h, --help         show this help message and exit"
}

var negativeNumber = regexp.MustCompile(`^-(?:\p{Nd}+|\p{Nd}*\.\p{Nd}+)\n?$`)

func optionWord(s string) bool {
	return len(s) > 1 && s[0] == '-' && !negativeNumber.MatchString(s) && !strings.Contains(s, " ")
}

const maxDecimalDigits = 4300 // CPython's default limit, including leading zeroes.

// Keep the canonical decimal text until the role's seat range is known:
// a valid Python integer may be too large for a machine int.
func decimalInteger(s string) (string, bool) {
	s = strings.TrimSpace(s)
	negative := strings.HasPrefix(s, "-")
	if negative || strings.HasPrefix(s, "+") {
		s = s[1:]
	}
	var digits strings.Builder
	afterDigit := false
	for _, r := range s {
		if r == '_' && afterDigit {
			afterDigit = false
			continue
		}
		if !unicode.IsDigit(r) || digits.Len() == maxDecimalDigits {
			return "", false
		}
		if r > '9' {
			// Unicode Nd digits are contiguous groups of ten, including
			// adjacent groups for different mathematical styles.
			start := r
			for unicode.IsDigit(start - 1) {
				start--
			}
			r = '0' + (r-start)%10
		}
		digits.WriteByte(byte(r))
		afterDigit = true
	}
	if !afterDigit {
		return "", false
	}
	number := strings.TrimLeft(digits.String(), "0")
	if number == "" {
		return "0", true
	}
	if negative {
		return "-" + number, true
	}
	return number, true
}

type options struct {
	command string
	values  map[string]string
	help    bool
}

func parse(argv []string) (options, error) {
	opt := options{values: map[string]string{"--seat": "1"}}
	var required, allowed, extra []string
	for i := 0; i < len(argv); i++ {
		if argv[i] == "--" && opt.command != "" {
			extra = append(extra, argv[i:]...)
			break
		}
		name, value, attached := strings.Cut(argv[i], "=")
		if name == "-h" || (strings.HasPrefix("--help", name) && strings.HasPrefix(name, "--") && len(name) > 2) {
			if attached {
				return opt, fmt.Errorf("argument -h/--help: ignored explicit argument '%s'", value)
			}
			opt.help = true
			return opt, nil
		}
		if opt.command == "" && (argv[i] == "--" || !optionWord(argv[i])) {
			if !slices.Contains(commands, argv[i]) {
				return opt, fmt.Errorf("argument command: invalid choice: '%s' (choose from '%s')", argv[i], strings.Join(commands, "', '"))
			}
			opt.command = argv[i]
			switch opt.command {
			case "configure":
				required = []string{"--input"}
				allowed = []string{"--input", "--dry-run", "--apply", "--plan-id"}
			case "record-verification":
				required = []string{"--role", "--status", "--evidence"}
				allowed = []string{"--role", "--seat", "--status", "--evidence"}
			}
			continue
		}
		if !slices.Contains(allowed, name) {
			// argparse accepts an unambiguous long-option abbreviation.
			var matches []string
			if strings.HasPrefix(name, "--") && len(name) > 2 {
				for _, key := range allowed {
					if strings.HasPrefix(key, name) {
						matches = append(matches, key)
					}
				}
			}
			if len(matches) == 0 {
				// argparse handles known actions (including help) before
				// reporting leftovers. Invalid known option values still fail.
				extra = append(extra, argv[i])
				continue
			}
			if len(matches) > 1 {
				return opt, fmt.Errorf("ambiguous option: %s could match %s", name, strings.Join(matches, ", "))
			}
			name = matches[0]
		}
		if name == "--dry-run" || name == "--apply" {
			if attached {
				return opt, fmt.Errorf("argument %s: ignored explicit argument '%s'", name, value)
			}
			other := "--dry-run"
			if name == "--dry-run" {
				other = "--apply"
			}
			if opt.values[other] != "" {
				return opt, fmt.Errorf("argument %s: not allowed with argument %s", name, other)
			}
			opt.values[name] = "true"
			continue
		}
		if !attached {
			i++
			if i == len(argv) || optionWord(argv[i]) {
				return opt, fmt.Errorf("argument %s: expected one argument", name)
			}
			value = argv[i]
		}
		if name == "--seat" {
			number, ok := decimalInteger(value)
			if !ok {
				return opt, fmt.Errorf("argument --seat: invalid int value: %s", reprString(value))
			}
			value = number
		}
		opt.values[name] = value
		if name == "--status" && value != "verified" && value != "failed" {
			return opt, fmt.Errorf("argument --status: invalid choice: '%s' (choose from 'verified', 'failed')", value)
		}
	}
	if opt.command == "" {
		return opt, fmt.Errorf("the following arguments are required: command")
	}
	var missing []string
	for _, key := range required {
		if _, ok := opt.values[key]; !ok {
			missing = append(missing, key)
		}
	}
	if len(missing) > 0 {
		return opt, fmt.Errorf("the following arguments are required: %s", strings.Join(missing, ", "))
	}
	if opt.command == "configure" && opt.values["--dry-run"] == "" && opt.values["--apply"] == "" {
		return opt, fmt.Errorf("one of the arguments --dry-run --apply is required")
	}
	if len(extra) > 0 {
		opt.command = ""
		return opt, fmt.Errorf("unrecognized arguments: %s", strings.Join(extra, " "))
	}
	return opt, nil
}

func Run(argv []string, stdin io.Reader, stdout, stderr io.Writer) int {
	opt, err := parse(argv)
	if err != nil {
		fmt.Fprintln(stderr, usage(opt.command))
		fmt.Fprintf(stderr, "nstack config%s: error: %v\n", strings.TrimRight(" "+opt.command, " "), err)
		return 2
	}
	if opt.help {
		fmt.Fprintln(stdout, help(opt.command))
		return 0
	}
	s, err := distribution()
	var res object
	cmd := opt.command
	isHook := cmd == "session-start" || cmd == "hook" || cmd == "post-tool-failure"
	if isHook {
		if err == nil {
			var data []byte
			data, err = io.ReadAll(stdin)
			if err == nil && cmd == "session-start" {
				res = s.sessionStart()
			} else if err == nil {
				var v any
				v, err = decode(data)
				if err == nil {
					if cmd == "hook" {
						res = s.hook(v)
					} else {
						res, err = s.failure(v)
					}
				}
			}
		}
		if err != nil {
			if cmd != "post-tool-failure" {
				return 0
			}
			fmt.Fprintln(stderr, "nstack post-tool-failure error:", err)
			return 1
		}
		if res == nil {
			return 0
		}
	} else {
		if err == nil {
			err = s.locate()
		}
		if err == nil {
			switch cmd {
			case "roles":
				res = s.roleCatalog()
			case "status":
				res, err = s.status()
			case "configure":
				var expected *string
				if opt.values["--apply"] != "" {
					id := opt.values["--plan-id"]
					expected = &id
				}
				res, err = s.configure(opt.values["--input"], expected)
			case "record-verification":
				res, err = s.record(opt.values["--role"], opt.values["--seat"], opt.values["--status"], opt.values["--evidence"])
			}
		}
	}
	exit := 0
	if err != nil {
		p, ok := err.(*problem)
		if !ok {
			fmt.Fprintln(stderr, "nstack config:", err)
			return 1
		}
		res = object{"ok": false, "errors": []*problem{p}}
		exit = 1
		if p.Code == "stale_plan" {
			exit = 5
		}
	} else if res["ok"] == false {
		exit = 1
	}
	format := indented
	if isHook {
		format = hookJSON
	}
	text, err := pythonJSON(res, format)
	if err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	if !isHook || cmd == "post-tool-failure" {
		text += "\n"
	}
	if _, err := io.WriteString(stdout, text); err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	return exit
}
