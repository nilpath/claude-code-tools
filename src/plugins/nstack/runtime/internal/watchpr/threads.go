package watchpr

import (
	"math"
	"regexp"
	"strconv"
	"strings"
)

type comment struct {
	Author  text     `json:"authorLogin"`
	Body    text     `json:"body"`
	Path    text     `json:"path"`
	Line    *float64 `json:"line"`
	Created text     `json:"createdAt"`
}
type thread struct {
	ID       text     `json:"id"`
	Comment  *comment `json:"firstComment"`
	Resolved bool     `json:"resolved"`
}
type threadPage struct {
	Threads []thread `json:"threads"`
	Cursor  text     `json:"endCursor"`
}
type unresolved struct {
	ID      text     `json:"id"`
	Comment *comment `json:"firstComment"`
	Bugbot  bool     `json:"isBugbot"`
	Passes  int      `json:"bugbotReviewPasses"`
}

func (r *reader) cursor(obj map[string]raw, path string) text {
	page := r.obj(obj["pageInfo"], path+".pageInfo")
	hasNext := r.boolean(page["hasNextPage"], path+".pageInfo.hasNextPage")
	cursor := r.str(page["endCursor"], path+".pageInfo.endCursor", true)
	if !hasNext || cursor.String() == "" {
		return ""
	}
	return cursor
}
func (r *reader) comment(v raw) *comment {
	obj := r.obj(v, "review comment")
	c := comment{}
	if a := obj["author"]; string(a) != "null" {
		author := r.obj(a, "review comment.author")
		c.Author = r.str(author["login"], "review comment.author.login", true)
	}
	c.Body = r.str(obj["body"], "review comment.body", false)
	c.Path = r.str(obj["path"], "review comment.path", true)
	if line := obj["line"]; string(line) != "null" {
		n, err := strconv.ParseFloat(string(line), 64)
		if err != nil || math.IsInf(n, 0) || n != math.Trunc(n) {
			r.missing("review comment.line", line)
		} else {
			c.Line = &n
		}
	}
	c.Created = r.str(obj["createdAt"], "review comment.createdAt", false)
	return &c
}
func parseThreadPage(v raw) (threadPage, error) {
	r := reader{}
	obj := r.obj(r.at(v, "data", "repository", "pullRequest", "reviewThreads"), "reviewThreads")
	page := threadPage{Threads: []thread{}}
	for _, v := range r.list(obj["nodes"], "reviewThreads.nodes") {
		t := r.obj(v, "review thread")
		resolved := r.boolean(t["isResolved"], "review thread.isResolved")
		comments := r.list(r.at(v, "comments", "nodes"), "review thread.comments.nodes")
		id := r.str(t["id"], "review thread.id", false)
		var first *comment
		if len(comments) > 0 {
			first = r.comment(comments[0])
		}
		page.Threads = append(page.Threads, thread{id, first, resolved})
	}
	page.Cursor = r.cursor(obj, "reviewThreads")
	return page, r.err
}
func containsAny(s string, subs ...string) bool {
	for _, sub := range subs {
		if strings.Contains(s, sub) {
			return true
		}
	}
	return false
}
func (c *comment) bugbot() bool {
	if c == nil {
		return false
	}
	author := strings.ToLower(c.Author.String())
	return strings.Contains(author, "bugbot") || (author == "cursor" && containsAny(strings.ToLower(c.Body.String()), "bugbot", "cursor_automation_id", "agentic security review", "description start", "severity"))
}

var runIDs = []*regexp.Regexp{
	regexp.MustCompile("RUN_ID:[" + jsSpace + "]*([a-zA-Z0-9_.:-]+)"),
	regexp.MustCompile("CURSOR_AUTOMATION_ID:[" + jsSpace + "]*([a-zA-Z0-9_.:-]+)"),
}

func buildThreads(threads []thread) []unresolved {
	keys := map[string]bool{}
	anyBot := false
	for _, t := range threads {
		if !t.Comment.bugbot() {
			continue
		}
		anyBot = true
		for _, pattern := range runIDs {
			if match := pattern.FindStringSubmatch(t.Comment.Body.String()); match != nil {
				keys[match[1]] = true
				break
			}
		}
	}
	passes := len(keys)
	if passes == 0 && anyBot {
		passes = 1
	}
	out := []unresolved{}
	for _, t := range threads {
		if !t.Resolved {
			out = append(out, unresolved{t.ID, t.Comment, t.Comment.bugbot(), passes})
		}
	}
	return out
}
func (run runner) threads(p pr) ([]unresolved, error) {
	var all []thread
	for after := ""; ; {
		v, err := run.graphql(reviewThreadsQuery, p, after)
		if err != nil {
			return nil, err
		}
		page, err := parseThreadPage(v)
		if err != nil {
			return nil, err
		}
		all = append(all, page.Threads...)
		after = page.Cursor.String()
		if after == "" {
			return buildThreads(all), nil
		}
	}
}
