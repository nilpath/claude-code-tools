package config

import (
	"encoding/json"
	"fmt"
	"maps"
	"regexp"
	"slices"
	"strings"
	"unicode"
)

type object = map[string]any

type role struct {
	id, description, tier string
	min, max              int
	reader                bool
}

func (r role) agent() string {
	if r.reader {
		return "nstack-reader"
	}
	return "nstack-agent"
}

var catalog = []role{
	{"how-explorer", "Traces one angle of a subsystem for the how skill.", "fast", 1, 1, true},
	{"how-explainer", "Writes the how skill's architectural explanation.", "strong", 1, 1, true},
	{"why-investigator", "Gathers evidence from one source category for the why skill.", "fast", 1, 1, false},
	{"why-synthesizer", "Synthesizes why-investigator findings into a cited answer.", "strong", 1, 1, false},
	{"swarm-worker", "Completes one slice or race arm of a swarm.", "fast", 1, 1, false},
	{"candidate-graft-runner", "Produces one independent candidate for candidate-graft.", "panel", 2, 6, false},
	{"candidate-graft-judge", "Cross-judges candidate-graft candidates; one pool seat is used per run.", "judge", 1, 6, true},
	{"architect-runner", "Produces one candidate design package for architect.", "panel", 2, 6, false},
	{"review-panel-reviewer", "Reviews a change independently for review-panel.", "panel", 2, 6, true},
	{"implementer", "Routine implementation and helper briefs in playbook steps.", "fast", 1, 1, false},
	{"implementer-hard", "The hardest changes: cross-cutting design, concurrency, subtle algorithms.", "strong", 1, 1, false},
	{"judgment", "Judgment and prose briefs: analysis, second opinions, pull request text.", "strong", 1, 1, false},
}

var roles = map[string]role{}
var roleIDs []string

func init() {
	for _, r := range catalog {
		roles[r.id] = r
		roleIDs = append(roleIDs, r.id)
	}
}

type choice struct {
	Model  string `json:"model"`
	Effort string `json:"effort,omitempty"`
}

type harness struct {
	id, name, manifest, note         string
	efforts, aliases, tools, markers []string
	agentKey, promptKey              string
	defaults                         map[string][]choice
}

// Manifest order is the installed distribution detection precedence.
var clients = []harness{
	{"claude", "Claude Code", ".claude-plugin/plugin.json", "Claude Code accepts only the aliases sonnet, opus, haiku, and fable per launch, and no per-launch effort.",
		[]string{}, []string{"sonnet", "opus", "haiku", "fable"}, []string{"Agent", "Task"}, []string{"description", "prompt"}, "subagent_type", "prompt",
		map[string][]choice{"fast": {{"sonnet", ""}}, "strong": {{"opus", ""}}, "panel": {{"opus", ""}, {"sonnet", ""}}, "judge": {{"opus", ""}, {"sonnet", ""}}}},
	{"codex", "Codex", ".codex-plugin/plugin.json", "Use model ids your Codex account can select. Allowed effort levels depend on the model.",
		[]string{"minimal", "low", "medium", "high", "xhigh", "max", "ultra"}, nil, []string{"spawn_agent", "Agent"}, []string{"message"}, "agent_type", "message",
		map[string][]choice{"fast": {{"gpt-5.6-luna", "medium"}}, "strong": {{"gpt-5.6-sol", "high"}}, "panel": {{"gpt-5.6-sol", "high"}, {"gpt-5.6-terra", "high"}}, "judge": {{"gpt-5.6-sol", "high"}}}},
	{"copilot", "GitHub Copilot CLI", "plugin.json", "Use model ids as Copilot lists them (for example claude-opus-5.5). Allowed effort levels depend on the model.",
		[]string{"low", "medium", "high", "xhigh", "max"}, nil, []string{"task"}, []string{"description", "prompt"}, "agent_type", "prompt",
		map[string][]choice{"fast": {{"claude-sonnet-5", "medium"}}, "strong": {{"claude-opus-5.5", "high"}}, "panel": {{"claude-opus-5.5", "high"}, {"gpt-6.1-sol", "high"}}, "judge": {{"gpt-6.1-sol", "high"}, {"claude-opus-5.5", "high"}}}},
}

type problem struct {
	Code    string `json:"code"`
	Message string `json:"message"`
	Repair  string `json:"repair"`
	PlanID  string `json:"plan_id,omitempty"`
}

func (p *problem) Error() string { return p.Message }
func issue(code, message, repair string) *problem {
	return &problem{Code: code, Message: message, Repair: repair}
}
func invalid(format string, args ...any) error {
	return issue("invalid_config", fmt.Sprintf(format, args...), "Correct the role choices and preview again.")
}

var modelID = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$`)

func extraKeys(m object, allowed ...string) []string {
	return slices.DeleteFunc(slices.Sorted(maps.Keys(m)), func(k string) bool { return slices.Contains(allowed, k) })
}
func quotedList(keys []string) string {
	quoted := make([]string, len(keys))
	for i, k := range keys {
		quoted[i] = reprString(k)
	}
	return "[" + strings.Join(quoted, ", ") + "]"
}

func reprString(s string) string {
	quote := '\''
	if strings.ContainsRune(s, '\'') && !strings.ContainsRune(s, '"') {
		quote = '"'
	}
	var out strings.Builder
	out.WriteRune(quote)
	for _, r := range s {
		switch {
		case r == '\\' || r == quote:
			out.WriteByte('\\')
			out.WriteRune(r)
		case r == '\n':
			out.WriteString(`\n`)
		case r == '\r':
			out.WriteString(`\r`)
		case r == '\t':
			out.WriteString(`\t`)
		case unicode.IsPrint(r):
			out.WriteRune(r)
		case r <= 0xff:
			fmt.Fprintf(&out, `\x%02x`, r)
		case r <= 0xffff:
			fmt.Fprintf(&out, `\u%04x`, r)
		default:
			fmt.Fprintf(&out, `\U%08x`, r)
		}
	}
	out.WriteRune(quote)
	return out.String()
}
func repr(v any) string {
	if s, ok := v.(string); ok {
		return reprString(s)
	}
	return pythonStr(v)
}
func pythonStr(v any) string {
	switch x := v.(type) {
	case nil:
		return "None"
	case bool:
		if x {
			return "True"
		}
		return "False"
	case json.Number:
		s := pythonNumber(x.String())
		switch s {
		case "NaN":
			return "nan"
		case "Infinity":
			return "inf"
		case "-Infinity":
			return "-inf"
		}
		return s
	case []any:
		parts := make([]string, len(x))
		for i, item := range x {
			parts[i] = repr(item)
		}
		return "[" + strings.Join(parts, ", ") + "]"
	case *dictionary:
		parts := make([]string, len(x.keys))
		for i, k := range x.keys {
			parts[i] = reprString(k) + ": " + repr(x.values[k])
		}
		return "{" + strings.Join(parts, ", ") + "}"
	default:
		return fmt.Sprint(v)
	}
}
func (h harness) parseChoice(raw any, label string) (choice, error) {
	m := fields(raw)
	if s, isString := raw.(string); isString {
		m = object{"model": s}
	}
	if m == nil {
		return choice{}, invalid("%s: expected an object with 'model' (and optional 'effort').", label)
	}
	if keys := extraKeys(m, "model", "effort"); len(keys) > 0 {
		return choice{}, invalid("%s: unknown keys %s.", label, quotedList(keys))
	}
	model, _ := m["model"].(string)
	if model == "" {
		return choice{}, invalid("%s: 'model' is required and must be a non-empty string.", label)
	}
	if model != "inherit" && h.aliases != nil && !slices.Contains(h.aliases, model) {
		return choice{}, invalid("%s: %s only accepts %s, or 'inherit', per launch; got '%s'.", label, h.name, strings.Join(h.aliases, ", "), model)
	}
	if !modelID.MatchString(model) {
		return choice{}, invalid("%s: '%s' is not a valid model id. Use the client's exact id, or 'inherit'.", label, model)
	}
	effort, _ := m["effort"].(string)
	if v := m["effort"]; v != nil {
		if len(h.efforts) == 0 {
			return choice{}, invalid("%s: %s has no per-launch reasoning effort; remove 'effort'.", label, h.name)
		}
		if !slices.Contains(h.efforts, effort) {
			return choice{}, invalid("%s: effort '%s' is not one of %s for %s.", label, pythonStr(v), quotedList(h.efforts), h.name)
		}
	}
	return choice{model, effort}, nil
}

func (h harness) parseSeats(r role, raw any) ([]choice, error) {
	items, array := raw.([]any)
	if !array {
		items = []any{raw}
	}
	where := h.id + "." + r.id
	seats := make([]choice, 0, len(items))
	for i, item := range items {
		label := where
		if r.max > 1 {
			label = fmt.Sprintf("%s[%d]", where, i+1)
		}
		c, err := h.parseChoice(item, label)
		if err != nil {
			return nil, err
		}
		seats = append(seats, c)
	}
	if r.max == 1 && len(seats) != 1 {
		return nil, invalid("%s: this role takes a single seat.", where)
	}
	if len(seats) < r.min || len(seats) > r.max {
		return nil, invalid("%s: needs %d to %d seats, got %d.", where, r.min, r.max, len(seats))
	}
	return seats, nil
}

type overrides map[string][]choice

func (h harness) effective(o overrides, r role) ([]choice, string) {
	if seats, ok := o[r.id]; ok {
		return seats, "override"
	}
	return h.defaults[r.tier], "default"
}
