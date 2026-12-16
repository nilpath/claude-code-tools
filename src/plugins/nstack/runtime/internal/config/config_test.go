package config

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestCatalogDefaults(t *testing.T) {
	for _, h := range clients {
		for _, r := range catalog {
			seats := h.defaults[r.tier]
			if len(seats) < r.min || len(seats) > r.max {
				t.Fatalf("%s.%s: invalid default seat count %d", h.id, r.id, len(seats))
			}

			for _, c := range seats {
				if got, err := h.parseChoice(c.fields(), r.id); err != nil || got != c {
					t.Fatalf("%s.%s: invalid default %+v: %v", h.id, r.id, c, err)
				}
			}
		}
	}
}

func TestCanonicalLegacyNumbersAndStrings(t *testing.T) {
	raw := `{"z": [1.0,1e15,1e16,1e-4,1e-5,-0,-0.0,1e500,NaN,-Infinity,123456789012345678901234567890],"a":"\\u2028, \u2028, \ud83d\udea6, <&>"}`
	want := `{"a":"\\u2028, ` + "\u2028" + `, 🚦, <&>","z":[1.0,1000000000000000.0,1e+16,0.0001,1e-05,0,-0.0,Infinity,NaN,-Infinity,123456789012345678901234567890]}`
	v, err := decode([]byte(raw))
	if err != nil {
		t.Fatal(err)
	}
	got, err := pythonJSON(v, compact)
	if err != nil || got != want {
		t.Fatalf("%s, %v; want %s", got, err, want)
	}
	v, err = decode([]byte(`"x\ud800y"`))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := pythonJSON(v, indented); err == nil {
		t.Fatal("unpaired surrogate silently written to UTF-8 settings")
	}
	if got, err := pythonJSON(v, hookJSON); err != nil || got != `"x\ud800y"` {
		t.Fatalf("hook lost unpaired surrogate: %s (%v)", got, err)
	}
}

func TestJSONDiagnosticsCountCharacters(t *testing.T) {
	for _, tt := range []struct{ input, want string }{
		{`{"雪":true,}`, "Expecting property name enclosed in double quotes: line 1 column 11 (char 10)"},
		{"[\n  1,\n]", "Expecting value: line 3 column 1 (char 7)"},
		{`null x`, "Extra data: line 1 column 6 (char 5)"},
		{`"\u002x"`, `Invalid \uXXXX escape: line 1 column 3 (char 2)`},
	} {
		if _, err := decode([]byte(tt.input)); err == nil || err.Error() != tt.want {
			t.Errorf("%s: %v; want %s", tt.input, err, tt.want)
		}
	}
}

func TestHookReadErrorsKeepFailurePolicies(t *testing.T) {
	for _, cmd := range []string{"hook", "session-start", "post-tool-failure"} {
		t.Run(cmd, func(t *testing.T) {
			// A Go test binary is outside an installed plugin tree.
			var out, diagnostic strings.Builder
			status := Run([]string{cmd}, strings.NewReader(`{}`), &out, &diagnostic)
			if cmd == "post-tool-failure" {
				if status != 1 || out.Len() != 0 || !strings.Contains(diagnostic.String(), "Cannot find an nstack plugin manifest") {
					t.Fatalf("%d %q %q", status, out.String(), diagnostic.String())
				}
			} else if status != 0 || out.Len() != 0 || diagnostic.Len() != 0 {
				t.Fatalf("%d %q %q", status, out.String(), diagnostic.String())
			}
		})
	}
}
func TestFailedReplaceLeavesNoTempFile(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "models.json")
	if err := os.Mkdir(path, 0700); err != nil {
		t.Fatal(err)
	}
	if err := atomicWrite(path, "new contents"); err == nil {
		t.Fatal("rename over a directory succeeded")
	}
	files, err := os.ReadDir(dir)
	if err != nil || len(files) != 1 || !files[0].IsDir() || files[0].Name() != "models.json" {
		t.Fatalf("failed replace left %v: %v", files, err)
	}
}
