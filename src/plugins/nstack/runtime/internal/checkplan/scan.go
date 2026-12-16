package checkplan

import (
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"
)

// The checker uses ECMAScript whitespace, not Unicode White_Space.
const spaces = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
const dot = "[^\r\n\u2028\u2029]"

var (
	openFence  = regexp.MustCompile("^ {0,3}(`{3,}|~{3,})(" + dot + "*)$")
	closeFence = regexp.MustCompile("^ {0,3}(`+|~+)[ \t]*$")
	checkbox   = regexp.MustCompile("^[" + spaces + `]*- \[[ x]\] (` + dot + "*)$")
	blockHead  = regexp.MustCompile(`^\*\*([^*]+)\*\*(` + dot + "*)$")
	inlineCode = regexp.MustCompile("`[^`]*`")
	image      = regexp.MustCompile(`!\[[^]]*\]\([^)]*\)`)
	link       = regexp.MustCompile(`\]\([^)]*\)`)
	colon      = regexp.MustCompile(": [^" + spaces + "]")
)

type line struct {
	n    int
	text string
	code bool
}

func decode(text string) string {
	if utf8.ValidString(text) {
		return text
	}
	var b strings.Builder
	for len(text) > 0 {
		r, n := utf8.DecodeRuneInString(text)
		if r == utf8.RuneError && n == 1 {
			// Replace one malformed sequence, including any valid truncated prefix.
			for n < len(text) && !utf8.FullRuneInString(text[:n+1]) {
				n++
			}
		}
		b.WriteRune(r)
		text = text[n:]
	}
	return b.String()
}

// End-anchored matches accept one final JS line terminator. Literal searches
// and heading detection use the original line instead.
func regexText(s string) string {
	r, n := utf8.DecodeLastRuneInString(s)
	if strings.ContainsRune("\r\n\u2028\u2029", r) {
		return s[:len(s)-n]
	}
	return s
}

func scan(text string) []line {
	raw := strings.Split(decode(text), "\n")
	for i := range raw[:len(raw)-1] {
		raw[i] = strings.TrimSuffix(raw[i], "\r")
	}
	start := 0
	if raw[0] == "---" {
		for i := 1; i < len(raw); i++ {
			if raw[i] == "---" {
				start = i + 1
				break
			}
		}
	}
	lines := make([]line, 0, len(raw)-start)
	fence := ""
	for i, s := range raw[start:] {
		t := regexText(s)
		if fence != "" {
			if m := closeFence.FindStringSubmatch(t); m != nil && strings.HasPrefix(m[1], fence) {
				fence = ""
			}
		} else if m := openFence.FindStringSubmatch(t); m != nil && !(m[1][0] == '`' && strings.Contains(m[2], "`")) {
			fence = m[1]
		}
		lines = append(lines, line{i + start + 1, s, fence != ""})
	}
	return lines
}

type section struct {
	title, rest string
	n           int
	body        []line
}

func sections(lines []line, heading func(string) (string, string, bool)) []section {
	var out []section
	start := 0
	for i, l := range lines {
		if l.code {
			continue
		}
		title, rest, ok := heading(l.text)
		if !ok {
			continue
		}
		if len(out) != 0 {
			out[len(out)-1].body = lines[start:i]
		}
		out = append(out, section{title: title, rest: rest, n: l.n})
		start = i + 1
	}
	if len(out) != 0 {
		out[len(out)-1].body = lines[start:]
	}
	return out
}

func h2(s string) (string, string, bool) {
	title, ok := strings.CutPrefix(s, "## ")
	if !ok {
		return "", "", false
	}
	return strings.Trim(title, spaces), "", true
}

func subBlock(s string) (string, string, bool) {
	m := blockHead.FindStringSubmatch(regexText(s))
	if m == nil || !slices.Contains(blocks, m[1]) {
		return "", "", false
	}
	return m[1], strings.Trim(m[2], spaces), true
}

func boxes(lines []line) []line {
	var out []line
	for _, l := range lines {
		if !l.code {
			if m := checkbox.FindStringSubmatch(regexText(l.text)); m != nil {
				l.text = m[1]
				out = append(out, l)
			}
		}
	}
	return out
}

func bodyText(lines []line) string {
	text := make([]string, len(lines))
	for i, l := range lines {
		text[i] = l.text
	}
	return strings.Join(text, "\n")
}
