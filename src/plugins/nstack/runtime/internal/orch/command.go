package orch

import (
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"runtime"
	"strings"
	"syscall"
)

func (s *store) execute(a arguments) (result, error) {
	if a.cmd == "init" {
		return result{row{[]string{"store"}, []string{s.dir}}, "initialized " + s.dir}, s.init()
	}
	group, action, _ := strings.Cut(a.cmd, " ")
	_, peek := a.values["peek"]
	switch a.cmd {
	case "unit add", "unit set", "ledger record", "inbox push", "gate park", "gate resolve", "frontier set", "standing add", "status", "inbox drain":
		if !(a.cmd == "inbox drain" && peek) {
			if err := s.lock(); err != nil {
				return result{}, err
			}
		}
	}
	switch group {
	case "unit":
		return s.unit(action, a.values)
	case "ledger":
		return s.ledger(action, a.values)
	case "inbox":
		return s.inbox(action, a.values)
	case "gate":
		return s.gate(action, a.values)
	case "frontier":
		return s.frontier(action, a.values)
	case "standing":
		return s.standing(action, a.values)
	case "status":
		return s.status()
	default:
		return result{}, errors.New("a valid command is required")
	}
}

func diagnostic(err error) string {
	var lookup *exec.Error
	if errors.As(err, &lookup) && errors.Is(lookup.Err, exec.ErrNotFound) {
		return "[Errno 2] No such file or directory: " + pyRepr(lookup.Name)
	}
	var errno syscall.Errno
	if errors.As(err, &errno) {
		var path *os.PathError
		var link *os.LinkError
		name := ""
		switch {
		case errors.As(err, &path):
			name = pyRepr(path.Path)
		case errors.As(err, &link):
			name = pyRepr(link.Old) + " -> " + pyRepr(link.New)
		}
		if name != "" {
			reason := errno.Error()
			return fmt.Sprintf("[Errno %d] %s: %s", int(errno), strings.ToUpper(reason[:1])+reason[1:], name)
		}
	}
	return err.Error()
}

func Run(argv []string, _ io.Reader, stdout, stderr io.Writer) (code int) {
	fail := func(err error) int { fmt.Fprintln(stderr, "error:", escapedBytes(diagnostic(err), true)); return 1 }
	if err := supported(runtime.GOOS); err != nil {
		return fail(err)
	}
	a, err := parse(argv)
	if err != nil {
		fmt.Fprintf(stderr, "%s%s: error: %s\n", usage(a.cmd, helpWidth()), prog(a.cmd), escapedBytes(err.Error(), true))
		return 1
	}
	if a.help {
		fmt.Fprint(stdout, help(a.cmd))
		return 0
	}
	usageError := ""
	switch {
	case trim(a.store) == "":
		usageError = "set --store <dir> or ORCH_STORE"
	case a.cmd == "" || children[a.cmd] != "":
		usageError = "a valid command is required"
	case a.cmd == "frontier set" && trim(a.values["repo"]) == "":
		usageError = "set --repo <dir> or ORCH_REPO"
	}
	if usageError != "" {
		fmt.Fprintln(stderr, "error:", usageError)
		fmt.Fprint(stderr, help(""))
		return 1
	}
	s, err := openStore(a.store, a.force, stderr)
	if err != nil {
		return fail(err)
	}
	defer func() {
		if err := s.close(); err != nil {
			code = fail(err)
		}
	}()
	r, err := s.execute(a)
	var missing notFound
	if errors.As(err, &missing) {
		code = 2
		if r.value == nil {
			fmt.Fprintln(stderr, "error:", escapedBytes(err.Error(), true))
			return code
		}
	} else if err != nil {
		return fail(err)
	}
	text := r.compact
	if a.json {
		text, err = encode(r.value, true)
		if err != nil {
			return fail(err)
		}
	}
	if !strings.HasSuffix(text, "\n") {
		text += "\n"
	}
	if _, err := io.WriteString(stdout, escapedBytes(text, false)); err != nil {
		return fail(err)
	}
	return code
}
