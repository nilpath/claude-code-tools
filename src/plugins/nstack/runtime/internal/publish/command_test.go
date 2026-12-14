package publish

import (
	"bytes"
	"strings"
	"testing"
)

func TestUsageDoesNotPublish(t *testing.T) {
	for _, tt := range []struct {
		args []string
		code int
		text string
	}{
		{[]string{"--help"}, 0, "verified draft"},
		{nil, 2, "required: --base, --title, --body-file"},
		{[]string{"--base", "--title"}, 2, "expected one argument"},
		{[]string{"--b", "main"}, 2, "ambiguous option"},
	} {
		var out, diag bytes.Buffer
		if got := Run(tt.args, nil, &out, &diag); got != tt.code {
			t.Fatalf("%v: exit %d, want %d", tt.args, got, tt.code)
		}
		if tt.code == 0 {
			out, diag = diag, out
		}
		if out.Len() != 0 || !strings.Contains(diag.String(), tt.text) {
			t.Errorf("%v: wrong streams: %q, %q", tt.args, out.String(), diag.String())
		}
	}
}
