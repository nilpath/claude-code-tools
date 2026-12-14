package fetch

import (
	"net/url"
	"slices"
	"testing"
)

func TestEndpointKeepsFileNameOutOfQueryAndFragment(t *testing.T) {
	const path = "skills/some %20 file?draft#2.md"
	target, ok := endpoint("copilot", path)
	if !ok {
		t.Fatal("valid filename rejected")
	}
	u, err := url.Parse(target)
	if err != nil || u.RawQuery != "ref=main" || u.Fragment != "" || u.Path != "repos/nilpath/nilpath-marketplace/contents/dist/copilot/plugins/nstack/"+path {
		t.Fatalf("unexpected endpoint %q: %v", target, err)
	}
}

func TestTokenRemovalDoesNotChangeCaller(t *testing.T) {
	initial := []string{"GH_TOKEN=fixture", "GH_TOKEN_EXTRA=keep", "GITHUB_TOKEN=", "HOME=private"}
	parent := slices.Clone(initial)
	got := withoutTokens(parent)
	if !slices.Equal(got, []string{"GH_TOKEN_EXTRA=keep", "HOME=private"}) || !slices.Equal(initial, parent) {
		t.Fatalf("unexpected child %q or parent %q", got, parent)
	}
}
