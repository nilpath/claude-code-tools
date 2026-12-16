package main

import (
	"encoding/json"
	"io"
	"os"
)

var scheduleHourlyClaude, scheduleHourlyCopilot, scheduleHourlyCodex string

func main() {
	if len(os.Args) > 1 && os.Args[1] == "streams" {
		io.Copy(os.Stdout, os.Stdin)
		os.Stderr.WriteString("fixture stderr\n")
		os.Exit(23)
	}
	executable, err := os.Executable()
	if err != nil {
		panic(err)
	}
	json.NewEncoder(os.Stdout).Encode(struct {
		Executable string
		Args       []string
		Schedules  []string
	}{executable, os.Args[1:], []string{scheduleHourlyClaude, scheduleHourlyCopilot, scheduleHourlyCodex}})
}
