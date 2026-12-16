package watchpr

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"
	"unicode/utf16"
)

const fixtures = "../../../../../../tests/plugins/nstack/fixtures/python/watcher"

type object = map[string]any

func decode[T any](t *testing.T, b raw) T {
	t.Helper()
	var v T
	if err := json.Unmarshal(b, &v); err != nil {
		t.Fatalf("%s: %v", b, err)
	}
	return v
}
func encode(t *testing.T, v any) raw {
	t.Helper()
	b, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return b
}
func readFixture(t *testing.T, name string) raw {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(fixtures, name+".json"))
	if err != nil {
		t.Fatal(err)
	}
	return b
}

type oracle struct {
	RuntimeDefaults map[string]raw
	Shared          map[string]raw
	Runtime         []raw
	Pure            []raw
	Parsing         []raw
}

func (o *oracle) expand(t *testing.T, b raw) raw {
	switch b[0] {
	case '[':
		a := decode[[]raw](t, b)
		for i, v := range a {
			a[i] = o.expand(t, v)
		}
		return encode(t, a)
	case '{':
		m := decode[map[string]raw](t, b)
		if ref, ok := m["$ref"]; ok && len(m) == 1 {
			key := decode[string](t, ref)
			v, ok := o.Shared[key]
			if !ok {
				t.Fatalf("unknown shared record %q", key)
			}
			return o.expand(t, v)
		}
		for k, v := range m {
			m[k] = o.expand(t, v)
		}
		return encode(t, m)
	default:
		return b
	}
}
func load(t *testing.T, name string) oracle {
	o := decode[oracle](t, readFixture(t, name))
	for _, group := range [][]raw{o.Runtime, o.Pure, o.Parsing} {
		for i, v := range group {
			group[i] = o.expand(t, v)
		}
	}
	for i, b := range o.Runtime {
		m := decode[map[string]raw](t, b)
		for k, v := range o.RuntimeDefaults {
			if _, ok := m[k]; !ok {
				m[k] = v
			}
		}
		o.Runtime[i] = encode(t, m)
	}
	return o
}

// encoding/json decodes both a lone surrogate and U+FFFD to the same rune.
// Compare the actual code units so replacing one with the other fails replay.
var jsonStringParts = regexp.MustCompile(`\\(?:u[0-9a-fA-F]{4}|.)|[^\\]+`)

func stringUnits(t *testing.T, v raw) []uint16 {
	var out []uint16
	for _, s := range jsonStringParts.FindAllString(string(v[1:len(v)-1]), -1) {
		if strings.HasPrefix(s, `\u`) {
			i, err := strconv.ParseUint(s[2:], 16, 16)
			if err != nil {
				t.Fatal(err)
			}
			out = append(out, uint16(i))
		} else {
			if strings.HasPrefix(s, `\`) {
				s = decode[string](t, raw(`"`+s+`"`))
			}
			out = append(out, utf16.Encode([]rune(s))...)
		}
	}
	return out
}
func same(t *testing.T, got, want raw, path string) {
	t.Helper()
	want = bytes.TrimSpace(want)
	got = bytes.TrimSpace(got)
	if bytes.Equal(got, want) {
		return
	}
	if len(got) == 0 || len(want) == 0 {
		t.Fatalf("%s: got %s want %s", path, got, want)
	}
	switch want[0] {
	case '{':
		if got[0] != '{' {
			t.Fatalf("%s: got %s want %s", path, got, want)
		}
		a, b := decode[map[string]raw](t, got), decode[map[string]raw](t, want)
		if len(a) != len(b) {
			t.Fatalf("%s: got %s want %s", path, got, want)
		}
		for k, v := range b {
			if k == "detail" && string(b["kind"]) == `"json-parse"` {
				prefix, _, _ := strings.Cut(decode[string](t, v), ": ")
				s := decode[string](t, a[k])
				if strings.HasPrefix(s, prefix+": ") && len(s) > len(prefix)+2 {
					continue
				}
			}
			same(t, a[k], v, path+"."+k)
		}
		return
	case '[':
		a, b := decode[[]raw](t, got), decode[[]raw](t, want)
		if len(a) == len(b) && got[0] == '[' {
			for i, v := range b {
				same(t, a[i], v, fmt.Sprintf("%s[%d]", path, i))
			}
			return
		}
	case '"':
		if got[0] == '"' && slices.Equal(stringUnits(t, got), stringUnits(t, want)) {
			return
		}
	default:
		if reflect.DeepEqual(decode[any](t, got), decode[any](t, want)) {
			return
		}
	}
	t.Fatalf("%s: got %s want %s", path, got, want)
}

type replay struct {
	t        *testing.T
	timeline []raw
	steps    []struct {
		Code           int
		Stdout, Stderr string
		Advance        float64
	}
	seconds float64
	pretty  bool
	pending string
}

func (r *replay) now() float64 { return r.seconds }
func (r *replay) observedAt() string {
	return time.Date(2026, 7, 26, 0, 0, 0, 0, time.UTC).Add(time.Duration(r.seconds * float64(time.Second))).Format("2006-01-02T15:04:05.000Z")
}
func (r *replay) record(v object) {
	r.t.Helper()
	if r.pending != "" {
		r.t.Fatal("previous event not flushed")
	}
	r.timeline = append(r.timeline, encode(r.t, v))
}
func (r *replay) sleep(seconds float64) { r.record(object{"sleep": seconds}); r.seconds += seconds }
func (r *replay) run(args ...string) (result, error) {
	r.record(object{"run": args})
	if len(r.steps) == 0 {
		r.t.Fatalf("unexpected command: %v", args)
	}
	s := r.steps[0]
	r.steps = r.steps[1:]
	r.seconds += s.Advance
	return result{s.Code, s.Stdout, s.Stderr}, nil
}
func (r *replay) Write(b []byte) (int, error) {
	if r.pending != "" || !bytes.HasSuffix(b, []byte("\n")) {
		r.t.Fatal("expected one complete event per write")
	}
	r.pending = string(b)
	return len(b), nil
}
func (r *replay) Flush() error {
	s := r.pending
	r.pending = ""
	if s == "" {
		r.t.Fatal("empty flush")
	}
	if r.pretty {
		r.record(object{"text": s})
	} else {
		r.record(object{"event": raw(s)})
	}
	return nil
}
func TestRuntimeOracle(t *testing.T) {
	a, b := load(t, "inputs"), load(t, "expected")
	if len(a.Runtime) != len(b.Runtime) {
		t.Fatal("unpaired runtime cases")
	}
	for i, input := range a.Runtime {
		var test struct {
			Name   string
			Argv   []string
			Pretty bool
			Steps  raw
		}
		if err := json.Unmarshal(input, &test); err != nil {
			t.Fatal(err)
		}
		t.Run(test.Name, func(t *testing.T) {
			var want struct {
				Name     string
				Code     int
				Stderr   string
				Timeline raw
			}
			if err := json.Unmarshal(b.Runtime[i], &want); err != nil {
				t.Fatal(err)
			}
			if test.Name != want.Name {
				t.Fatalf("mismatched case: %s", want.Name)
			}
			r := &replay{t: t, pretty: test.Pretty}
			if err := json.Unmarshal(test.Steps, &r.steps); err != nil {
				t.Fatal(err)
			}
			var errOut bytes.Buffer
			code := command(test.Argv, r, &errOut, r.run, r)
			if code != want.Code || errOut.String() != want.Stderr || len(r.steps) != 0 || r.pending != "" {
				t.Fatalf("exit %d (want %d), stderr %q (want %q), remaining %d, unflushed %q", code, want.Code, errOut.String(), want.Stderr, len(r.steps), r.pending)
			}
			same(t, encode(t, r.timeline), want.Timeline, "timeline")
		})
	}
}
func TestDomainOracle(t *testing.T) {
	a, b := load(t, "inputs"), load(t, "expected")
	if len(a.Pure) != len(b.Pure) {
		t.Fatal("unpaired domain cases")
	}
	for i, input := range a.Pure {
		in := decode[struct {
			Name, Function string
			Args           []raw
		}](t, input)
		t.Run(in.Name, func(t *testing.T) {
			want := decode[struct {
				Name           string
				Value, Failure raw
			}](t, b.Pure[i])
			if want.Name != in.Name {
				t.Fatal(want.Name)
			}
			args := in.Args
			r := reader{}
			var got any
			switch in.Function {
			case "assessGitHubMerge":
				v := decode[struct{ MergeStateStatus, HeadRollupState text }](t, args[0])
				got = assess(v.MergeStateStatus, v.HeadRollupState)
			case "queryBackoffSeconds":
				got = backoff(decode[float64](t, args[0]), decode[int](t, args[1]))
			case "mapRollupNode":
				got = r.rollupNode(args[0])
			case "parseFastCheck":
				got = r.fastCheck(args[0])
			case "parsePullRequest":
				got, r.err = parsePR(args[0], decode[pr](t, args[1]))
			case "parseReviewThreadPage":
				got, r.err = parseThreadPage(args[0])
			case "buildReviewThreads":
				got = buildThreads(decode[[]thread](t, args[0]))
			case "orderStack":
				got, r.err = orderStack(decode[pr](t, args[0]), decode[[]branch](t, args[1]))
			default:
				t.Fatal(in.Function)
			}
			if want.Failure != nil {
				same(t, encode(t, r.err), want.Failure, "failure")
			} else {
				if r.err != nil {
					t.Fatal(r.err)
				}
				same(t, encode(t, got), want.Value, "value")
			}
		})
	}
}
func TestParserOracle(t *testing.T) {
	a, b := load(t, "inputs"), load(t, "expected")
	if len(a.Parsing) != len(b.Parsing) {
		t.Fatal("unpaired parser cases")
	}
	for i, input := range a.Parsing {
		args := decode[[]string](t, input)
		t.Run(fmt.Sprint(args), func(t *testing.T) {
			want := decode[struct {
				Argv    []string
				Options raw
				Code    int
			}](t, b.Parsing[i])
			if !slices.Equal(args, want.Argv) {
				t.Fatal(want.Argv)
			}
			o, err := parseArgs(args)
			if want.Options != nil {
				if err != nil {
					t.Fatal(err)
				}
				same(t, encode(t, o), want.Options, "options")
			} else {
				var out, stderr bytes.Buffer
				code := command(args, &out, &stderr, func(...string) (result, error) { t.Fatal("unexpected subprocess"); return result{}, nil }, nil)
				if code != want.Code || (code == 0 && (!strings.Contains(out.String(), "JSON (NDJSON while polling)") || stderr.Len() != 0)) ||
					(code != 0 && (out.Len() != 0 || !strings.Contains(stderr.String(), "error:"))) {
					t.Fatalf("exit %d, %q, %q", code, out.String(), stderr.String())
				}
			}
		})
	}
}
func TestTimerOracle(t *testing.T) {
	v := decode[struct {
		Cases []struct{ Seconds, ExpectedSleepSeconds float64 }
	}](t, readFixture(t, "timers"))
	for _, c := range v.Cases {
		if got := timerDelay(c.Seconds).Seconds(); got != c.ExpectedSleepSeconds {
			t.Errorf("%v: got %v want %v", c.Seconds, got, c.ExpectedSleepSeconds)
		}
	}
}
