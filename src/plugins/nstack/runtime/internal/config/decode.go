package config

import (
	"bytes"
	"encoding/json"
	"fmt"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf16"
	"unicode/utf8"
)

// The previous helper used json.loads: error offsets count code points, an
// integer never passes through float64, and NaN and signed infinities are
// accepted in opaque records. encoding/json alone loses some of these values.
type decoder struct {
	b []byte
	i int
}

// Validation reports the first bad role in input order. Persistence uses
// sorted keys instead. Keep both views, including last-value-wins duplicates.
type dictionary struct {
	values object
	keys   []string
}

func fields(v any) object {
	if d, ok := v.(*dictionary); ok {
		return d.values
	}
	m, _ := v.(object)
	return m
}

func decode(data []byte) (any, error) {
	if !utf8.Valid(data) {
		return nil, fmt.Errorf("invalid UTF-8")
	}
	d := decoder{b: data}
	v, err := d.value(0)
	if err == nil {
		d.next()
		if d.i < len(d.b) {
			err = d.problem("Extra data", d.i)
		}
	}
	return v, err
}
func (d *decoder) problem(message string, offset int) error {
	prefix := d.b[:offset]
	line := bytes.Count(prefix, []byte("\n")) + 1
	column := utf8.RuneCount(prefix[bytes.LastIndexByte(prefix, '\n')+1:]) + 1
	return fmt.Errorf("%s: line %d column %d (char %d)", message, line, column, utf8.RuneCount(prefix))
}
func (d *decoder) next() byte {
	for d.i < len(d.b) {
		b := d.b[d.i]
		if b != ' ' && b != '\t' && b != '\n' && b != '\r' {
			return b
		}
		d.i++
	}
	return 0
}

var numberToken = regexp.MustCompile(`^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?`)

func (d *decoder) value(depth int) (any, error) {
	if depth >= 1000 {
		return nil, fmt.Errorf("maximum recursion depth exceeded while decoding JSON")
	}
	switch d.next() {
	case '{', '[':
		isObject := d.b[d.i] == '{'
		close := byte(']')
		var result any = []any{}
		if isObject {
			close = '}'
			result = &dictionary{values: object{}}
		}
		d.i++
		if d.next() == close {
			d.i++
			return result, nil
		}
		for {
			key := ""
			if isObject {
				if d.next() != '"' {
					return nil, d.problem("Expecting property name enclosed in double quotes", d.i)
				}
				var err error
				key, err = d.string()
				if err != nil {
					return nil, err
				}
				if d.next() != ':' {
					return nil, d.problem("Expecting ':' delimiter", d.i)
				}
				d.i++
			}
			v, err := d.value(depth + 1)
			if err != nil {
				return nil, err
			}
			if isObject {
				dict := result.(*dictionary)
				if _, ok := dict.values[key]; !ok {
					dict.keys = append(dict.keys, key)
				}
				dict.values[key] = v
			} else {
				result = append(result.([]any), v)
			}
			switch d.next() {
			case close:
				d.i++
				return result, nil
			case ',':
				d.i++
			default:
				return nil, d.problem("Expecting ',' delimiter", d.i)
			}
		}
	case '"':
		return d.string()
	}
	for _, name := range []string{"null", "true", "false", "NaN", "Infinity", "-Infinity"} {
		if bytes.HasPrefix(d.b[d.i:], []byte(name)) {
			d.i += len(name)
			switch name {
			case "null":
				return nil, nil
			case "true":
				return true, nil
			case "false":
				return false, nil
			}
			return json.Number(name), nil
		}
	}
	if n := numberToken.Find(d.b[d.i:]); n != nil {
		d.i += len(n)
		return json.Number(n), nil
	}
	return nil, d.problem("Expecting value", d.i)
}

func (d *decoder) codeUnit() (rune, error) {
	start := d.i
	if start+5 <= len(d.b) {
		value, err := strconv.ParseUint(string(d.b[start+1:start+5]), 16, 16)
		if err == nil {
			d.i += 5
			return rune(value), nil
		}
	}
	return 0, d.problem(`Invalid \uXXXX escape`, start)
}
func (d *decoder) string() (string, error) {
	start := d.i
	d.i++
	var text strings.Builder
	for d.i < len(d.b) {
		ch := d.b[d.i]
		d.i++
		switch {
		case ch == '"':
			return text.String(), nil
		case ch < ' ':
			return "", d.problem("Invalid control character at", d.i-1)
		case ch != '\\':
			text.WriteByte(ch)
		default:
			if d.i == len(d.b) {
				return "", d.problem("Unterminated string starting at", start)
			}
			if d.b[d.i] == 'u' {
				r, err := d.codeUnit()
				if err != nil {
					return "", err
				}
				if utf16.IsSurrogate(r) {
					next := d.i
					if bytes.HasPrefix(d.b[next:], []byte(`\u`)) {
						d.i++
						lo, err := d.codeUnit()
						if err != nil {
							return "", err
						}
						if pair := utf16.DecodeRune(r, lo); pair != utf8.RuneError {
							text.WriteRune(pair)
							continue
						}
						d.i = next
					}
					// Preserve the code unit internally. Hook JSON can escape
					// it; UTF-8 settings writes must fail rather than replace it.
					text.Write([]byte{0xed, byte(0x80 | (r>>6)&63), byte(0x80 | r&63)})
					continue
				}
				text.WriteRune(r)
				continue
			}
			i := strings.IndexByte(`"\/bfnrt`, d.b[d.i])
			if i < 0 {
				return "", d.problem(`Invalid \escape`, d.i-1)
			}
			text.WriteByte("\"\\/\b\f\n\r\t"[i])
			d.i++
		}
	}
	return "", d.problem("Unterminated string starting at", start)
}
