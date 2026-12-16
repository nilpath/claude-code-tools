package config

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

func digest(s string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(s))) }

// Python parses integers without a float round-trip. Its float repr uses
// fixed notation for decimal exponents [-4,16), retaining the decimal point.
func pythonNumber(n string) string {
	if !strings.ContainsAny(n, ".eE") {
		if n == "-0" {
			return "0"
		}
		return n
	}
	f, _ := strconv.ParseFloat(n, 64)
	scientific := strconv.FormatFloat(f, 'e', -1, 64)
	_, exponent, ok := strings.Cut(scientific, "e")
	if !ok {
		if strings.HasPrefix(n, "-") {
			return "-Infinity"
		}
		return "Infinity"
	}
	e, _ := strconv.Atoi(exponent)
	if e < -4 || e >= 16 {
		return scientific
	}
	s := strconv.FormatFloat(f, 'f', -1, 64)
	if !strings.Contains(s, ".") {
		s += ".0"
	}
	return s
}

type jsonFormat int

const (
	compact jsonFormat = iota
	indented
	hookJSON
)

type jsonWriter struct {
	strings.Builder
	format jsonFormat
}

func pythonJSON(v any, format jsonFormat) (string, error) {
	out := jsonWriter{format: format}
	err := out.value(v, 0)
	return out.String(), err
}

func (out *jsonWriter) quoted(s string) error {
	out.WriteByte('"')
	for len(s) > 0 {
		if len(s) >= 3 && s[0] == 0xed && s[1] >= 0xa0 && s[1] <= 0xbf && s[2]&0xc0 == 0x80 {
			if out.format != hookJSON {
				return fmt.Errorf("cannot encode unpaired Unicode surrogate in UTF-8")
			}
			fmt.Fprintf(out, `\u%04x`, 0xd000|uint16(s[1]&63)<<6|uint16(s[2]&63))
			s = s[3:]
			continue
		}
		r, n := utf8.DecodeRuneInString(s)
		s = s[n:]
		switch r {
		case '"', '\\':
			out.WriteByte('\\')
			out.WriteRune(r)
		case '\b':
			out.WriteString(`\b`)
		case '\f':
			out.WriteString(`\f`)
		case '\n':
			out.WriteString(`\n`)
		case '\r':
			out.WriteString(`\r`)
		case '\t':
			out.WriteString(`\t`)
		default:
			if r < 0x20 {
				fmt.Fprintf(out, `\u%04x`, r)
			} else {
				out.WriteRune(r)
			}
		}
	}
	out.WriteByte('"')
	return nil
}

func (out *jsonWriter) value(v any, depth int) error {
	newline := func(level int) {
		if out.format == indented {
			out.WriteByte('\n')
			out.WriteString(strings.Repeat("  ", level))
		}
	}
	item := func(i int) {
		if i > 0 {
			out.WriteByte(',')
		}
		newline(depth + 1)
	}
	switch x := v.(type) {
	case *dictionary:
		return out.value(x.values, depth)
	case object:
		out.WriteByte('{')
		for i, k := range slices.Sorted(maps.Keys(x)) {
			item(i)
			if err := out.quoted(k); err != nil {
				return err
			}
			out.WriteByte(':')
			if out.format == indented {
				out.WriteByte(' ')
			}
			if err := out.value(x[k], depth+1); err != nil {
				return err
			}
		}
		if len(x) > 0 {
			newline(depth)
		}
		out.WriteByte('}')
	case []any:
		out.WriteByte('[')
		for i, value := range x {
			item(i)
			if err := out.value(value, depth+1); err != nil {
				return err
			}
		}
		if len(x) > 0 {
			newline(depth)
		}
		out.WriteByte(']')
	case string:
		return out.quoted(x)
	case json.Number:
		out.WriteString(pythonNumber(x.String()))
	case int:
		out.WriteString(strconv.Itoa(x))
	case bool:
		out.WriteString(strconv.FormatBool(x))
	case nil:
		out.WriteString("null")
	default:
		// Typed command responses contain only native catalog values. Map
		// them through their JSON field tags before sorting their keys.
		data, err := json.Marshal(v)
		if err != nil {
			return err
		}
		fields, err := decode(data)
		if err != nil {
			return err
		}
		return out.value(fields, depth)
	}
	return nil
}

func (c choice) fields() object {
	m := object{"model": c.Model}
	if c.Effort != "" {
		m["effort"] = c.Effort
	}
	return m
}
func fingerprint(client, role string, seat int, c choice) string {
	// All fields here are validated strings or integers.
	text, _ := pythonJSON(object{"client": client, "role": role, "seat": seat, "config": c.fields()}, compact)
	return digest(text)
}
