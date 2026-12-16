package reply

import (
	"encoding/json/jsontext"
	"errors"
	"fmt"
	"regexp"
	"strings"
	"unicode"
	"unicode/utf16"
	"unicode/utf8"
)

const banner = "🤖 Automated post by `nstack`"

var leadingBanner = regexp.MustCompile("^" + regexp.QuoteMeta(banner) + "(?:, model `([^`\r\n]+)`)?\\.(?:\r?\n\r?\n|\r?\n?$)")

func nonblank(s string) bool {
	return strings.TrimFunc(s, func(r rune) bool {
		return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f)
	}) != ""
}

func validModel(s string) bool {
	return utf8.ValidString(s) && nonblank(s) && !strings.ContainsRune(s, '`') &&
		strings.IndexFunc(s, func(r rune) bool {
			return unicode.Is(unicode.C, r) || r == '\u2028' || r == '\u2029'
		}) < 0
}

func attributedBody(text string, model *string) (string, error) {
	prefix := banner
	if model != nil {
		if !validModel(*model) {
			return "", errors.New("Model must be nonblank and contain no controls, newlines or backticks.")
		}
		prefix += ", model `" + *model + "`"
	}
	for {
		match := leadingBanner.FindStringSubmatch(text)
		if match == nil || (match[1] != "" && !validModel(match[1])) {
			break
		}
		text = text[len(match[0]):]
	}
	if !nonblank(text) {
		return "", errors.New("Reply body must contain nonblank prose beyond its attribution banner.")
	}
	return prefix + ".\n\n" + text, nil
}

func quote(s string) string {
	b, _ := jsontext.AppendQuote(nil, s) // Body and model were validated as UTF-8.
	return string(b)
}

func asciiJSON(text string) string {
	var b strings.Builder
	for _, r := range text {
		switch {
		case r < 127:
			b.WriteByte(byte(r))
		case r <= 0xffff:
			fmt.Fprintf(&b, `\u%04x`, r)
		default:
			hi, lo := utf16.EncodeRune(r)
			fmt.Fprintf(&b, `\u%04x\u%04x`, hi, lo)
		}
	}
	return b.String()
}
