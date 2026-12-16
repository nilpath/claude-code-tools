package main

import (
	"fmt"
	"os"

	"github.com/nilpath/nilpath-marketplace/nstack/internal/config"
)

func main() {
	if len(os.Args) < 2 || os.Args[1] != "config" {
		fmt.Fprintln(os.Stderr, "usage: nstack config <command> [arguments]")
		os.Exit(2)
	}
	os.Exit(config.Run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
}
