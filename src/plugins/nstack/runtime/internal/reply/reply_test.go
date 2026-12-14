package reply

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestHostname(t *testing.T) {
	for _, host := range []string{"git", "localhost:1", "git.corp:65535", "GHE-1.internal:443", "127.0.0.1:8080"} {
		if !validHostname(host) {
			t.Errorf("rejected %q", host)
		}
	}
	for _, host := range []string{"", "--help", "-git.corp", "https://git.corp", "git.corp/api/v3",
		"u@git.corp", "git.corp?q=x", "git.corp#part", "git corp", "git.corp\n", "git.\x00corp",
		"git..corp", "git-.corp", "git.corp:", "git.corp:abc", "git.corp:0", "git.corp:65536",
		"git.corp:-1", "git.corp:+1", "git.corp:1:2", strings.Repeat("a", 64)} {
		if validHostname(host) {
			t.Errorf("accepted %q", host)
		}
	}
}

func TestAttribution(t *testing.T) {
	prefix := banner + ".\n\n"
	old := banner + ", model `old`.\r\n\r\n"
	newModel := "observed-now"
	updated := banner + ", model `" + newModel + "`.\n\n"
	const body = " changes\r\nstay\r\n\r\n"
	for _, tc := range []struct {
		input, want string
		model       *string
	}{
		{prefix + old + body, updated + body, &newModel},
		{updated + body, updated + body, &newModel},
		{updated + body, prefix + body, nil},
		{"🤖 Automated post by `a-person`.\n\n" + body, prefix + "🤖 Automated post by `a-person`.\n\n" + body, nil},
		{banner + ".\nNo blank separator.\n", prefix + banner + ".\nNo blank separator.\n", nil},
	} {
		if got, err := attributedBody(tc.input, tc.model); got != tc.want || err != nil {
			t.Errorf("attributedBody(%q): %q, %v", tc.input, got, err)
		}
	}
	for _, text := range []string{"", " \r\n\t", banner + ".", old + " \r\n"} {
		if _, err := attributedBody(text, nil); err == nil {
			t.Errorf("accepted empty prose: %q", text)
		}
	}
	for _, model := range []string{"", " ", "bad`model", "a\nb", "a\rb", "a\tb", "a\x00b", "a\u2028b", "a\u202eb", "\ue000", "\u0378"} {
		if _, err := attributedBody(body, &model); err == nil {
			t.Errorf("accepted invalid model: %q", model)
		}
	}
}

func TestTimedOutRequest(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("PATH", dir)
	t.Setenv("HOME", dir)
	t.Setenv("LOG", filepath.Join(dir, "calls"))
	gh := "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$LOG\"\nprintf 'partial out'\nprintf 'partial err' >&2\nexec /bin/sleep 120\n"
	if err := os.WriteFile(filepath.Join(dir, "gh"), []byte(gh), 0700); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		method, body string
		want         outcome
	}{{"GET", "", notAttempted}, {"POST", banner + ".\n\nreply", uncertain}} {
		t.Run(tc.method, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(t.Context(), 500*time.Millisecond)
			defer cancel()
			_, _, err := (target{Hostname: "git.internal"}).request(ctx, tc.method, "local", tc.body)
			if err == nil || err.Code != "gh_timeout" || err.outcome != tc.want ||
				err.Stdout != "partial out" || err.Stderr != "partial err" || err.Returncode != -9 {
				t.Fatalf("unexpected timeout: %+v", err)
			}
		})
	}
	calls, err := os.ReadFile(os.Getenv("LOG"))
	if err != nil || string(calls) != "api --hostname git.internal --method GET local\napi --hostname git.internal --method POST local --input -\n" {
		t.Fatalf("unexpected calls: %q, %v", calls, err)
	}
}
