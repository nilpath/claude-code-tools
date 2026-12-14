package main

import (
	"fmt"
	"os"

	"github.com/nilpath/nilpath-marketplace/nstack/internal/config"
	"github.com/nilpath/nilpath-marketplace/nstack/internal/fetch"
	"github.com/nilpath/nilpath-marketplace/nstack/internal/orch"
	"github.com/nilpath/nilpath-marketplace/nstack/internal/publish"
	"github.com/nilpath/nilpath-marketplace/nstack/internal/reply"
	"github.com/nilpath/nilpath-marketplace/nstack/internal/watchpr"
)

func main() {
	if len(os.Args) >= 2 {
		switch os.Args[1] {
		case "config":
			os.Exit(config.Run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
		case "fetch-nstack-trunk":
			os.Exit(fetch.Run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
		case "orch":
			os.Exit(orch.Run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
		case "publish-draft":
			os.Exit(publish.Run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
		case "reply-thread":
			os.Exit(reply.Run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
		case "watch-pr":
			os.Exit(watchpr.Run(os.Args[2:], os.Stdin, os.Stdout, os.Stderr))
		}
	}
	fmt.Fprintln(os.Stderr, "usage: nstack {config|fetch-nstack-trunk|orch|publish-draft|reply-thread|watch-pr} [arguments]")
	os.Exit(2)
}
