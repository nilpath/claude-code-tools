package checkplan

import (
	"strings"
	"testing"
)

func TestReplacementDecoding(t *testing.T) {
	for input, want := range map[string]string{
		"\xc0\xaf":     "\ufffd\ufffd",
		"\xed\xa0\x80": "\ufffd\ufffd\ufffd",
		"\xf0\x9f\x92": "\ufffd",
		"\xe2\x82x":    "\ufffdx",
		"\xc2\xc2\xa0": "\ufffd\u00a0",
	} {
		if got := decode(input); got != want {
			t.Errorf("decode(% x) = %q, want %q", input, got, want)
		}
	}
}

func TestLaneNumberDiagnostics(t *testing.T) {
	var errors []string
	checkLive(block{section{rest: "Ten lanes on `model` at the PR head"}, []line{
		{text: "Lane " + strings.Repeat("9", 310) + ". Save `x` Pass when"},
		{text: "Lane 0001. No screenshot"},
		{text: "Lane 100000000000000012345. Save `x` Pass when"},
		{text: "Lane 1000000000000000000000. Save `x` Pass when"},
	}}, func(_ int, message string) { errors = append(errors, message) })
	want := "lanes are [1,100000000000000016384,1e+21,Infinity], expected 1 to 10\nlane 0001 names no screenshot"
	if got := strings.Join(errors, "\n"); got != want {
		t.Errorf("diagnostics:\n%s\nwant:\n%s", got, want)
	}
}
