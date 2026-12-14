package config

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

const setupRepair = "Run the setup-nstack skill to review or fix nstack's model configuration."

type settings struct {
	harness
	root, version, path string
}

func distribution() (settings, error) {
	exe, err := os.Executable()
	if err != nil {
		return settings{}, err
	}
	exe, err = filepath.EvalSymlinks(exe)
	if err != nil {
		return settings{}, err
	}
	root := filepath.Dir(filepath.Dir(exe))
	for _, h := range clients {
		manifest := filepath.Join(root, h.manifest)
		if info, err := os.Stat(manifest); err != nil || !info.Mode().IsRegular() {
			continue
		}
		version := "unknown"
		if b, err := os.ReadFile(manifest); err == nil {
			var fields object
			if json.Unmarshal(b, &fields) == nil && fields["version"] != nil {
				version = fmt.Sprint(fields["version"])
			}
		}
		return settings{harness: h, root: root, version: version}, nil
	}
	return settings{}, issue("unknown_distribution", fmt.Sprintf("Cannot find an nstack plugin manifest under %s.", root), "Run the helper from an installed nstack plugin (Claude, Copilot, or Codex distribution).")
}

func InstalledClient() (string, error) {
	s, err := distribution()
	return s.id, err
}

func (s *settings) locate() error {
	dir := os.Getenv("NSTACK_HOME")
	suffix := "models.json"
	if dir == "" {
		home, err := os.UserHomeDir()
		if err != nil {
			return err
		}
		dir, suffix = home, ".nstack/models.json"
	}
	// Match pathlib: discard redundant separators and ".", but let the
	// filesystem traverse ".." after any preceding symlink.
	root := ""
	if strings.HasPrefix(dir, "/") {
		root = "/"
		if strings.HasPrefix(dir, "//") && !strings.HasPrefix(dir, "///") {
			root = "//"
		}
	}
	parts := slices.DeleteFunc(strings.Split(dir, "/"), func(p string) bool { return p == "" || p == "." })
	s.path = root + strings.Join(append(parts, suffix), "/")
	return nil
}

type state struct {
	Clients      object `json:"clients"`
	Schema       int    `json:"schema_version"`
	Verification object `json:"verification"`
}

func readText(path string) ([]byte, error) {
	b, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	if !utf8.Valid(b) {
		return nil, fmt.Errorf("%s is not valid UTF-8", path)
	}
	// Path.read_text used universal newlines, including for the old-text hash.
	return []byte(strings.NewReplacer("\r\n", "\n", "\r", "\n").Replace(string(b))), nil
}

func schemaOne(value any) bool {
	if n, ok := value.(json.Number); ok {
		f, err := n.Float64()
		return err == nil && f == 1
	}
	return value == true
}
func (s settings) load() (state, error) {
	st := state{object{}, 1, object{}}
	text, err := readText(s.path)
	if err != nil || text == nil {
		return st, err
	}
	repair := fmt.Sprintf("Fix %s by hand, or move it aside to return to nstack's built-in defaults.", s.path)
	v, err := decode(text)
	if err != nil {
		return st, issue("invalid_config", fmt.Sprintf("%s is not valid JSON: %v.", s.path, err), repair)
	}
	m := fields(v)
	if !schemaOne(m["schema_version"]) {
		return st, issue("invalid_config", s.path+" has an unsupported schema_version.", repair)
	}
	for _, key := range []string{"clients", "verification"} {
		if value, exists := m[key]; exists {
			data := fields(value)
			if data == nil {
				return st, issue("invalid_config", fmt.Sprintf("%s: '%s' must be an object.", s.path, key), repair)
			}
			if key == "clients" {
				st.Clients = data
			} else {
				st.Verification = data
			}
		}
	}
	return st, nil
}

func (s settings) parseRoles(values *dictionary) (overrides, error) {
	o := overrides{}
	for _, id := range values.keys {
		if r, ok := roles[id]; ok {
			seats, err := s.parseSeats(r, values.values[id])
			if err != nil {
				return nil, err
			}
			o[r.id] = seats
		}
	}
	return o, nil
}
func (s settings) overrides(st state) (overrides, error) {
	if st.Clients[s.id] == nil {
		return nil, nil
	}
	entry := fields(st.Clients[s.id])
	values, ok := entry["roles"].(*dictionary)
	if !ok {
		return nil, issue("invalid_config", fmt.Sprintf(`The saved nstack configuration for %s is not a {"roles": {...}} object.`, s.name), setupRepair)
	}
	o, err := s.parseRoles(values)
	if err != nil {
		return nil, issue("invalid_config", "The saved nstack configuration is invalid: "+err.Error(), setupRepair)
	}
	return o, nil
}
func (s settings) saved() (state, overrides, error) {
	st, err := s.load()
	if err != nil {
		return st, nil, err
	}
	o, err := s.overrides(st)
	return st, o, err
}
func (s settings) info() object {
	return object{"ok": true, "client": s.id, "client_name": s.name, "config_path": s.path, "nstack_version": s.version}
}
func (s settings) roleCatalog() object {
	res := s.info()
	res["efforts"], res["model_note"] = s.efforts, s.note
	var list []object
	for _, r := range catalog {
		list = append(list, object{"id": r.id, "description": r.description, "agent": r.agent(), "read_only": r.reader, "panel": r.max > 1, "min_seats": r.min, "max_seats": r.max, "default": s.defaults[r.tier]})
	}
	res["roles"] = list
	return res
}
func (s settings) key(r role, seat int) string { return fmt.Sprintf("%s/%s/%d", s.id, r.id, seat) }
func (s settings) status() (object, error) {
	st, err := s.load()
	if err != nil {
		return nil, err
	}
	res := s.info()
	o, err := s.overrides(st)
	if err != nil {
		res["ok"] = false
		res["errors"] = []error{err}
		return res, nil
	}
	list := object{}
	for _, r := range catalog {
		seats, source := s.effective(o, r)
		var details []object
		for i, c := range seats {
			verified := "unverified"
			record := fields(st.Verification[s.key(r, i+1)])
			if record["fingerprint"] == fingerprint(s.id, r.id, i+1, c) {
				if value, ok := record["status"]; ok {
					verified = pythonStr(value)
				}
			}
			var effort any
			if c.Effort != "" {
				effort = c.Effort
			}
			details = append(details, object{"seat": i + 1, "model": c.Model, "effort": effort, "runtime_verification": verified})
		}
		list[r.id] = object{"agent": r.agent(), "read_only": r.reader, "panel": r.max > 1, "source": source, "seats": details}
	}
	res["roles"] = list
	return res, nil
}
func (s settings) choices(path string) (overrides, error) {
	text, err := readText(path)
	if err != nil {
		return nil, err
	}
	if text == nil {
		return nil, issue("invalid_input", "Input file not found: "+path+".", "Write the role choices to a JSON file first.")
	}
	v, err := decode(text)
	if err != nil {
		return nil, issue("invalid_input", fmt.Sprintf("%s is not valid JSON: %v.", path, err), "Fix the JSON and preview again.")
	}
	data := fields(v)
	if !schemaOne(data["schema_version"]) {
		return nil, issue("invalid_input", `Input must be an object with "schema_version": 1.`, "")
	}
	if keys := extraKeys(data, "schema_version", "clients"); len(keys) > 0 {
		return nil, issue("invalid_input", "Unknown top-level keys "+quotedList(keys)+".", "")
	}
	entries := fields(data["clients"])
	value, exists := entries[s.id]
	if !exists || len(entries) != 1 {
		return nil, issue("invalid_input", `Input must configure exactly this client under "clients": `+s.id+".", "This is the "+s.name+" installation of nstack; other clients are configured from their own installation.")
	}
	entry := fields(value)
	values, ok := entry["roles"].(*dictionary)
	if !ok || len(entry) != 1 {
		return nil, invalid(`%s: expected exactly {"roles": {...}}.`, s.id)
	}
	if keys := extraKeys(values.values, roleIDs...); len(keys) > 0 {
		return nil, invalid("%s: unknown roles %s. Known roles: %s.", s.id, quotedList(keys), quotedList(roleIDs))
	}
	return s.parseRoles(values)
}
func stateText(st state) (string, error) {
	data, err := pythonJSON(object{"clients": st.Clients, "schema_version": st.Schema, "verification": st.Verification}, indented)
	return data + "\n", err
}
func atomicWrite(path, text string) error {
	dir, base := filepath.Split(path) // Unlike Dir, Split preserves symlink/.. components.
	if dir == "" {
		dir = "."
	}
	if err := os.MkdirAll(dir, 0777); err != nil {
		return err
	}
	f, err := os.CreateTemp(dir, "."+base+".*.tmp")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if _, err = f.WriteString(text); err == nil {
		err = f.Sync()
	}
	closeErr := f.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	return os.Rename(f.Name(), path)
}
func (s settings) configure(path string, expected *string) (object, error) {
	o, err := s.choices(path)
	if err != nil {
		return nil, err
	}
	st, err := s.load()
	if err != nil {
		return nil, err
	}
	old, _ := s.overrides(st) // A malformed entry for this client can be replaced.
	if len(o) == 0 {
		delete(st.Clients, s.id)
	} else {
		values := map[string][]object{}
		for id, seats := range o {
			for _, c := range seats {
				values[id] = append(values[id], c.fields())
			}
		}
		st.Clients[s.id] = object{"roles": values}
	}
	text, err := stateText(st)
	if err != nil {
		return nil, err
	}
	current, err := readText(s.path)
	if err != nil {
		return nil, err
	}
	var oldHash any
	if current != nil {
		oldHash = digest(string(current))
	}
	envelope, _ := pythonJSON(object{"old": oldHash, "new": digest(text)}, compact)
	id := digest(envelope)[:16]
	changes := []object{}
	for _, r := range catalog {
		before, bs := s.effective(old, r)
		after, as := s.effective(o, r)
		if bs != as || !slices.Equal(before, after) {
			changes = append(changes, object{"role": r.id, "before": before, "before_source": bs, "after": after, "after_source": as})
		}
	}
	changed := current == nil || string(current) != text
	res := object{"ok": true, "client": s.id, "config_path": s.path, "plan_id": id, "changes": changes, "config_changes": changed, "mode": "dry-run", "applied": false}
	if expected == nil {
		return res, nil
	}
	if *expected != id {
		p := issue("stale_plan", "The configuration changed since the preview, or the plan id does not match.", "Run configure --dry-run again, show the new preview to the user, and apply with its plan id.")
		p.PlanID = id
		return nil, p
	}
	if changed {
		if err := atomicWrite(s.path, text); err != nil {
			return nil, err
		}
	}
	res["mode"], res["applied"] = "apply", true
	return res, nil
}
func (s settings) record(id, number, status, evidence string) (object, error) {
	r, ok := roles[id]
	if !ok {
		return nil, issue("unknown_role", "Unknown role '"+id+"'.", "Use a role id from the roles command.")
	}
	evidence = strings.TrimFunc(evidence, pySpace)
	if evidence == "" {
		return nil, issue("invalid_input", "Verification evidence must not be empty.", "Describe what the client showed.")
	}
	st, o, err := s.saved()
	if err != nil {
		return nil, err
	}
	seats, _ := s.effective(o, r)
	seat, err := strconv.Atoi(number)
	if err != nil || seat < 1 || seat > len(seats) {
		return nil, issue("unknown_seat", fmt.Sprintf("%s has %d seat(s); seat %s does not exist.", id, len(seats), number), "")
	}
	st.Verification[s.key(r, seat)] = object{"status": status, "evidence": evidence, "fingerprint": fingerprint(s.id, id, seat, seats[seat-1]), "recorded_at": time.Now().UTC().Format("2006-01-02T15:04:05-07:00")}
	text, err := stateText(st)
	if err != nil {
		return nil, err
	}
	if err := atomicWrite(s.path, text); err != nil {
		return nil, err
	}
	return object{"ok": true, "role": id, "client": s.id, "seat": seat, "runtime_verification": status}, nil
}
