package orch

import (
	"bytes"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
	"testing"
)

func testStore(t *testing.T) (*store, *bytes.Buffer) {
	t.Helper()
	notices := new(bytes.Buffer)
	s, err := openStore(t.TempDir(), false, notices)
	if err != nil {
		t.Fatal(err)
	}
	if err := s.init(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := s.close(); err != nil {
			t.Error(err)
		}
	})
	return s, notices
}
func contents(t *testing.T, path string) string {
	t.Helper()
	text, err := readText(path)
	if err != nil {
		t.Fatal(err)
	}
	return text
}
func put(t *testing.T, path, text string) {
	t.Helper()
	if err := os.WriteFile(path, []byte(text), 0600); err != nil {
		t.Fatal(err)
	}
}
func TestTakeoverLosesExclusiveCreate(t *testing.T) {
	for _, force := range []bool{false, true} {
		t.Run(fmt.Sprint("force=", force), func(t *testing.T) {
			s, notices := testStore(t)
			lock := s.path(".orch.lock")
			if err := s.close(); err != nil {
				t.Fatal(err)
			}
			s.force = force
			put(t, lock, "424242\n")
			s.probe = func(pid int) error {
				if pid != 424242 {
					t.Fatalf("unexpected probe %d", pid)
				}
				if force {
					return syscall.EPERM
				}
				return syscall.ESRCH
			}
			attempts := 0
			s.create = func(path string, flags int, mode fs.FileMode) (*os.File, error) {
				attempts++
				if attempts == 2 {
					put(t, path, "424243\n")
				}
				return os.OpenFile(path, flags, mode)
			}
			_, err := s.execute(arguments{cmd: "unit add", values: values{"id": "u", "track": "build"}})
			if err == nil || err.Error() != "store lock held by pid 424243" || s.locked || attempts != 2 {
				t.Fatalf("lock=%t creates=%d err=%v", s.locked, attempts, err)
			}
			if err := s.close(); err != nil {
				t.Fatal(err)
			}
			if contents(t, lock) != "424243\n" || contents(t, s.path("units.tsv")) != strings.Join(units, "\t")+"\n" {
				t.Fatal("contender changed the successor's lock or durable state")
			}
			want := "replacing stale store lock (pid 424242 is dead)\n"
			if force {
				want = "stealing store lock held by pid 424242\n"
			}
			if notices.String() != want {
				t.Fatalf("notice %q", notices)
			}
		})
	}
}
func TestUnreadableOrUnknownPIDIsNotDead(t *testing.T) {
	s, _ := testStore(t)
	lock := s.path(".orch.lock")
	if err := s.close(); err != nil {
		t.Fatal(err)
	}
	for _, pid := range []string{"", "x", "01", "+123", "1.0", "99999999999999999999", "4294967297", "123"} {
		put(t, lock, pid)
		called := false
		s.probe = func(n int) error { called = true; return syscall.EPERM }
		if err := s.lock(); err == nil || called != (pid == "123") || s.locked || contents(t, lock) != pid {
			t.Fatalf("%q: probe=%t lock=%t err=%v", pid, called, s.locked, err)
		}
	}
}
func TestLockReleaseChecksOwnerAndInitPreservesFiles(t *testing.T) {
	s, _ := testStore(t)
	lock := s.path(".orch.lock")
	if got := contents(t, lock); got != fmt.Sprintf("%d\n", os.Getpid()) {
		t.Fatal(got)
	}
	put(t, s.path("preferences.md"), "1. Keep this.\n")
	if err := s.init(); err != nil || contents(t, s.path("preferences.md")) != "1. Keep this.\n" {
		t.Fatalf("reinit: %v", err)
	}
	put(t, lock, "successor\n")
	if err := s.close(); err != nil {
		t.Fatal(err)
	}
	if err := s.close(); err != nil || contents(t, lock) != "successor\n" {
		t.Fatalf("release: %v", err)
	}
}
func TestInterruptedTableReplacement(t *testing.T) {
	s, _ := testStore(t)
	path := s.path("units.tsv")
	before := contents(t, path)
	put(t, s.path(".unrelated.tmp"), "keep")
	fault := errors.New("replace failed")
	s.rename = func(temp, target string) error {
		if filepath.Dir(temp) != s.dir || target != path || contents(t, target) != before ||
			contents(t, temp) != before+"u\tbuild\tpending\t\t\t\t\n" {
			t.Fatal("staging changed the durable table")
		}
		return fault
	}
	_, err := s.execute(arguments{cmd: "unit add", values: values{"id": "u", "track": "build"}})
	if !errors.Is(err, fault) || contents(t, path) != before {
		t.Fatalf("replace: %v", err)
	}
	matches, err := filepath.Glob(s.path("*.tmp"))
	if err != nil || !slices.Equal(matches, []string{s.path(".unrelated.tmp")}) || contents(t, matches[0]) != "keep" {
		t.Fatalf("cleanup: %v %v", matches, err)
	}

	s.id = func() (string, error) { return "fixed", nil }
	collision := s.path(fmt.Sprintf(".units.tsv.%d.fixed.tmp", os.Getpid()))
	put(t, collision, "occupied")
	_, err = s.execute(arguments{cmd: "unit add", values: values{"id": "u", "track": "build"}})
	if !errors.Is(err, fs.ErrExist) || contents(t, path) != before {
		t.Fatalf("collision: %v", err)
	}
	if _, err := os.Stat(collision); !errors.Is(err, fs.ErrNotExist) {
		t.Fatalf("collision cleanup: %v", err)
	}
}
func TestInboxRotationAndOrdering(t *testing.T) {
	s, _ := testStore(t)
	s.now = func() string { return "2024-01-02T03:04:05.006Z" }
	ids := []string{"f", "1", "e", "2"}
	s.id = func() (string, error) { id := ids[0]; ids = ids[1:]; return id, nil }
	for _, agent := range []string{"first", "second"} {
		if _, err := s.inbox("push", values{"agent": agent, "unit": "u", "status": "done"}); err != nil {
			t.Fatal(err)
		}
	}
	inbox := s.path("inbox")
	put(t, filepath.Join(inbox, "\ue000.tsv"), "now\tbmp\tu\tdone\t\n")
	put(t, filepath.Join(inbox, "\U0001f600.tsv"), "now\tastral\tu\tdone\t\n")
	put(t, filepath.Join(inbox, "ignored.txt"), "bad")
	if err := os.Mkdir(filepath.Join(inbox, "directory.tsv"), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(filepath.Join(inbox, "ignored.txt"), filepath.Join(inbox, "link.tsv")); err != nil {
		t.Fatal(err)
	}
	check := func() {
		rows, err := s.pointers()
		if err != nil {
			t.Fatal(err)
		}
		var agents []string
		for _, r := range rows {
			agents = append(agents, r.get("agent"))
		}
		if !slices.Equal(agents, []string{"second", "first", "astral", "bmp"}) {
			t.Fatal(agents)
		}
	}
	check()
	s.id = uuid
	fault := errors.New("inbox recreation failed")
	s.mkdir = func(string, fs.FileMode) error { return fault }
	if _, err := s.inbox("drain", values{}); !errors.Is(err, fault) {
		t.Fatal(err)
	}
	check()
	if matches, err := filepath.Glob(s.path(".inbox-drain-*")); err != nil || len(matches) != 0 {
		t.Fatal(matches, err)
	}
	s.mkdir = os.Mkdir
	if _, err := s.inbox("drain", values{}); err != nil {
		t.Fatal(err)
	}
	if rows, err := s.pointers(); err != nil || len(rows) != 0 {
		t.Fatal(rows, err)
	}
}
