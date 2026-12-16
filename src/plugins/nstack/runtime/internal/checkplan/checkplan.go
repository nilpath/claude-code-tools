package checkplan

import (
	"fmt"
	"io"
	"math"
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/nilpath/nilpath-marketplace/nstack/internal/config"
)

const rule = "Tests alone are not sufficient verification. A PR is verified only when its unit, live, and perf boxes are all checked."

var blocks = []string{"Depends on.", "Files.", "Build.", "You see.", "Verify, unit.", "Verify, live.", "Verify, perf.", "Review gate.", "Merge."}
var blockLabel = strings.NewReplacer(", ", "-", " ", "-", ".", "")
var lanesHeader = regexp.MustCompile("Ten lanes on `[^`<>]+` at the PR head")
var laneLabel = regexp.MustCompile(`^Lane ([0-9]+)\. `)
var screenshot = regexp.MustCompile("Save `[^`]+`")

func Run(args []string, stdout, stderr io.Writer, schedules map[string]string) int {
	if len(args) == 0 {
		fmt.Fprintln(stderr, "Usage: python3 check_plan.py <plan.md>")
		return 2
	}
	client, err := config.InstalledClient()
	if err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	cadence := schedules[client]
	if cadence == "" {
		fmt.Fprintf(stderr, "check-plan: missing schedule_hourly policy for %s\n", client)
		return 1
	}
	data, err := os.ReadFile(args[0])
	if err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	return check(args[0], scan(string(data)), cadence, stdout, stderr)
}

type diagnostic func(int, string)

type block struct {
	section
	boxes []line
}

func check(file string, lines []line, cadence string, stdout, stderr io.Writer) int {
	var problems []string
	fail := func(n int, msg string) {
		problems = append(problems, fmt.Sprintf("%s:%d: %s", file, n, msg))
	}
	h1 := -1
	for i, l := range lines {
		if l.code {
			continue
		}
		if h1 == -1 && strings.HasPrefix(l.text, "# ") {
			h1 = i
		}
		prose := inlineCode.ReplaceAllString(l.text, "`")
		prose = image.ReplaceAllString(prose, "")
		prose = link.ReplaceAllString(prose, "]")
		if strings.ContainsAny(prose, "\u2013\u2014") {
			fail(l.n, "long dash")
		}
		if strings.ContainsAny(prose, "\u2018\u2019\u201c\u201d") {
			fail(l.n, "curly quote")
		}
		if colon.MatchString(prose) {
			fail(l.n, "mid-sentence colon")
		}
	}

	all := sections(lines, h2)
	find := func(title string) int {
		return slices.IndexFunc(all, func(s section) bool { return s.title == title })
	}
	if h1 == -1 {
		fail(1, "no H1 title")
	}
	if i := find("How to read this"); i == -1 {
		fail(1, `no "## How to read this" section`)
	} else if h1 != -1 {
		how := all[i]
		intro := 0
		for _, l := range lines[h1+1:] {
			if l.n >= how.n {
				break
			}
			if strings.Trim(l.text, spaces) != "" {
				intro++
			}
		}
		if intro >= 10 {
			fail(lines[h1].n, fmt.Sprintf("intro is %d lines, under ten required", intro))
		}
		checkMarkers(how, []string{"One box is one unit of work", "names the evidence", "Check a box only when its evidence exists", "playbooks/", rule}, fail)
	}
	program, closeAt := find("Program checklist"), find("Close the program")
	if program == -1 {
		fail(1, `no "## Program checklist" section`)
	} else {
		checkProgram(all[program], cadence, fail)
	}
	if closeAt == -1 {
		fail(1, `no "## Close the program" section`)
	}
	count := 0
	if program == -1 || closeAt <= program+1 {
		fail(1, "no PR sections between Program checklist and Close the program")
	} else {
		for _, pr := range all[program+1 : closeAt] {
			checkPR(pr, fail, stdout)
			count++
		}
	}
	if closeAt != -1 {
		prototype := false
		for _, s := range all[closeAt+1:] {
			if !strings.HasPrefix(s.title, "Appendix") {
				fail(s.n, `"## `+s.title+`" after Close the program is not an appendix`)
			}
			prototype = prototype || strings.Contains(s.title, "Prototype evidence")
		}
		if !prototype {
			fail(all[closeAt].n, `no "## Appendix ... Prototype evidence" section`)
		}
	}
	fmt.Fprintf(stdout, "%d PR sections, %d problems\n", count, len(problems))
	if len(problems) > 0 {
		fmt.Fprintln(stderr, strings.Join(problems, "\n"))
		return 1
	}
	return 0
}

func checkMarkers(s section, markers []string, fail diagnostic) {
	body := bodyText(s.body)
	for _, m := range markers {
		if !strings.Contains(body, m) {
			fail(s.n, s.title+` lacks "`+m+`"`)
		}
	}
}

func checkProgram(s section, cadence string, fail diagnostic) {
	var headings []string
	for _, l := range s.body {
		if !l.code && strings.HasPrefix(l.text, "### ") {
			headings = append(headings, strings.Trim(l.text[4:], spaces))
		}
	}
	for _, name := range []string{"Arm the program", "Spawn owners", "PR mechanics", "Verdict and merge", "Boot recipe"} {
		i := slices.IndexFunc(headings, func(h string) bool { return strings.HasPrefix(h, name) })
		if i >= 0 {
			headings = headings[i+1:]
		} else {
			fail(s.n, `Program checklist lacks "### `+name+`" in order`)
		}
	}
	checkMarkers(s, []string{"git show origin/main:", cadence, "status message"}, fail)
}

func checkPR(pr section, fail diagnostic, stdout io.Writer) {
	problem := func(n int, msg string) { fail(n, pr.title+": "+msg) }
	first := map[string]block{}
	counts := map[string]int{}
	var names []string
	for _, h := range sections(pr.body, subBlock) {
		names = append(names, h.title)
		b := boxes(h.body)
		counts[h.title] = len(b)
		if _, ok := first[h.title]; !ok {
			first[h.title] = block{h, b}
		}
	}
	if !slices.Equal(names, blocks) {
		problem(pr.n, fmt.Sprintf("sub-blocks are [%s], expected [%s]", strings.Join(names, ", "), strings.Join(blocks, ", ")))
	}
	if h, ok := first["Depends on."]; ok && h.rest == "" {
		problem(h.n, "Depends on names nothing")
	}
	for _, name := range []string{"Files.", "Build.", "You see.", "Verify, unit.", "Merge."} {
		if h, ok := first[name]; ok && len(h.boxes) == 0 {
			problem(h.n, name+" has no box")
		}
	}
	for _, name := range []string{"Verify, unit.", "Verify, live.", "Verify, perf."} {
		if h, ok := first[name]; ok && !strings.HasPrefix(h.rest, rule) {
			problem(h.n, name+" does not open with the rule")
		}
	}
	if h, ok := first["Verify, live."]; ok {
		checkLive(h, problem)
	}
	if h, ok := first["Verify, perf."]; ok {
		var labels []string
		for _, l := range h.boxes {
			label, _, _ := strings.Cut(l.text, " ")
			labels = append(labels, label)
		}
		if strings.Join(labels, "|") != "Metric.|Probe.|Baseline.|Rule." {
			problem(h.n, "perf boxes are ["+strings.Join(labels, ", ")+"], expected [Metric., Probe., Baseline., Rule.]")
		}
	}
	if h, ok := first["Review gate."]; ok {
		if strings.HasPrefix(h.rest, "None.") {
			if len(h.boxes) != 0 {
				problem(h.n, "Review gate says None but has boxes")
			}
		} else {
			if len(h.boxes) == 0 {
				problem(h.n, "Review gate has no box")
			}
			text := bodyText(h.body)
			for _, word := range []string{"screenshot", "video", "operator"} {
				if !strings.Contains(text, word) {
					problem(h.n, `Review gate lacks "`+word+`"`)
				}
			}
		}
	}
	var cells []string
	for _, name := range blocks[1:] {
		cells = append(cells, fmt.Sprintf("%s=%d", strings.ToLower(blockLabel.Replace(name)), counts[name]))
	}
	fmt.Fprintf(stdout, "%s  boxes=%d  %s\n", pr.title, len(boxes(pr.body)), strings.Join(cells, " "))
}

func checkLive(h block, problem diagnostic) {
	if !lanesHeader.MatchString(h.rest) {
		problem(h.n, "Verify, live lacks \"Ten lanes on `<swarm workers model>` at the PR head\" with the model filled in")
	}
	var numbers []float64
	for _, l := range h.boxes {
		if m := laneLabel.FindStringSubmatch(l.text); m != nil {
			// ASCII digits always parse; overflow yields +Inf as for JS Number.
			n, _ := strconv.ParseFloat(m[1], 64)
			numbers = append(numbers, n)
		}
	}
	slices.Sort(numbers)
	var labels []string
	for _, n := range numbers {
		labels = append(labels, numberText(n))
	}
	if joined := strings.Join(labels, ","); joined != "1,2,3,4,5,6,7,8,9,10" {
		problem(h.n, "lanes are ["+joined+"], expected 1 to 10")
	}
	for _, l := range h.boxes {
		m := laneLabel.FindStringSubmatch(l.text)
		switch {
		case m == nil:
			problem(l.n, "live box is not a lane")
		case !screenshot.MatchString(l.text):
			problem(l.n, "lane "+m[1]+" names no screenshot")
		case !strings.Contains(l.text, "Pass when"):
			problem(l.n, "lane "+m[1]+" has no pass predicate")
		}
	}
}

func numberText(n float64) string {
	if math.IsInf(n, 1) {
		return "Infinity"
	}
	if n < 1e21 {
		return strconv.FormatFloat(n, 'f', 0, 64)
	}
	return strconv.FormatFloat(n, 'e', -1, 64)
}
