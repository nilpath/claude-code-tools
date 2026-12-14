package orch

import (
	"fmt"
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"unicode"
	"unicode/utf8"
	"unsafe"
)

type grammar struct{ operands, required, optional string }

var commands = map[string]grammar{
	"unit add":       {"id", "track", "brief"},
	"unit set":       {"id", "state", "branch pr sha"},
	"unit get":       {operands: "id"},
	"unit list":      {optional: "state track"},
	"unit counts":    {},
	"ledger record":  {"pr sha verdict", "evidence", "verifier"},
	"ledger check":   {operands: "pr sha"},
	"ledger summary": {},
	"inbox push":     {operands: "agent unit status", optional: "report"},
	"inbox drain":    {optional: "peek"},
	"inbox count":    {},
	"gate park":      {operands: "id", required: "question options default"},
	"gate list":      {},
	"gate resolve":   {operands: "id", required: "answer"},
	"frontier set":   {optional: "repo forge prs"},
	"frontier show":  {},
	"standing show":  {},
	"standing add":   {operands: "line"},
	"init":           {}, "status": {}, "": {optional: "store json force"},
}
var children = map[string]string{
	"":     "unit ledger inbox gate frontier standing init status",
	"unit": "add set get list counts", "ledger": "record check summary", "inbox": "push drain count",
	"gate": "park list resolve", "frontier": "set show", "standing": "show add",
}

func description(cmd string) string {
	switch cmd {
	case "":
		return "Plain-file orchestrate bookkeeping"
	case "init":
		return "initialize the store"
	case "status":
		return "render status.md and print a summary"
	}
	group, action, ok := strings.Cut(cmd, " ")
	if !ok {
		return "manage " + group
	}
	return action + " " + group
}
func flag(key string) bool { return key == "peek" || key == "json" || key == "force" || key == "help" }
func option(key string) string {
	meta := strings.ToUpper(key)
	switch key {
	case "repo", "store":
		meta = "<dir>"
	case "forge":
		meta = "<forge>"
	case "prs":
		meta = "<n,...>"
	}
	if flag(key) {
		return "--" + key
	}
	return "--" + key + " " + meta
}
func choices(cmd string) string { return "{" + strings.Join(strings.Fields(children[cmd]), ",") + "}" }
func prog(cmd string) string    { return strings.TrimSuffix("orch "+cmd, " ") }
func helpWidth() int {
	if cols, err := strconv.Atoi(strings.TrimSpace(os.Getenv("COLUMNS"))); err == nil && cols > 0 {
		return cols - 2
	}
	var size [4]uint16 // Unix winsize: rows, columns, x pixels, y pixels.
	if _, _, err := syscall.Syscall(syscall.SYS_IOCTL, os.Stdout.Fd(), syscall.TIOCGWINSZ, uintptr(unsafe.Pointer(&size))); err == 0 && size[1] > 0 {
		return int(size[1]) - 2
	}
	return 78
}

func wrapWords(words []string, width int, first, indent string) string {
	var lines []string
	line := first
	for _, word := range words {
		if strings.TrimSpace(line) == "" {
			line += word
		} else if len(line)+1+len(word) > width {
			lines = append(lines, line)
			line = indent + word
		} else {
			line += " " + word
		}
	}
	return strings.Join(append(lines, line), "\n")
}

func usage(cmd string, width int) string {
	g := commands[cmd]
	prefix := "usage: " + prog(cmd)
	opts := []string{"[-h]"}
	for _, k := range strings.Fields(g.required) {
		opts = append(opts, strings.Fields(option(k))...)
	}
	for _, k := range strings.Fields(g.optional) {
		opts = append(opts, "["+option(k)+"]")
	}
	pos := strings.Fields(g.operands)
	if children[cmd] != "" {
		pos = []string{choices(cmd), "..."}
	}
	all := append(slices.Clone(opts), pos...)
	if line := prefix + " " + strings.Join(all, " "); len(line) <= width {
		return line + "\n"
	}
	indent := strings.Repeat(" ", len(prefix)+1)
	text := ""
	if float64(len(prefix)) > .75*float64(width) {
		indent = strings.Repeat(" ", len("usage: "))
		if len(indent)+len(strings.Join(all, " ")) <= width {
			return prefix + "\n" + indent + strings.Join(all, " ") + "\n"
		}
		text = prefix + "\n" + wrapWords(opts, width, indent, indent)
	} else {
		text = wrapWords(opts, width, prefix, indent)
	}
	if len(pos) > 0 {
		text += "\n" + wrapWords(pos, width, indent, indent)
	}
	return text + "\n"
}
func help(cmd string) string {
	g := commands[cmd]
	width := helpWidth()
	text := usage(cmd, width) + "\n" + wrapWords(strings.Fields(description(cmd)), max(11, width), "", "") + "\n"
	pos := strings.Fields(g.operands)
	opts := []string{"-h, --help"}
	for _, key := range strings.Fields(g.required + " " + g.optional) {
		opts = append(opts, option(key))
	}
	group := children[cmd] != ""
	if group {
		pos = []string{choices(cmd)}
	}
	labelWidth := 0
	for _, item := range append(slices.Clone(opts), pos...) {
		labelWidth = max(labelWidth, len(item))
	}
	if group {
		for _, item := range strings.Fields(children[cmd]) {
			labelWidth = max(labelWidth, len(item)+2)
		}
	}
	column := min(24, max(4, width-20), labelWidth+4)
	padding := strings.Repeat(" ", column)
	line := func(left, desc string) string {
		words := strings.Fields(desc)
		wrapped := wrapWords(words, max(11, width-column), "", "")
		if len(left)+2 > column {
			left += "\n" + padding
		} else {
			left += padding[len(left):]
		}
		return left + strings.ReplaceAll(wrapped, "\n", "\n"+padding) + "\n"
	}
	if len(pos) > 0 {
		text += "\npositional arguments:\n"
		for _, p := range pos {
			text += "  " + p + "\n"
		}
	}
	if group {
		for _, c := range strings.Fields(children[cmd]) {
			text += line("    "+c, description(strings.TrimSpace(cmd+" "+c)))
		}
	}
	text += "\noptions:\n" + line("  "+opts[0], "show this help message and exit")
	descs := map[string]string{"--store <dir>": "store directory (or ORCH_STORE)", "--json": "print complete rows as JSON", "--force": "steal an existing store lock"}
	for _, opt := range opts[1:] {
		if d := descs[opt]; cmd == "" && d != "" {
			text += line("  "+opt, d)
		} else {
			text += "  " + opt + "\n"
		}
	}
	return text
}

func pyRepr(s string) string {
	quote := '\''
	if strings.Contains(s, "'") && !strings.Contains(s, `"`) {
		quote = '"'
	}
	var b strings.Builder
	b.WriteRune(quote)
	for i, r := range s {
		if r == utf8.RuneError {
			if _, n := utf8.DecodeRuneInString(s[i:]); n == 1 {
				fmt.Fprintf(&b, `\udc%02x`, s[i])
				continue
			}
		}
		switch r {
		case quote, '\\':
			b.WriteRune('\\')
			b.WriteRune(r)
		case '\t':
			b.WriteString(`\t`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		default:
			if unicode.IsPrint(r) {
				b.WriteRune(r)
			} else if r <= 255 {
				fmt.Fprintf(&b, `\x%02x`, r)
			} else if r <= 65535 {
				fmt.Fprintf(&b, `\u%04x`, r)
			} else {
				fmt.Fprintf(&b, `\U%08x`, r)
			}
		}
	}
	b.WriteRune(quote)
	return b.String()
}

var negative = regexp.MustCompile(`^-[0-9]*\.?[0-9]+(e[+-]?[0-9]+)?$`)

func validate(key, value, label string) error {
	switch key {
	case "forge":
		if value != "gh" && value != "origin" {
			return fmt.Errorf("argument %s: invalid choice: %s (choose from 'gh', 'origin')", label, pyRepr(value))
		}
	case "pr", "prs":
		parts := []string{value}
		if key == "prs" {
			parts = strings.Split(value, ",")
			if slices.Contains(parts, "") {
				return fmt.Errorf("argument %s: requires a comma-separated PR list", label)
			}
		}
		for _, p := range parts {
			n, err := strconv.ParseUint(p, 10, 64)
			if err != nil || n < 1 || n > safeInteger || strconv.FormatUint(n, 10) != p {
				return fmt.Errorf("argument %s: must be a positive integer", label)
			}
		}
	}
	return nil
}

type arguments struct {
	cmd, store        string
	json, force, help bool
	values            values
}

func (a *arguments) consumeGlobalOptions(argv []string) ([]string, error) {
	if len(argv) > 0 && argv[0] == "--" {
		argv = argv[1:]
	}
	tokens := []string{}
	for i := 0; i < len(argv); i++ {
		t := argv[i]
		switch {
		case t == "--":
			return append(tokens, argv[i:]...), nil
		case t == "--json":
			a.json = true
		case t == "--force":
			a.force = true
		case t == "--store":
			i++
			if i == len(argv) {
				return nil, fmt.Errorf("argument --store: expected one argument")
			}
			a.store = argv[i]
		case strings.HasPrefix(t, "--store="):
			a.store = t[len("--store="):]
		default:
			tokens = append(tokens, t)
		}
	}
	return tokens, nil
}

func parse(argv []string) (arguments, error) {
	a := arguments{store: os.Getenv("ORCH_STORE"), values: values{}}
	tokens, err := a.consumeGlobalOptions(argv)
	if err != nil {
		return a, err
	}
	literal := false
	for children[a.cmd] != "" {
		if len(tokens) > 0 && tokens[0] == "--" {
			tokens = tokens[1:]
			literal = true
		}
		if len(tokens) == 0 || !slices.Contains(strings.Fields(children[a.cmd]), tokens[0]) {
			break
		}
		a.cmd = strings.TrimSpace(a.cmd + " " + tokens[0])
		tokens = tokens[1:]
	}
	if literal {
		tokens = append([]string{"--"}, tokens...)
	}
	g := commands[a.cmd]
	options := strings.Fields(g.required + " " + g.optional)
	bound := []string{}
	for i := 0; i < len(tokens); i++ {
		t := tokens[i]
		if t == "--" {
			bound = append(bound, tokens[i:]...)
			break
		}
		if k, ok := strings.CutPrefix(t, "--"); ok && slices.Contains(options, k) && !flag(k) {
			i++
			if i == len(tokens) {
				return a, fmt.Errorf("argument %s: expected one argument", t)
			}
			t += "=" + tokens[i]
		}
		bound = append(bound, t)
	}
	before := bound
	if i := slices.Index(bound, "--"); i >= 0 {
		before = bound[:i]
	}
	if !slices.Contains(before, "--help") && !slices.Contains(before, "-h") {
		for _, t := range before {
			k, _, _ := strings.Cut(t, "=")
			if len(t) > 1 && t[0] == '-' && !(strings.HasPrefix(k, "--") && slices.Contains(options, k[2:])) && k != "--help" && k != "-h" && !negative.MatchString(t) {
				return a, fmt.Errorf("unrecognized arguments: %s", t)
			}
		}
	}
	operands := strings.Fields(g.operands)
	pos := 0
	var extra []string
	literal = false
	lastOperand := false
	for _, t := range bound {
		if !literal {
			if t == "--" {
				literal = true
				if pos == len(operands) && !lastOperand {
					extra = append(extra, t)
				}
				continue
			}
			k, v, has := strings.Cut(t, "=")
			if k == "--help" || k == "-h" {
				if has {
					return a, fmt.Errorf("argument -h/--help: ignored explicit argument %s", pyRepr(v))
				}
				a.help = true
				return a, nil
			}
			if key, ok := strings.CutPrefix(k, "--"); ok && slices.Contains(options, key) {
				lastOperand = false
				if flag(key) && has {
					return a, fmt.Errorf("argument %s: ignored explicit argument %s", k, pyRepr(v))
				}
				if err := validate(key, v, k); err != nil {
					return a, err
				}
				a.values[key] = v
				continue
			}
			if strings.HasPrefix(t, "-") && len(t) > 1 && !negative.MatchString(t) {
				extra = append(extra, t)
				continue
			}
		}
		if pos < len(operands) {
			lastOperand = true
			key := operands[pos]
			pos++
			if err := validate(key, t, key); err != nil {
				return a, err
			}
			a.values[key] = t
		} else if ch := children[a.cmd]; ch != "" {
			names := strings.Fields(ch)
			for i, v := range names {
				names[i] = pyRepr(v)
			}
			label := "action"
			if a.cmd == "" {
				label = "command"
			}
			if literal {
				t = "--"
			}
			return a, fmt.Errorf("argument %s: invalid choice: %s (choose from %s)", label, pyRepr(t), strings.Join(names, ", "))
		} else {
			lastOperand = false
			extra = append(extra, t)
		}
	}
	missing := slices.Clone(operands[pos:])
	for _, k := range strings.Fields(g.required) {
		if _, ok := a.values[k]; !ok {
			missing = append(missing, "--"+k)
		}
	}
	if len(missing) > 0 {
		return a, fmt.Errorf("the following arguments are required: %s", strings.Join(missing, ", "))
	}
	if len(extra) > 0 {
		return a, fmt.Errorf("unrecognized arguments: %s", strings.Join(extra, " "))
	}
	if a.cmd == "frontier set" {
		if _, ok := a.values["repo"]; !ok {
			a.values["repo"] = os.Getenv("ORCH_REPO")
		}
		if _, ok := a.values["forge"]; !ok {
			a.values["forge"] = "gh"
		}
	}
	return a, nil
}
