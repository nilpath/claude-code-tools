// Recording local gh for reply-thread process tests. It has no network client.
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
)

func check(err error) {
	if err != nil {
		panic(err)
	}
}

func main() {
	log := os.Getenv("REPLY_CALLS")
	prior, err := os.ReadFile(log)
	if !os.IsNotExist(err) {
		check(err)
	}
	input, err := io.ReadAll(os.Stdin)
	check(err)
	cwd, err := os.Getwd()
	check(err)
	var host *string
	if value, ok := os.LookupEnv("GH_HOST"); ok {
		host = &value
	}
	f, err := os.OpenFile(log, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0600)
	check(err)
	check(json.NewEncoder(f).Encode(map[string]any{
		"argv": os.Args[1:], "stdin": string(input), "cwd": cwd,
		"env_probe": os.Getenv("REPLY_ENV_PROBE"), "gh_host": host,
	}))
	check(f.Close())
	data, err := os.ReadFile(os.Getenv("REPLY_PLAN"))
	check(err)
	var steps []struct {
		JSON       json.RawMessage
		Stdout     *string
		Stderr     string
		Returncode int
		EchoBody   bool `json:"echo_body"`
		RemoveGH   bool `json:"remove_gh"`
	}
	check(json.Unmarshal(data, &steps))
	step := steps[bytes.Count(prior, []byte{'\n'})]
	if step.RemoveGH {
		check(os.Remove(filepath.Join(filepath.Dir(log), "bin", "gh")))
	}
	if step.Stdout != nil {
		fmt.Print(*step.Stdout)
	} else if step.EchoBody {
		var reply, payload map[string]json.RawMessage
		check(json.Unmarshal(step.JSON, &reply))
		check(json.Unmarshal(input, &payload))
		reply["body"] = payload["body"]
		check(json.NewEncoder(os.Stdout).Encode(reply))
	} else {
		os.Stdout.Write(step.JSON)
	}
	fmt.Fprint(os.Stderr, step.Stderr)
	os.Exit(step.Returncode)
}
