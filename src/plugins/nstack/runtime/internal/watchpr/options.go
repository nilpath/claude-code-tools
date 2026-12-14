package watchpr

import (
	"errors"
	"fmt"
	"math"
	"math/big"
	"regexp"
	"strconv"
	"strings"
)

type polling struct {
	Interval      float64 `json:"interval"`
	SweepInterval float64 `json:"sweepInterval"`
	Timeout       float64 `json:"timeout"`
	MaxErrors     float64 `json:"maxQueryErrors"`
	AllowDraft    bool    `json:"allowDraft"`
}
type options struct {
	Owner      *string   `json:"owner"`
	Repo       *string   `json:"repo"`
	PR         *float64  `json:"pr"`
	Mode       string    `json:"mode"`
	StackPRs   []float64 `json:"stackPrs"`
	StatusOnly bool      `json:"statusOnly"`
	Pretty     bool      `json:"pretty"`
	Polling    polling   `json:"polling"`
}

var errHelp = errors.New("help")
var radix = regexp.MustCompile(`^0(?:[xX][0-9a-fA-F]+|[bB][01]+|[oO][0-7]+)$`)
var decimal = regexp.MustCompile(`^[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$`)

func number(s string) float64 {
	s = strings.Trim(s, jsSpace)
	if s == "" {
		return 0
	}
	if radix.MatchString(s) {
		i, _ := new(big.Int).SetString(s, 0)
		n, _ := new(big.Float).SetInt(i).Float64()
		return n
	}
	if !decimal.MatchString(s) {
		return math.NaN()
	}
	n, _ := strconv.ParseFloat(s, 64)
	return n
}
func positiveInt(n float64) bool { return n > 0 && !math.IsInf(n, 0) && n == math.Trunc(n) }
func prNumber(s string) (float64, error) {
	n := number(strings.TrimPrefix(s, "#"))
	if !positiveInt(n) {
		return 0, errors.New("PR number must be a positive integer")
	}
	return n, nil
}
func parseArgs(args []string) (options, error) {
	o := options{Mode: "single", StackPRs: []float64{}, Polling: polling{Interval: 60, SweepInterval: 300, MaxErrors: 5}}
	var stack, queued, positional bool
	var unknown string
	for len(args) > 0 {
		token := args[0]
		args = args[1:]
		name, arg, attached := strings.Cut(token, "=")
		switch name {
		case "--owner", "--repo", "--pr", "--stack-prs", "--interval", "--sweep-interval", "--timeout", "--max-query-errors":
			if !attached {
				if len(args) == 0 {
					return o, fmt.Errorf("%s requires an argument", name)
				}
				arg, args = args[0], args[1:]
			}
			switch name {
			case "--owner":
				o.Owner = &arg
			case "--repo":
				o.Repo = &arg
			case "--pr":
				n, err := prNumber(arg)
				if err != nil {
					return o, err
				}
				o.PR = &n
			case "--stack-prs":
				o.StackPRs = []float64{}
				seen := map[float64]bool{}
				for _, s := range strings.Split(arg, ",") {
					n, err := prNumber(strings.Trim(s, jsSpace))
					if err != nil {
						return o, err
					}
					if seen[n] {
						return o, errors.New("contains a duplicate PR")
					}
					seen[n] = true
					o.StackPRs = append(o.StackPRs, n)
				}
			case "--max-query-errors":
				n := number(arg)
				if !positiveInt(n) {
					return o, fmt.Errorf("%s must be a positive integer", name)
				}
				o.Polling.MaxErrors = n
			case "--timeout":
				n := number(arg)
				if !(n >= 0) || math.IsInf(n, 0) {
					return o, fmt.Errorf("%s must be zero or greater", name)
				}
				o.Polling.Timeout = n
			default:
				n := number(arg)
				if !(n > 0) || math.IsInf(n, 0) {
					return o, fmt.Errorf("%s must be greater than zero", name)
				}
				if name == "--interval" {
					o.Polling.Interval = n
				} else {
					o.Polling.SweepInterval = n
				}
			}
		default:
			switch token {
			case "--stack":
				stack = true
				o.Mode = "stack"
			case "--queued-stack":
				queued = true
				o.Mode = "queued-stack"
			case "--status-only":
				o.StatusOnly = true
			case "--allow-draft":
				o.Polling.AllowDraft = true
			case "--pretty":
				o.Pretty = true
			case "--help", "-h":
				return o, errHelp
			case "--":
				positional = positional || len(args) > 0
				args = nil
			default:
				if strings.HasPrefix(token, "-") && token != "-" {
					if unknown == "" {
						unknown = token
					}
				} else {
					positional = true
				}
			}
		}
	}
	switch {
	case unknown != "":
		return o, fmt.Errorf("unrecognized option %s", unknown)
	case stack && queued:
		return o, errors.New("--stack conflicts with --queued-stack")
	case positional:
		return o, errors.New("no positional arguments are accepted")
	case len(o.StackPRs) > 0 && !queued:
		return o, errors.New("--stack-prs requires --queued-stack")
	}
	return o, nil
}

const help = `usage: nstack watch-pr [options]

Watch one pull request, a connected stack, or an immutable queued stack.
JSON (NDJSON while polling) is the default; --pretty renders human text.

  --owner OWNER             GitHub repository owner
  --repo REPO               GitHub repository name
  --pr PR                   pull request number
  --stack                   watch the connected open stack
  --queued-stack            watch the captured stack until all PRs merge
  --stack-prs NUMBERS       frozen bottom-to-top queue, queued mode only
  --status-only             print one status snapshot and exit 0
  --allow-draft             do not treat a draft as a merge gate
  --interval SECONDS        poll interval (default: 60)
  --sweep-interval SECONDS  whole-stack sweep interval (default: 300)
  --timeout SECONDS         deadline; 0 disables it (default: 0)
  --max-query-errors COUNT  consecutive query-error budget (default: 5)
  --pretty                  render human text instead of JSON
  -h, --help                show this help
`
