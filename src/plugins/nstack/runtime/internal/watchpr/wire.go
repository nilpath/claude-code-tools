// Package watchpr observes a GitHub pull request or a frozen queue of pull requests.
package watchpr

import (
	"bytes"
	"encoding/json"
	"fmt"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode/utf16"
)

type raw = json.RawMessage

// Keep accepted strings as JSON: GitHub comment bodies and clipped diagnostics
// can contain an unpaired UTF-16 code unit. Decode only for human-readable text.
type text string

func quoted(s string) text {
	b, _ := json.Marshal(s)
	return text(b)
}

func (s text) MarshalJSON() ([]byte, error) {
	if s == "" {
		return []byte("null"), nil
	}
	return []byte(s), nil
}

func (s *text) UnmarshalJSON(b []byte) error {
	if string(b) == "null" {
		*s = ""
	} else if len(b) > 0 && b[0] == '"' {
		*s = text(b)
	} else {
		return fmt.Errorf("expected a string, got %s", b)
	}
	return nil
}

func (s text) String() string {
	var out string
	if s != "" {
		_ = json.Unmarshal([]byte(s), &out)
	}
	return out
}

const jsSpace = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"

func firstLine(s string, limit int) text {
	line, _, found := strings.Cut(s, "\n")
	if found {
		line = strings.TrimSuffix(line, "\r")
	}
	units := utf16.Encode([]rune(line))
	if len(units) <= limit {
		return quoted(line)
	}
	if last := units[limit-1]; last >= 0xd800 && last <= 0xdbff {
		prefix := quoted(string(utf16.Decode(units[:limit-1])))
		return text(fmt.Sprintf(`%s\u%04x"`, string(prefix[:len(prefix)-1]), last))
	}
	return quoted(string(utf16.Decode(units[:limit])))
}

type failure struct {
	Kind      string  `json:"kind"`
	Retryable bool    `json:"retryable"`
	Detail    text    `json:"detail"`
	Code      *int    `json:"code,omitempty"`
	RawValue  *string `json:"rawValue,omitempty"`
}

func (f *failure) Error() string { return f.Detail.String() }

func numberText(n float64) string {
	if n == 0 {
		return "0"
	}
	if math.IsInf(n, 0) || math.IsNaN(n) {
		return "null"
	}
	b, _ := json.Marshal(n)
	return string(b)
}

// Diagnostics include the offending value in input member order, with
// JavaScript number spelling (even for overflow and negative zero).
var tokens = regexp.MustCompile(`"(?:\\.|[^"\\])*"|-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?`)

// Input has already passed JSON validation. Decode Unicode escapes without
// replacing solitary surrogates, which must stay escaped inside the diagnostic.
func diagnosticString(token string) string {
	var s strings.Builder
	for i := 0; i < len(token); {
		if token[i] != '\\' {
			s.WriteByte(token[i])
			i++
			continue
		}
		if token[i+1] != 'u' {
			if token[i+1] == '/' {
				s.WriteByte('/')
			} else {
				s.WriteString(token[i : i+2])
			}
			i += 2
			continue
		}
		unit, _ := strconv.ParseUint(token[i+2:i+6], 16, 16)
		i += 6
		r := rune(unit)
		if utf16.IsSurrogate(r) {
			if strings.HasPrefix(token[i:], `\u`) {
				lo, _ := strconv.ParseUint(token[i+2:i+6], 16, 16)
				if pair := utf16.DecodeRune(r, rune(lo)); pair != '\ufffd' {
					s.WriteRune(pair)
					i += 6
					continue
				}
			}
			fmt.Fprintf(&s, `\u%04x`, r)
		} else if r < 32 || r == '"' || r == '\\' {
			q := quoted(string(r))
			s.WriteString(string(q[1 : len(q)-1]))
		} else {
			s.WriteRune(r)
		}
	}
	return s.String()
}

func valueText(b raw) string {
	var compact bytes.Buffer
	_ = json.Compact(&compact, b)
	return tokens.ReplaceAllStringFunc(compact.String(), func(token string) string {
		if token[0] == '"' {
			return diagnosticString(token)
		}
		n, _ := strconv.ParseFloat(token, 64)
		return numberText(n)
	})
}

// The first invalid field (including absent vs explicit null) is observable.
type reader struct{ err error }

func (r *reader) missing(path string, value raw) {
	if r.err != nil {
		return
	}
	f := &failure{Kind: "missing-key", Retryable: true, Detail: quoted("missing " + path)}
	if value != nil {
		s := valueText(value)
		f.Detail = quoted("invalid " + path + ": " + s)
		f.RawValue = &s
	}
	r.err = f
}
func (r *reader) obj(v raw, path string) map[string]raw {
	var o map[string]raw
	if len(v) == 0 || v[0] != '{' || json.Unmarshal(v, &o) != nil {
		r.missing(path, v)
	}
	return o
}
func (r *reader) list(v raw, path string) []raw {
	var a []raw
	if len(v) == 0 || v[0] != '[' || json.Unmarshal(v, &a) != nil {
		r.missing(path, v)
	}
	return a
}
func (r *reader) at(v raw, keys ...string) raw {
	path := strings.Join(keys, ".")
	for _, k := range keys {
		v = r.obj(v, path)[k]
		if v == nil {
			r.missing(path, nil)
			break
		}
	}
	return v
}
func (r *reader) str(v raw, path string, nullable bool) text {
	if nullable && string(v) == "null" {
		return ""
	}
	if len(v) == 0 || v[0] != '"' {
		r.missing(path, v)
		return ""
	}
	return text(v)
}
func (r *reader) enum(v raw, path string, nullable bool, allowed ...string) text {
	s := r.str(v, path, nullable)
	if s != "" && !slices.Contains(allowed, s.String()) {
		r.missing(path, v)
	}
	return s
}
func (r *reader) boolean(v raw, path string) bool {
	if string(v) != "true" && string(v) != "false" {
		r.missing(path, v)
	}
	return string(v) == "true"
}
func optional(v raw, fallback text) text {
	if len(v) > 0 && v[0] == '"' {
		return text(v)
	}
	return fallback
}
func parseJSON(s, label string) (raw, error) {
	var v raw
	if err := json.Unmarshal([]byte(s), &v); err != nil {
		return nil, &failure{Kind: "json-parse", Retryable: true, Detail: quoted(label + ": " + err.Error())}
	}
	return v, nil
}
