package main

import (
	"fmt"
	"os"

	"github.com/nilpath/nilpath-marketplace/nstack/internal/config"
	"github.com/nilpath/nilpath-marketplace/nstack/internal/fetch"
	"github.com/nilpath/nilpath-marketplace/nstack/internal/reply"
)

func main() {
	if len(os.Args) >= 2 {
		switch os.Args[1] {
		case "config":
			os.Exit(config.Run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
		case "fetch-nstack-trunk":
			os.Exit(fetch.Run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
		case "reply-thread":
			os.Exit(reply.Run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
		}
	}
	fmt.Fprintln(os.Stderr, "usage: nstack {config|fetch-nstack-trunk|reply-thread} [arguments]")
	os.Exit(2)
}
