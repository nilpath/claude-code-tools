package config

import (
	"fmt"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode"
)

func pySpace(r rune) bool { return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f) }

var lines = regexp.MustCompile(`\r\n|[\n\r\v\f\x1c-\x1e\x{85}\x{2028}\x{2029}]`)

const spaces = `\s\p{Z}\x0b\x1c-\x1f\x{85}`

var marker = regexp.MustCompile(`^\[nstack role=([a-z0-9-]+)(?:[` + spaces + `]+seat=([^\]` + spaces + `]+))?\]`)

func (h harness) findMarker(args object) []string {
	for _, key := range h.markers {
		text, _ := args[key].(string)
		line := strings.TrimLeftFunc(text, pySpace)
		if end := lines.FindStringIndex(line); end != nil {
			line = line[:end[0]]
		}
		if match := marker.FindStringSubmatch(line); match != nil {
			return match
		}
	}
	return nil
}
func (h harness) spawn(tool string) bool {
	return slices.Contains(h.tools, tool) || h.id == "codex" && strings.HasSuffix(tool, "spawn_agent")
}
func arg(fields object, first, second string) any {
	if v, ok := fields[first]; ok {
		return v
	}
	return fields[second]
}
func arguments(v any) (object, error) {
	if text, ok := v.(string); ok {
		parsed, err := decode([]byte(text))
		if err != nil {
			return nil, err
		}
		v = parsed
	}
	return fields(v), nil
}
func agentName(s string) string { return s[strings.LastIndex(s, ":")+1:] }
func managedAgent(s string) bool {
	name := agentName(s)
	return name == "nstack-agent" || name == "nstack-reader"
}

type managedCall struct {
	role role
	seat int
	args object
}

// Neither pass-through nor syntactically denied launches need settings I/O.
func (h harness) classify(args object) (*managedCall, string) {
	m := h.findMarker(args)
	agent, _ := args[h.agentKey].(string)
	if m == nil {
		if managedAgent(agent) {
			return nil, fmt.Sprintf("Launches of %s need an nstack marker such as [nstack role=implementer seat=1] at the start of the description, so the configured model can be applied.", agent)
		}
		return nil, ""
	}
	id, number := m[1], m[2]
	if number == "" {
		number = "1"
	}
	if strings.Trim(number, "0123456789") != "" {
		return nil, fmt.Sprintf("nstack marker seat must be a number, got '%s'.", number)
	}
	r, ok := roles[id]
	if !ok {
		return nil, fmt.Sprintf("Unknown nstack role '%s'. Known roles: %s.", id, strings.Join(roleIDs, ", "))
	}
	if len(number) > maxDecimalDigits {
		return nil, "nstack marker seat is too large to be a seat number."
	}
	number = strings.TrimLeft(number, "0")
	if number == "" {
		number = "0"
	}
	n, err := strconv.Atoi(number)
	if err != nil || n < 1 || n > r.max {
		return nil, fmt.Sprintf("nstack role %s: seat %s does not exist.", id, number)
	}
	if agent != "" && !managedAgent(agent) {
		return nil, fmt.Sprintf("nstack role %s must run on the %s agent, not '%s'. Launch %s with the same marker.", id, r.agent(), agent, r.agent())
	}
	if agent == "" && h.id != "codex" {
		return nil, fmt.Sprintf("nstack role %s must run on the %s agent; set %s to it.", id, r.agent(), h.agentKey)
	}
	if _, ok := args[h.promptKey].(string); !ok {
		return nil, fmt.Sprintf("nstack launch has no '%s' text to carry the brief.", h.promptKey)
	}
	return &managedCall{r, n, args}, ""
}
func effortLabel(c choice) string {
	if c.Effort == "" {
		return "default"
	}
	return c.Effort
}
func (s settings) rewrite(call *managedCall, c choice, source string) object {
	a, r := call.args, call.role
	agent, _ := a[s.agentKey].(string)
	a[s.agentKey] = agent[:strings.LastIndex(agent, ":")+1] + r.agent()
	delete(a, "model")
	if c.Model != "inherit" {
		a["model"] = c.Model
	}
	if s.id != "claude" {
		delete(a, "reasoning_effort")
		if c.Effort != "" {
			a["reasoning_effort"] = c.Effort
		}
	}
	kept := slices.DeleteFunc(lines.Split(a[s.promptKey].(string), -1), func(l string) bool { return strings.HasPrefix(l, "[nstack-hook]") })
	brief := strings.TrimRightFunc(strings.Join(kept, "\n"), pySpace)
	footer := fmt.Sprintf("[nstack-hook] role=%s seat=%d agent=%s model=%s effort=%s source=%s\n", r.id, call.seat, r.agent(), c.Model, effortLabel(c), source)
	if !r.reader {
		footer += "[nstack-hook] Read first: " + s.root + "/skills/nstack-flow/SKILL.md\n"
	}
	a[s.promptKey] = brief + "\n\n" + footer
	return a
}
func (h harness) decision(args object, reason string) object {
	if args == nil && reason == "" {
		return nil
	}
	out := object{}
	if reason != "" {
		out["permissionDecision"], out["permissionDecisionReason"] = "deny", reason
	} else {
		out["permissionDecision"] = "allow"
		if h.id == "copilot" {
			out["modifiedArgs"] = args
		} else {
			out["updatedInput"] = args
		}
	}
	if h.id == "copilot" {
		return out
	}
	out["hookEventName"] = "PreToolUse"
	return object{"hookSpecificOutput": out}
}
func (s settings) hook(payload any) object {
	event := fields(payload)
	tool, _ := arg(event, "toolName", "tool_name").(string)
	if !s.spawn(tool) {
		return nil
	}
	args, err := arguments(arg(event, "toolArgs", "tool_input"))
	if err != nil || args == nil {
		return nil
	}
	call, reason := s.classify(args)
	if call == nil {
		return s.decision(nil, reason)
	}
	var o overrides
	if err = s.locate(); err == nil {
		_, o, err = s.saved()
	}
	if err != nil {
		if p, ok := err.(*problem); ok {
			reason = strings.TrimSpace(p.Message + " " + p.Repair)
		} else {
			reason = fmt.Sprintf("nstack hook error for role %s: %v", call.role.id, err)
		}
		return s.decision(nil, reason)
	}
	seats, source := s.effective(o, call.role)
	if call.seat > len(seats) {
		return s.decision(nil, fmt.Sprintf("nstack role %s has %d seat(s); seat %d does not exist.", call.role.id, len(seats), call.seat))
	}
	return s.decision(s.rewrite(call, seats[call.seat-1], source), "")
}
func (s settings) sessionStart() object {
	if err := s.locate(); err != nil {
		return nil
	}
	_, o, err := s.saved()
	var context string
	if err != nil {
		if _, ok := err.(*problem); !ok {
			return nil
		}
		context = "nstack: the model configuration is invalid (" + err.Error() + "). Run setup-nstack before delegating."
	} else {
		var parts []string
		for _, r := range catalog {
			if r.max == 1 {
				continue
			}
			seats, _ := s.effective(o, r)
			var listed []string
			for i, c := range seats {
				listed = append(listed, strings.TrimSuffix(fmt.Sprintf("%d: %s %s", i+1, c.Model, c.Effort), " "))
			}
			noun := "seats"
			if len(seats) == 1 {
				noun = "seat"
			}
			parts = append(parts, fmt.Sprintf("%s %d %s (%s)", r.id, len(seats), noun, strings.Join(listed, ", ")))
		}
		context = "nstack panels (reference for nstack skills; no action needed): " + strings.Join(parts, "; ") + "."
	}
	out := object{"additionalContext": context}
	if s.id == "copilot" {
		return out
	}
	out["hookEventName"] = "SessionStart"
	return object{"hookSpecificOutput": out}
}
