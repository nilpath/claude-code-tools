package orch

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"slices"
	"strconv"
	"strings"
)

type result struct {
	value   any
	compact string
}
type notFound string

func (n notFound) Error() string { return string(n) }

type values map[string]string

func (a values) clean(multiline bool, keys ...string) error {
	for _, key := range keys {
		v, ok := a[key]
		if !ok {
			continue
		}
		if multiline {
			v = trim(strings.NewReplacer("\n", " ", "\r", " ").Replace(v))
		} else {
			v = cell(v)
		}
		if trim(v) == "" {
			label := key
			switch key {
			case "id":
				if multiline {
					label = "gate id"
				} else {
					label = "unit id"
				}
			case "sha":
				label = "SHA"
			case "line":
				label = "standing order"
			case "repo":
				label = "repo directory"
			}
			return fmt.Errorf("%s must not be empty", label)
		}
		a[key] = v
	}
	return nil
}
func compactList(lines []string, empty string, limited bool) string {
	if len(lines) == 0 {
		return empty
	}
	if limited && len(lines) > 4 {
		return strings.Join(lines[:4], "\n") + fmt.Sprintf("\n... %d more; use --json", len(lines)-4)
	}
	return strings.Join(lines, "\n")
}
func compactRows(rows []row, empty string, limited bool) string {
	lines := make([]string, len(rows))
	for i, r := range rows {
		lines[i] = strings.Join(r.cells, "\t")
	}
	return compactList(lines, empty, limited)
}

func (s *store) unit(action string, a values) (result, error) {
	if err := a.clean(false, "id", "track", "state", "brief"); err != nil {
		return result{}, err
	}
	rows, err := s.readTable("units.tsv", units)
	if err != nil {
		return result{}, err
	}
	i := slices.IndexFunc(rows, func(r row) bool { return r.get("id") == a["id"] })
	var r row
	switch action {
	case "counts":
		c := count(rows, "state")
		return result{c, c.String()}, nil
	case "list":
		rows = slices.DeleteFunc(rows, func(r row) bool {
			return (a["track"] != "" && a["track"] != r.get("track")) || (a["state"] != "" && a["state"] != r.get("state"))
		})
		return result{rows, compactRows(rows, "(no units)", true)}, nil
	case "add":
		if i >= 0 {
			return result{}, fmt.Errorf("unit %s already exists", a["id"])
		}
		r = row{units, []string{a["id"], a["track"], "pending", "", "", "", a["brief"]}}
		rows = append(rows, r)
	case "set", "get":
		if i < 0 {
			return result{}, notFound("unit " + a["id"] + " not found")
		}
		r = rows[i]
		if action == "set" {
			if err := a.clean(false, "branch", "sha"); err != nil {
				return result{}, err
			}
			for _, key := range []string{"state", "branch", "pr", "sha"} {
				if v, ok := a[key]; ok {
					r.set(key, v)
				}
			}
		}
	}
	if action != "get" {
		err = s.writeTable("units.tsv", units, rows)
	}
	return result{r, strings.Join(r.cells, "\t")}, err
}

func (s *store) ledger(action string, a values) (result, error) {
	if action == "record" && !slices.Contains(verdicts, a["verdict"]) {
		return result{}, fmt.Errorf("verdict must be %s, or %s", strings.Join(verdicts[:4], ", "), verdicts[4])
	}
	if err := a.clean(false, "sha", "evidence", "verifier"); err != nil {
		return result{}, err
	}
	rows, err := s.readTable("ledger.tsv", ledger)
	if err != nil {
		return result{}, err
	}
	if action == "summary" {
		c := count(rows, "verdict")
		return result{c, c.String()}, nil
	}
	i := slices.IndexFunc(rows, func(r row) bool { return r.get("pr") == a["pr"] && r.get("sha") == a["sha"] })
	if action == "check" {
		if i < 0 {
			return result{row{ledger[:3], []string{a["pr"], a["sha"], "NOT-VERIFIED"}}, "NOT-VERIFIED"}, notFound("NOT-VERIFIED")
		}
		return result{rows[i], rows[i].get("verdict")}, nil
	}
	r := row{ledger, []string{a["pr"], a["sha"], a["verdict"], a["evidence"], a["verifier"], s.now()}}
	if i < 0 {
		rows = append(rows, r)
	} else {
		rows[i] = r
	}
	return result{r, strings.Join(r.cells[:3], "\t")}, s.writeTable("ledger.tsv", ledger, rows)
}

func (s *store) pointers() ([]row, error) {
	entries, err := os.ReadDir(s.path("inbox"))
	if errors.Is(err, fs.ErrNotExist) {
		return nil, s.uninitialized()
	}
	if err != nil {
		return nil, err
	}
	slices.SortFunc(entries, func(a, b fs.DirEntry) int { return utf16Order(a.Name(), b.Name()) })
	rows := []row{}
	for _, entry := range entries {
		if !entry.Type().IsRegular() || !strings.HasSuffix(entry.Name(), ".tsv") {
			continue
		}
		raw, err := readText(s.path("inbox/" + entry.Name()))
		if err != nil {
			return nil, err
		}
		if strings.HasSuffix(raw, "\n") {
			raw = strings.TrimSuffix(strings.TrimSuffix(raw, "\n"), "\r")
		}
		fields := strings.Split(raw, "\t")
		if len(fields) != len(pointer) || strings.ContainsAny(raw, "\n\r") {
			return nil, fmt.Errorf("inbox pointer %s is malformed", entry.Name())
		}
		rows = append(rows, row{pointer, fields})
	}
	return rows, nil
}
func (s *store) inbox(action string, a values) (result, error) {
	if action == "push" {
		if err := a.clean(false, "agent", "unit", "status", "report"); err != nil {
			return result{}, err
		}
		r := row{pointer, []string{s.now(), a["agent"], a["unit"], a["status"], a["report"]}}
		if _, err := os.Stat(s.path("inbox")); errors.Is(err, fs.ErrNotExist) {
			return result{}, s.uninitialized()
		} else if err != nil {
			return result{}, err
		}
		id, err := s.id()
		if err != nil {
			return result{}, err
		}
		name := fmt.Sprintf("%s-%d-%s.tsv", strings.NewReplacer(":", "-", ".", "-").Replace(r.get("ts")), os.Getpid(), id)
		return result{r, a["unit"] + "\t" + a["status"] + "\t" + name}, s.write("inbox/"+name, tsv(r))
	}
	rows, err := s.pointers()
	if err != nil {
		return result{}, err
	}
	if action == "count" {
		return result{map[string]int{"count": len(rows)}, strconv.Itoa(len(rows))}, nil
	}
	if _, peek := a["peek"]; !peek {
		id, err := s.id()
		if err != nil {
			return result{}, err
		}
		inbox, drained := s.path("inbox"), s.path(fmt.Sprintf(".inbox-drain-%d-%s", os.Getpid(), id))
		if err := s.rename(inbox, drained); err != nil {
			return result{}, err
		}
		if err := s.mkdir(inbox, 0777); err != nil {
			return result{}, errors.Join(err, s.rename(drained, inbox))
		}
		if err := os.RemoveAll(drained); err != nil {
			return result{}, err
		}
	}
	return result{rows, compactRows(rows, "(empty)", false)}, nil
}

type gate struct {
	Kind     string  `json:"kind"`
	ID       string  `json:"id"`
	Question string  `json:"question"`
	Options  string  `json:"options"`
	Default  string  `json:"defaultAnswer"`
	Answer   *string `json:"answer,omitempty"`
}

func (g gate) MarshalJSON() ([]byte, error) {
	r := row{[]string{"kind", "id", "question", "options", "defaultAnswer"}, []string{g.Kind, g.ID, g.Question, g.Options, g.Default}}
	if g.Answer != nil {
		r.columns = append(r.columns, "answer")
		r.cells = append(r.cells, *g.Answer)
	}
	return r.MarshalJSON()
}

func (s *store) gates() ([]gate, error) {
	text, err := s.read("gates.md")
	if err != nil {
		return nil, err
	}
	raw := trim(strings.ReplaceAll(text, "\r", ""))
	gates := []gate{}
	if raw == "" {
		return gates, nil
	}
	raw, ok := strings.CutPrefix(raw, "# Gates\n\n## ")
	if !ok {
		return nil, errors.New("gates.md has an invalid heading")
	}
	seen := map[string]bool{}
	for _, block := range strings.Split(raw, "\n\n## ") {
		lines := slices.DeleteFunc(strings.Split(block, "\n"), func(s string) bool { return s == "" })
		id := ""
		if len(lines) > 0 {
			id, lines = lines[0], lines[1:]
		}
		malformed := fmt.Errorf("gates.md has a malformed gate %s", id)
		fields := map[string]string{}
		for _, line := range lines {
			line, ok := strings.CutPrefix(line, "- ")
			k, v, sep := strings.Cut(line, ": ")
			if !ok || !sep || k == "" || strings.Contains(k, ":") || strings.ContainsAny(v, "\u2028\u2029") {
				return nil, malformed
			}
			fields[k] = v
		}
		q, okQ := fields["Question"]
		o, okO := fields["Options"]
		d, okD := fields["Default"]
		if id == "" || !okQ || !okO || !okD {
			return nil, malformed
		}
		g := gate{Kind: fields["Status"], ID: id, Question: q, Options: o, Default: d}
		if answer, ok := fields["Answer"]; g.Kind == "resolved" && ok {
			g.Answer = &answer
		} else if g.Kind != "open" {
			return nil, fmt.Errorf("gates.md has invalid status %s", g.Kind)
		}
		gates = append(gates, g)
		seen[id] = true
	}
	if len(seen) != len(gates) {
		return nil, errors.New("gates.md has duplicate gate ids")
	}
	return gates, nil
}
func (s *store) gate(action string, a values) (result, error) {
	if err := a.clean(true, "id", "question", "options", "default"); err != nil {
		return result{}, err
	}
	rows, err := s.gates()
	if err != nil {
		return result{}, err
	}
	if action == "list" {
		rows = slices.DeleteFunc(rows, func(g gate) bool { return g.Kind != "open" })
		var lines []string
		for _, g := range rows {
			lines = append(lines, strings.Join([]string{g.ID, g.Question, g.Options, g.Default}, "\t"))
		}
		return result{rows, compactList(lines, "(no open gates)", true)}, nil
	}
	i := slices.IndexFunc(rows, func(g gate) bool { return g.ID == a["id"] })
	g := gate{Kind: "open", ID: a["id"], Question: a["question"], Options: a["options"], Default: a["default"]}
	compact := g.ID + "\topen"
	if action == "resolve" {
		if i < 0 {
			return result{}, notFound("gate " + a["id"] + " not found")
		}
		if err := a.clean(true, "answer"); err != nil {
			return result{}, err
		}
		answer := a["answer"]
		g = rows[i]
		g.Kind = "resolved"
		g.Answer = &answer
		compact = g.ID + "\tresolved\t" + answer
	}
	if i < 0 {
		rows = append(rows, g)
	} else {
		rows[i] = g
	}
	var b strings.Builder
	b.WriteString("# Gates\n\n")
	for i, row := range rows {
		if i > 0 {
			b.WriteString("\n\n")
		}
		fmt.Fprintf(&b, "## %s\n\n- Status: %s\n- Question: %s\n- Options: %s\n- Default: %s", row.ID, row.Kind, row.Question, row.Options, row.Default)
		if row.Answer != nil {
			b.WriteString("\n- Answer: " + *row.Answer)
		}
	}
	return result{g, compact}, s.write("gates.md", b.String()+"\n")
}

type order struct {
	Number int    `json:"number"`
	Line   string `json:"line"`
}

func (o order) MarshalJSON() ([]byte, error) {
	return orderedJSON([]string{"number", "line"}, func(i int) any {
		if i == 0 {
			return o.Number
		}
		return o.Line
	})
}

func (s *store) standing(action string, a values) (result, error) {
	raw, err := s.read("preferences.md")
	if err != nil {
		return result{}, err
	}
	raw = strings.ReplaceAll(raw, "\r", "")
	rows := []order{}
	lines := []string{}
	if trim(raw) != "" {
		for _, line := range strings.Split(raw, "\n") {
			if line == "" {
				continue
			}
			num := len(rows) + 1
			value, ok := strings.CutPrefix(line, strconv.Itoa(num)+". ")
			if !ok || value == "" || strings.ContainsAny(value, "\u2028\u2029") {
				return result{}, errors.New("preferences.md has malformed numbering")
			}
			rows = append(rows, order{num, value})
			lines = append(lines, line)
		}
	}
	if action == "show" {
		return result{rows, compactList(lines, "(no standing orders)", true)}, nil
	}
	if err := a.clean(true, "line"); err != nil {
		return result{}, err
	}
	item := order{len(rows) + 1, a["line"]}
	line := fmt.Sprintf("%d. %s", item.Number, item.Line)
	return result{item, line}, s.write("preferences.md", strings.Join(append(lines, line), "\n")+"\n")
}
