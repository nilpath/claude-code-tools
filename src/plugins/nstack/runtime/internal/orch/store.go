// Package orch implements the plain-file orchestration store and its CLI.
package orch

import (
	"crypto/rand"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unicode/utf16"
	"unicode/utf8"
)

type store struct {
	dir           string
	force, locked bool
	notices       io.Writer
	create        func(string, int, fs.FileMode) (*os.File, error)
	rename        func(string, string) error
	mkdir         func(string, fs.FileMode) error
	probe         func(int) error
	id            func() (string, error)
	now           func() string
}

func openStore(path string, force bool, notices io.Writer) (*store, error) {
	dir, err := filepath.Abs(path)
	if err != nil {
		return nil, err
	}
	return &store{dir: dir, force: force, notices: notices, create: os.OpenFile, rename: os.Rename, mkdir: os.Mkdir,
		probe: func(pid int) error { return syscall.Kill(pid, 0) }, id: uuid,
		now: func() string { return time.Now().UTC().Format("2006-01-02T15:04:05.000Z") }}, nil
}

func uuid() (string, error) {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	b[6] = b[6]&15 | 64
	b[8] = b[8]&63 | 128
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[:4], b[4:6], b[6:8], b[8:10], b[10:]), nil
}

const jsSpace = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"

func trim(s string) string { return strings.Trim(s, jsSpace) }
func utf16Order(a, b string) int {
	key := func(s string) []uint16 {
		if utf8.ValidString(s) {
			return utf16.Encode([]rune(s))
		}
		var units []uint16
		for len(s) > 0 {
			r, n := utf8.DecodeRuneInString(s)
			if r == utf8.RuneError && n == 1 {
				units = append(units, 0xdc00+uint16(s[0]))
			} else {
				units = utf16.AppendRune(units, r)
			}
			s = s[n:]
		}
		return units
	}
	return slices.Compare(key(a), key(b))
}
func supported(platform string) error {
	if platform != "linux" && platform != "darwin" {
		return errors.New("orch supports Linux and macOS only")
	}
	return nil
}
func (s *store) uninitialized() error {
	return fmt.Errorf("store is not initialized at %s; run orch init", s.dir)
}
func (s *store) path(name string) string { return filepath.Join(s.dir, name) }
func readText(path string) (string, error) {
	b, err := os.ReadFile(path)
	return decodeText(b), err
}
func (s *store) read(name string) (string, error) {
	text, err := readText(s.path(name))
	if errors.Is(err, fs.ErrNotExist) {
		err = s.uninitialized()
	}
	return text, err
}
func (s *store) exclusive(path, text string) error {
	f, err := s.create(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0666)
	if err != nil {
		return err
	}
	_, err = f.WriteString(text)
	return errors.Join(err, f.Close())
}
func (s *store) lock() error {
	if err := supported(runtime.GOOS); err != nil {
		return err
	}
	if s.locked {
		return nil
	}
	lock := s.path(".orch.lock")
	pid := strconv.Itoa(os.Getpid()) + "\n"
	err := s.exclusive(lock, pid)
	if errors.Is(err, fs.ErrExist) {
		holder, _ := readText(lock)
		holder = trim(holder)
		if holder == "" {
			holder = "unknown"
		}
		n, e := strconv.ParseInt(holder, 10, 32)
		dead := e == nil && n > 0 && strconv.FormatInt(n, 10) == holder && errors.Is(s.probe(int(n)), syscall.ESRCH)
		switch {
		case dead:
			fmt.Fprintf(s.notices, "replacing stale store lock (pid %s is dead)\n", holder)
		case s.force:
			fmt.Fprintf(s.notices, "stealing store lock held by pid %s\n", holder)
		default:
			return fmt.Errorf("store lock held by pid %s", holder)
		}
		if err := os.Remove(lock); err != nil {
			return err
		}
		err = s.exclusive(lock, pid)
		if errors.Is(err, fs.ErrExist) {
			next, e := readText(lock)
			if e != nil {
				return e
			}
			next = trim(next)
			if next == "" {
				next = "unknown"
			}
			return fmt.Errorf("store lock held by pid %s", next)
		}
	}
	if errors.Is(err, fs.ErrNotExist) {
		return s.uninitialized()
	}
	s.locked = err == nil
	return err
}
func (s *store) close() error {
	if !s.locked {
		return nil
	}
	s.locked = false
	path := s.path(".orch.lock")
	holder, err := readText(path)
	if err == nil && trim(holder) == strconv.Itoa(os.Getpid()) {
		err = os.Remove(path)
	}
	if errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	return err
}
func (s *store) write(name, text string) (err error) {
	path := s.path(name)
	id, err := s.id()
	if err != nil {
		return err
	}
	temp := filepath.Join(filepath.Dir(path), fmt.Sprintf(".%s.%d.%s.tmp", filepath.Base(path), os.Getpid(), id))
	defer func() {
		if e := os.Remove(temp); e != nil && !errors.Is(e, fs.ErrNotExist) {
			err = errors.Join(err, e)
		}
	}()
	if err = s.exclusive(temp, escapedBytes(text, false)); err != nil {
		return err
	}
	return s.rename(temp, path)
}
func (s *store) init() error {
	if err := os.MkdirAll(s.dir, 0777); err != nil {
		return err
	}
	if err := s.lock(); err != nil {
		return err
	}
	for _, file := range []struct{ name, initial string }{
		{"units.tsv", strings.Join(units, "\t") + "\n"}, {"ledger.tsv", strings.Join(ledger, "\t") + "\n"},
		{"inbox", ""}, {"gates.md", ""}, {"preferences.md", ""}, {"frontier.json", "{}\n"},
	} {
		if file.name == "inbox" {
			if err := os.MkdirAll(s.path(file.name), 0777); err != nil {
				return err
			}
			continue
		}
		_, err := os.Stat(s.path(file.name))
		if errors.Is(err, fs.ErrNotExist) {
			err = s.write(file.name, file.initial)
		}
		if err != nil {
			return err
		}
	}
	return nil
}

var units = []string{"id", "track", "state", "branch", "pr", "sha", "brief"}
var ledger = []string{"pr", "sha", "verdict", "evidence", "verifier", "ts"}
var pointer = []string{"ts", "agent", "unit", "status", "report"}
var verdicts = []string{"live-ui-verified", "unit-test-verified", "type-check-only", "verifier-blocked", "verifier-failed"}

type row struct{ columns, cells []string }

func (r row) get(key string) string { return r.cells[slices.Index(r.columns, key)] }
func (r row) set(key, value string) { r.cells[slices.Index(r.columns, key)] = value }
func (r row) MarshalJSON() ([]byte, error) {
	return orderedJSON(r.columns, func(i int) any { return r.cells[i] })
}
func (s *store) readTable(name string, columns []string) ([]row, error) {
	raw, err := s.read(name)
	if err != nil {
		return nil, err
	}
	lines := strings.Split(strings.ReplaceAll(raw, "\r", ""), "\n")
	if lines[0] != strings.Join(columns, "\t") {
		return nil, fmt.Errorf("%s has an invalid header", name)
	}
	rows := []row{}
	for _, line := range lines[1:] {
		if line == "" {
			continue
		}
		cells := strings.Split(line, "\t")
		if len(cells) != len(columns) {
			return nil, fmt.Errorf("%s has a malformed row", name)
		}
		rows = append(rows, row{columns, cells})
	}
	if name == "ledger.tsv" {
		for _, r := range rows {
			if v := r.get("verdict"); !slices.Contains(verdicts, v) {
				return nil, fmt.Errorf("ledger.tsv has invalid verdict %s", v)
			}
		}
	}
	return rows, nil
}

var flattenCell = strings.NewReplacer("\n", " ", "\r", " ", "\t", " ")

func cell(s string) string {
	v := flattenCell.Replace(s)
	if len(v) > 0 && strings.ContainsRune("=+-@", rune(v[0])) {
		return "'" + v
	}
	return v
}
func tsv(r row) string {
	fields := make([]string, len(r.cells))
	for i, v := range r.cells {
		fields[i] = cell(v)
	}
	return strings.Join(fields, "\t") + "\n"
}
func (s *store) writeTable(name string, columns []string, rows []row) error {
	var b strings.Builder
	b.WriteString(strings.Join(columns, "\t") + "\n")
	for _, r := range rows {
		b.WriteString(tsv(r))
	}
	return s.write(name, b.String())
}
