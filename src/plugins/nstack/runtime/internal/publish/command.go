// Package publish pushes one branch and verifies its open GitHub pull request.
package publish

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"regexp"
	"strings"
	"unicode/utf16"
)

const usage = "usage: nstack publish-draft [-h] --base BASE --title TITLE --body-file BODY_FILE [--remote REMOTE]"

var negativeNumber = regexp.MustCompile(`^-(?:[0-9]+|[0-9]*\.[0-9]+)$`)

func optionWord(s string) bool {
	return len(s) > 1 && s[0] == '-' && !strings.Contains(s, " ") && !negativeNumber.MatchString(s)
}

func parse(args []string) (map[string]string, error) {
	options := map[string]string{"--remote": "origin"}
	names := []string{"--base", "--title", "--body-file", "--remote", "--help"}
	var extra []string
	for i := 0; i < len(args); i++ {
		word := args[i]
		if word == "--" {
			extra = append(extra, args[i:]...)
			break
		}
		name, value, attached := strings.Cut(word, "=")
		var matches []string
		if name == "-h" {
			matches = []string{"--help"}
		} else if len(name) > 2 && strings.HasPrefix(name, "--") {
			for _, key := range names {
				if strings.HasPrefix(key, name) {
					matches = append(matches, key)
				}
			}
		}
		switch len(matches) {
		case 0:
			extra = append(extra, word)
			continue
		case 1:
			name = matches[0]
		default:
			return nil, fmt.Errorf("ambiguous option: %s could match %s", name, strings.Join(matches, ", "))
		}
		if name == "--help" {
			if attached {
				return nil, fmt.Errorf("argument -h/--help: ignored explicit argument '%s'", value)
			}
			return nil, nil
		}
		if !attached {
			if i+1 == len(args) || optionWord(args[i+1]) {
				return nil, fmt.Errorf("argument %s: expected one argument", name)
			}
			i++
			value = args[i]
		}
		options[name] = value
	}
	var missing []string
	for _, key := range names[:3] {
		if _, ok := options[key]; !ok {
			missing = append(missing, key)
		}
	}
	if len(missing) > 0 {
		return nil, fmt.Errorf("the following arguments are required: %s", strings.Join(missing, ", "))
	}
	if len(extra) > 0 {
		return nil, fmt.Errorf("unrecognized arguments: %s", strings.Join(extra, " "))
	}
	return options, nil
}

type failure struct {
	Code    string          `json:"code"`
	Message string          `json:"message"`
	Repair  string          `json:"repair"`
	Branch  string          `json:"branch,omitempty"`
	PR      json.RawMessage `json:"pr,omitempty"`
}

func (e *failure) Error() string { return e.Message }

// Keep the previous publisher's indented, ASCII-escaped JSON on stdout.
func writeJSON(stream io.Writer, value any) error {
	var buf bytes.Buffer
	encoder := json.NewEncoder(&buf)
	encoder.SetEscapeHTML(false)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(value); err != nil {
		return err
	}
	var ascii strings.Builder
	for _, r := range buf.String() {
		switch {
		case r < 0x7f:
			ascii.WriteByte(byte(r))
		case r <= 0xffff:
			fmt.Fprintf(&ascii, `\u%04x`, r)
		default:
			hi, lo := utf16.EncodeRune(r)
			fmt.Fprintf(&ascii, `\u%04x\u%04x`, hi, lo)
		}
	}
	_, err := io.WriteString(stream, ascii.String())
	return err
}

func Run(args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	options, err := parse(args)
	if err != nil {
		fmt.Fprintf(stderr, "%s\nnstack publish-draft: error: %v\n", usage, err)
		return 2
	}
	if options == nil {
		fmt.Fprintf(stdout, "%s\n\nPublish the current branch as a verified draft pull request.\n\noptions:\n  -h, --help  show this help message and exit\n  --base BASE\n  --title TITLE\n  --body-file BODY_FILE\n  --remote REMOTE\n", usage)
		return 0
	}
	result, err := (publisher{stdin}).publish(options["--base"], options["--title"], options["--body-file"], options["--remote"])
	code := 0
	if err != nil {
		var f *failure
		if !errors.As(err, &f) {
			fmt.Fprintln(stderr, err)
			return 1
		}
		result = struct {
			OK    bool     `json:"ok"`
			Error *failure `json:"error"`
		}{false, f}
		code = 1
	}
	if err := writeJSON(stdout, result); err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	return code
}
