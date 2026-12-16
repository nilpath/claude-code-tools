package orch

import (
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"maps"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

type summary struct {
	Units      counts   `json:"unitStates"`
	Ledger     counts   `json:"ledgerVerdicts"`
	Generation int64    `json:"frontierGeneration"`
	Gates      []string `json:"openGateIds"`
}
type report struct {
	Units    []row    `json:"units"`
	Ledger   []row    `json:"ledger"`
	Frontier frontier `json:"frontier"`
	Gates    []gate   `json:"gates"`
	Summary  summary  `json:"summary"`
	Changed  string   `json:"changed"`
}

func (r *report) compact() string {
	s := r.Summary
	ids := s.Gates
	suffix := ""
	if len(ids) > 0 {
		suffix = "; ids=" + strings.Join(ids[:min(4, len(ids))], ",")
	}
	if len(ids) > 4 {
		suffix += fmt.Sprintf(",+%d more", len(ids)-4)
	}
	return fmt.Sprintf("counts: units=%d; states=%s; ledger=%s\nchanged: %s\ngates open: %d%s", len(r.Units), s.Units, s.Ledger, r.Changed, len(ids), suffix)
}

var summaryMarker = regexp.MustCompile(`<!-- orch-summary ([^\r\n\x{2028}\x{2029}]+) -->`)

func changed(raw string, after summary) string {
	match := summaryMarker.FindStringSubmatch(raw)
	if match == nil {
		return "first render"
	}
	v, _ := parseJSON(match[1])
	before, _ := v.(map[string]any)
	gen, okGen := before["frontierGeneration"].(json.Number)
	ids, okIDs := before["openGateIds"].([]any)
	if !okGen || !okIDs {
		return "first render"
	}
	previousIDs := make([]string, len(ids))
	for i, id := range ids {
		var ok bool
		previousIDs[i], ok = id.(string)
		if !ok {
			return "first render"
		}
	}
	diff := []string{}
	for _, counter := range []struct {
		label, key string
		current    counts
	}{{"units", "unitStates", after.Units}, {"ledger", "ledgerVerdicts", after.Ledger}} {
		old, ok := before[counter.key].(map[string]any)
		if !ok {
			return "first render"
		}
		keys := maps.Clone(counter.current)
		for k, v := range old {
			if n, ok := integer(v); !ok || n < 0 {
				return "first render"
			}
			keys[k] = nil
		}
		for _, k := range keys.keys() {
			var previous any = 0
			if v, ok := old[k]; ok {
				n, _ := integer(v)
				previous = int(n)
			}
			next, ok := counter.current[k]
			if !ok {
				next = 0
			}
			if previous != next {
				if n, ok := old[k].(json.Number); ok {
					previous = numberText(n)
				}
				diff = append(diff, fmt.Sprintf("%s %s %v->%v", counter.label, k, previous, next))
			}
		}
	}
	if n, _ := gen.Float64(); n != float64(after.Generation) {
		diff = append(diff, fmt.Sprintf("frontier generation %s->%d", numberText(gen), after.Generation))
	}
	if strings.Join(previousIDs, "\x00") != strings.Join(after.Gates, "\x00") {
		diff = append(diff, fmt.Sprintf("open gates %d->%d", len(ids), len(after.Gates)))
	}
	if len(diff) == 0 {
		return "no derived changes"
	}
	return strings.Join(diff, "; ")
}
func numberText(n json.Number) string {
	if !strings.ContainsAny(n.String(), ".eE") && len(n.String()) < 17 {
		if n == "-0" {
			return "0"
		}
		return string(n)
	}
	f, _ := n.Float64()
	s := strconv.FormatFloat(f, 'e', -1, 64)
	_, e, ok := strings.Cut(s, "e")
	if !ok {
		return strings.ToLower(strings.TrimPrefix(s, "+"))
	}
	exp, _ := strconv.Atoi(e)
	if exp < -4 || exp >= 16 {
		return s
	}
	s = strconv.FormatFloat(f, 'f', -1, 64)
	if !strings.Contains(s, ".") {
		s += ".0"
	}
	return s
}
func table(headers []string, rows [][]string) string {
	if len(rows) == 0 {
		return "(none)"
	}
	join := func(columns []string) string { return "| " + strings.Join(columns, " | ") + " |" }
	rule := make([]string, len(headers))
	for i := range rule {
		rule[i] = "---"
	}
	lines := []string{join(headers), join(rule)}
	for _, row := range rows {
		cols := make([]string, len(row))
		for i, s := range row {
			cols[i] = strings.NewReplacer(`\`, `\\`, `|`, `\|`).Replace(s)
		}
		lines = append(lines, join(cols))
	}
	return strings.Join(lines, "\n")
}
func (r *report) markdown(now string) (string, error) {
	cells := func(rs []row) [][]string {
		values := make([][]string, len(rs))
		for i, row := range rs {
			values[i] = row.cells
		}
		return values
	}
	var prs, gates [][]string
	for _, pr := range r.Frontier.PRs {
		prs = append(prs, []string{pr.Branch.text, strconv.FormatInt(pr.PR, 10), pr.SHA.text, pr.State})
	}
	for _, g := range r.Gates {
		answer := ""
		if g.Answer != nil {
			answer = *g.Answer
		}
		gates = append(gates, []string{g.ID, g.Kind, g.Question, g.Options, g.Default, answer})
	}
	marker, err := encode(r.Summary, false)
	if err != nil {
		return "", err
	}
	return fmt.Sprintf("# Orchestrate status\n\nGenerated: %s\n\n## Units\n\nStates: %s\n\n%s\n\n"+
		"## Verification ledger\n\nVerdicts: %s\n\n%s\n\n## Frontier\n\nGeneration: %d\nLowest unmerged: %s\n\n%s\n\n"+
		"## Gates\n\n%s\n\n<!-- orch-summary %s -->\n",
		now, r.Summary.Units, table([]string{"ID", "Track", "State", "Branch", "PR", "SHA", "Brief"}, cells(r.Units)),
		r.Summary.Ledger, table([]string{"PR", "SHA", "Verdict", "Evidence", "Verifier", "Timestamp"}, cells(r.Ledger)),
		r.Frontier.Generation, r.Frontier.lowest(), table([]string{"Branch", "PR", "SHA", "State"}, prs),
		table([]string{"ID", "Status", "Question", "Options", "Default", "Answer"}, gates), marker), nil
}
func (s *store) status() (result, error) {
	var r report
	var err error
	if r.Units, err = s.readTable("units.tsv", units); err != nil {
		return result{}, err
	}
	if r.Ledger, err = s.readTable("ledger.tsv", ledger); err != nil {
		return result{}, err
	}
	if r.Frontier, err = s.readFrontier(); err != nil {
		return result{}, err
	}
	if r.Gates, err = s.gates(); err != nil {
		return result{}, err
	}
	ids := []string{}
	for _, g := range r.Gates {
		if g.Kind == "open" {
			ids = append(ids, g.ID)
		}
	}
	slices.SortFunc(ids, utf16Order)
	r.Summary = summary{count(r.Units, "state"), count(r.Ledger, "verdict"), r.Frontier.Generation, ids}
	before, err := readText(s.path("status.md"))
	if err != nil && !errors.Is(err, fs.ErrNotExist) {
		return result{}, err
	}
	r.Changed = changed(before, r.Summary)
	md, err := r.markdown(s.now())
	if err != nil {
		return result{}, err
	}
	return result{r, r.compact()}, s.write("status.md", md)
}
