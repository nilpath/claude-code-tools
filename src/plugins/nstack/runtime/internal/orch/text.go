package orch

import (
	"bytes"
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

// POSIX argv and filenames carry bytes. Python's surrogateescape maps each
// undecodable byte to U+DCxx; JSON escapes it, plain UTF-8 output replaces it.
func escapedBytes(s string, quoted bool) string {
	if utf8.ValidString(s) {
		return s
	}
	var b strings.Builder
	for len(s) > 0 {
		r, n := utf8.DecodeRuneInString(s)
		if r == utf8.RuneError && n == 1 && quoted {
			fmt.Fprintf(&b, `\udc%02x`, s[0])
		} else {
			b.WriteRune(r)
		}
		s = s[n:]
	}
	return b.String()
}

func quotedString(s string) (string, error) {
	if utf8.ValidString(s) {
		return encode(s, false)
	}
	var b strings.Builder
	b.WriteByte('"')
	begin := 0
	for i, r := range s {
		if r != utf8.RuneError {
			continue
		}
		if _, n := utf8.DecodeRuneInString(s[i:]); n != 1 {
			continue
		}
		chunk, err := encode(s[begin:i], false)
		if err != nil {
			return "", err
		}
		b.WriteString(chunk[1 : len(chunk)-1])
		fmt.Fprintf(&b, `\udc%02x`, s[i])
		begin = i + 1
	}
	chunk, err := encode(s[begin:], false)
	if err != nil {
		return "", err
	}
	b.WriteString(chunk[1:])
	return b.String(), nil
}

// Match UTF-8 replacement decoding: a truncated but otherwise valid prefix
// consumes one replacement, not one replacement per byte.
func decodeText(b []byte) string {
	if utf8.Valid(b) {
		return string(b)
	}
	var out strings.Builder
	for len(b) > 0 {
		r, n := utf8.DecodeRune(b)
		if r == utf8.RuneError && n == 1 {
			lead := b[0]
			width := 0
			switch {
			case lead >= 0xc2 && lead <= 0xdf:
				width = 2
			case lead >= 0xe0 && lead <= 0xef:
				width = 3
			case lead >= 0xf0 && lead <= 0xf4:
				width = 4
			}
			for n < len(b) && n < width && b[n]&0xc0 == 0x80 {
				if n == 1 && ((lead == 0xe0 && b[n] < 0xa0) || (lead == 0xed && b[n] >= 0xa0) || (lead == 0xf0 && b[n] < 0x90) || (lead == 0xf4 && b[n] >= 0x90)) {
					break
				}
				n++
			}
		}
		out.WriteRune(r)
		b = b[n:]
	}
	return out.String()
}

// Plain output replaces an unpaired UTF-16 surrogate, but JSON must round-trip
// it as an escape. The durable frontier can contain both (including real U+FFFD).
type frontierText struct {
	text   string
	quoted json.RawMessage
}

func (s frontierText) MarshalJSON() ([]byte, error) {
	if s.quoted != nil {
		return s.quoted, nil
	}
	text, err := encode(s.text, false)
	return []byte(text), err
}

func storedText(raw json.RawMessage) (frontierText, bool) {
	var s frontierText
	if len(raw) < 2 || raw[0] != '"' || json.Unmarshal(raw, &s.text) != nil {
		return s, false
	}
	var b strings.Builder
	start := 1
	flush := func(end int) bool {
		var part string
		if json.Unmarshal([]byte(`"`+string(raw[start:end])+`"`), &part) != nil {
			return false
		}
		encoded, err := encode(part, false)
		if err != nil {
			return false
		}
		b.WriteString(encoded[1 : len(encoded)-1])
		return true
	}
	for i := 1; i < len(raw)-1; i++ {
		if raw[i] != '\\' {
			continue
		}
		if raw[i+1] != 'u' {
			i++
			continue
		}
		unit, _ := strconv.ParseUint(string(raw[i+2:i+6]), 16, 16)
		if unit >= 0xd800 && unit <= 0xdfff {
			if unit <= 0xdbff && i+12 <= len(raw) && string(raw[i+6:i+8]) == `\u` {
				next, _ := strconv.ParseUint(string(raw[i+8:i+12]), 16, 16)
				if next >= 0xdc00 && next <= 0xdfff {
					i += 11
					continue
				}
			}
			if !flush(i) {
				return s, false
			}
			fmt.Fprintf(&b, `\u%04x`, unit)
			start = i + 6
		}
		i += 5
	}
	if start != 1 {
		if !flush(len(raw) - 1) {
			return s, false
		}
		s.quoted = json.RawMessage(`"` + b.String() + `"`)
	}
	return s, true
}

func encode(v any, pretty bool) (string, error) {
	var buf bytes.Buffer
	e := json.NewEncoder(&buf)
	e.SetEscapeHTML(false)
	if pretty {
		e.SetIndent("", "  ")
	}
	if err := e.Encode(v); err != nil {
		return "", err
	}
	raw := strings.TrimSuffix(buf.String(), "\n")
	if !strings.Contains(raw, `\u202`) {
		return raw, nil
	}
	var out strings.Builder
	for i := 0; i < len(raw); i++ {
		if raw[i] == '\\' {
			switch {
			case strings.HasPrefix(raw[i:], `\u2028`):
				out.WriteRune('\u2028')
				i += 5
				continue
			case strings.HasPrefix(raw[i:], `\u2029`):
				out.WriteRune('\u2029')
				i += 5
				continue
			default:
				out.WriteByte('\\')
				i++
			}
		}
		out.WriteByte(raw[i])
	}
	return out.String(), nil
}
func orderedJSON(keys []string, value func(int) any) ([]byte, error) {
	var b strings.Builder
	b.WriteByte('{')
	for i, key := range keys {
		if i > 0 {
			b.WriteByte(',')
		}
		k, err := quotedString(key)
		if err != nil {
			return nil, err
		}
		var v string
		switch item := value(i).(type) {
		case string:
			v, err = quotedString(item)
		default:
			v, err = encode(item, false)
		}
		if err != nil {
			return nil, err
		}
		b.WriteString(k)
		b.WriteByte(':')
		b.WriteString(v)
	}
	b.WriteByte('}')
	return []byte(b.String()), nil
}

type counts map[string]any

func (c counts) keys() []string { return slices.SortedFunc(maps.Keys(c), utf16Order) }
func (c counts) MarshalJSON() ([]byte, error) {
	keys := c.keys()
	return orderedJSON(keys, func(i int) any { return c[keys[i]] })
}
func (c counts) String() string {
	parts := []string{}
	for _, k := range c.keys() {
		parts = append(parts, fmt.Sprintf("%s=%v", k, c[k]))
	}
	if len(parts) == 0 {
		return "none"
	}
	return strings.Join(parts, ", ")
}
func count(rows []row, column string) counts {
	result := counts{}
	for _, r := range rows {
		k := r.get(column)
		switch v := result[k].(type) {
		case int:
			result[k] = v + 1
		case string:
			result[k] = v + "1"
		default:
			// The original JS counter inherited Object.prototype.
			switch k {
			case "__proto__":
				continue
			case "constructor", "__defineGetter__", "__defineSetter__", "hasOwnProperty", "__lookupGetter__", "__lookupSetter__", "isPrototypeOf", "propertyIsEnumerable", "toString", "valueOf", "toLocaleString":
				name := k
				if k == "constructor" {
					name = "Object"
				}
				result[k] = "function " + name + "() {\n    [native code]\n}1"
			default:
				result[k] = 1
			}
		}
	}
	return result
}
