package main

import (
	"context"
	"encoding/json"
	"fmt"
	"math"
	"math/big"
	"sort"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"
)

// The checks, as amigo/checker/checks.py and run.py define them: per chunk, row_count, content_hash and
// quarantine; per table, the same counts and quarantine set over the whole key space; then the invariants.

const (
	maxSamples           = 5
	maxKeysListed        = 20
	maxFailuresListed    = 20
	maxFailuresExplained = 3
)

type sourceDigest struct {
	total, loadable, orphans int64
	rowsHash, orphanKeysHash *string
}

type targetDigest struct {
	loaded, rejected         int64
	rowsHash, rejectedHashes *string
}

type chunkOutcome struct {
	rng                               KeyRange
	rowCount, contentHash, quarantine *Failure
}

type Checker struct {
	ctx    context.Context
	src    pgx.Tx
	tgt    pgx.Tx
	cfg    *Config
	schema string
	runID  string
}

func (c *Checker) sourceDigest(t Table, rng KeyRange, withRows bool) (sourceDigest, error) {
	var d sourceDigest
	err := c.src.QueryRow(c.ctx, sourceDigestSQL(c.cfg, t, withRows), rng.Lo, rng.Hi).
		Scan(&d.total, &d.loadable, &d.rowsHash, &d.orphans, &d.orphanKeysHash)
	return d, err
}

func (c *Checker) targetDigest(t Table, rng KeyRange, withRows bool) (targetDigest, error) {
	var d targetDigest
	if err := c.tgt.QueryRow(c.ctx, targetDigestSQL(c.cfg, t, c.schema, withRows), rng.Lo, rng.Hi).
		Scan(&d.loaded, &d.rowsHash); err != nil {
		return d, err
	}
	err := c.tgt.QueryRow(c.ctx, quarantineDigestSQL(c.cfg), rng.Lo, rng.Hi, c.runID, t.Name).
		Scan(&d.rejected, &d.rejectedHashes)
	return d, err
}

// roundHalfEven is Python's round(): the expected row count uses it.
func expectedRows(t Table, total int64) int64 {
	return int64(math.RoundToEven(float64(total) * t.ratio()))
}

func compareRowCount(t Table, rng *KeyRange, s sourceDigest, d targetDigest) *Failure {
	expected, actual := expectedRows(t, s.total), d.loaded+d.rejected
	if actual == expected {
		return nil
	}
	return newFailure(rng, fmt.Sprintf("%s: expected %d rows (loaded + quarantined), found %d (%d loaded + %d quarantined)",
		t.Name, expected, actual, d.loaded, d.rejected), expected, actual)
}

func eqPtr(a, b *string) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return *a == *b
}

func ptrValue(p *string) any {
	if p == nil {
		return nil
	}
	return *p
}

func compareContentHash(t Table, rng KeyRange, s sourceDigest, d targetDigest) *Failure {
	if eqPtr(s.rowsHash, d.rowsHash) {
		return nil
	}
	return newFailure(&rng, fmt.Sprintf("%s: row contents differ in key range %s", t.Name, rng.Label()),
		ptrValue(s.rowsHash), ptrValue(d.rowsHash))
}

func compareQuarantine(t Table, rng *KeyRange, s sourceDigest, d targetDigest) *Failure {
	if s.orphans == d.rejected && eqPtr(s.orphanKeysHash, d.rejectedHashes) {
		return nil
	}
	where := "the whole table"
	if rng != nil {
		where = rng.Label()
	}
	return newFailure(rng, fmt.Sprintf("%s: %d orphan rows in %s, but %d quarantined, or not the same keys",
		t.Name, s.orphans, where, d.rejected), s.orphans, d.rejected)
}

func (c *Checker) checkChunk(t Table, rng KeyRange) (chunkOutcome, error) {
	s, err := c.sourceDigest(t, rng, true)
	if err != nil {
		return chunkOutcome{}, fmt.Errorf("source %s %s: %w", t.Name, rng.Label(), err)
	}
	d, err := c.targetDigest(t, rng, true)
	if err != nil {
		return chunkOutcome{}, fmt.Errorf("target %s %s: %w", t.Name, rng.Label(), err)
	}
	r := rng
	return chunkOutcome{rng, compareRowCount(t, &r, s, d), compareContentHash(t, rng, s, d), compareQuarantine(t, &r, s, d)}, nil
}

// PlanRanges splits the source key space into ranges of about chunk_rows rows; the first starts at MinKey
// and the last ends at MaxKey, so a target row with an invented key is still compared.
func (c *Checker) PlanRanges(t Table) ([]KeyRange, error) {
	rows, err := c.src.Query(c.ctx, chunkStartsSQL(t), t.ChunkRows)
	if err != nil {
		return nil, err
	}
	starts, err := pgx.CollectRows(rows, pgx.RowTo[int64])
	if err != nil {
		return nil, err
	}
	if len(starts) == 0 {
		return []KeyRange{{MinKey, MaxKey}}, nil
	}
	bounds := append([]int64{MinKey}, starts[1:]...)
	bounds = append(bounds, MaxKey)
	out := make([]KeyRange, 0, len(bounds)-1)
	for i := 0; i+1 < len(bounds); i++ {
		out = append(out, KeyRange{bounds[i], bounds[i+1]})
	}
	return out, nil
}

func (c *Checker) checkTable(t Table, ranges []KeyRange) ([]*CheckResult, error) {
	var outcomes []chunkOutcome
	for _, rng := range ranges {
		o, err := c.checkChunk(t, rng)
		if err != nil {
			return nil, err
		}
		outcomes = append(outcomes, o)
	}
	whole := KeyRange{MinKey, MaxKey}
	ws, err := c.sourceDigest(t, whole, false)
	if err != nil {
		return nil, err
	}
	wt, err := c.targetDigest(t, whole, false)
	if err != nil {
		return nil, err
	}
	pick := func(f func(chunkOutcome) *Failure) []*Failure {
		out := make([]*Failure, len(outcomes))
		for i, o := range outcomes {
			out[i] = f(o)
		}
		return out
	}
	rowCount := result(t, "row_count", len(outcomes), pick(func(o chunkOutcome) *Failure { return o.rowCount }),
		compareRowCount(t, nil, ws, wt), expectedRows(t, ws.total), wt.loaded+wt.rejected,
		"source rows = loaded + quarantined, per chunk and in total")
	content := result(t, "content_hash", len(outcomes), pick(func(o chunkOutcome) *Failure { return o.contentHash }),
		nil, nil, nil, "normalized row contents hash the same, per chunk")
	quarantine := result(t, "quarantine", len(outcomes), pick(func(o chunkOutcome) *Failure { return o.quarantine }),
		compareQuarantine(t, nil, ws, wt), ws.orphans, wt.rejected,
		"quarantined keys = orphan keys found by the checker, per chunk and in total")
	if err := c.explainContent(t, content); err != nil {
		return nil, err
	}
	if err := c.explainQuarantine(t, quarantine); err != nil {
		return nil, err
	}
	return []*CheckResult{rowCount, content, quarantine}, nil
}

func result(t Table, kind string, checked int, chunkFailures []*Failure, whole *Failure, source, target any,
	description string) *CheckResult {
	var failures []*Failure
	failed := 0
	for _, f := range chunkFailures {
		if f != nil {
			failures = append(failures, f)
			failed++
		}
	}
	if whole != nil {
		failures = append(failures, whole)
	}
	notShown := 0
	if len(failures) > maxFailuresListed {
		notShown = len(failures) - maxFailuresListed
		failures = failures[:maxFailuresListed]
	}
	if failures == nil {
		failures = []*Failure{}
	}
	name := t.Name
	return &CheckResult{Name: t.Name + "." + kind, Kind: kind, Table: &name, Description: description,
		Passed: len(failures) == 0, ChunksChecked: &checked, ChunksFailed: &failed,
		SourceValue: source, TargetValue: target, Failures: failures, FailuresNotShown: notShown}
}

func (c *Checker) explainContent(t Table, r *CheckResult) error {
	n := 0
	for _, f := range r.Failures {
		if f.KeyRange == nil || n == maxFailuresExplained {
			continue
		}
		n++
		samples, err := c.sampleMismatches(t, *f.KeyRange)
		if err != nil {
			return err
		}
		f.Samples = samples
	}
	return nil
}

func (c *Checker) explainQuarantine(t Table, r *CheckResult) error {
	n := 0
	for _, f := range r.Failures {
		if f.KeyRange == nil || n == maxFailuresExplained {
			continue
		}
		n++
		orphans, err := c.keys(c.src, orphanKeysSQL(c.cfg, t), f.KeyRange.Lo, f.KeyRange.Hi)
		if err != nil {
			return err
		}
		quarantined, err := c.keys(c.tgt, quarantinedKeysSQL(c.cfg), f.KeyRange.Lo, f.KeyRange.Hi, c.runID, t.Name)
		if err != nil {
			return err
		}
		f.MissingFromQuarantine, f.WronglyQuarantined = difference(orphans, quarantined), difference(quarantined, orphans)
	}
	return nil
}

func (c *Checker) keys(tx pgx.Tx, query string, args ...any) (map[int64]bool, error) {
	rows, err := tx.Query(c.ctx, query, args...)
	if err != nil {
		return nil, err
	}
	keys, err := pgx.CollectRows(rows, pgx.RowTo[int64])
	out := map[int64]bool{}
	for _, k := range keys {
		out[k] = true
	}
	return out, err
}

func difference(a, b map[int64]bool) []int64 {
	out := []int64{}
	for k := range a {
		if !b[k] {
			out = append(out, k)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	if len(out) > maxKeysListed {
		out = out[:maxKeysListed]
	}
	return out
}

func (c *Checker) rowsByKey(tx pgx.Tx, query string, rng KeyRange) (map[int64]string, error) {
	rows, err := tx.Query(c.ctx, query, rng.Lo, rng.Hi)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := map[int64]string{}
	for rows.Next() {
		var k int64
		var row string
		if err := rows.Scan(&k, &row); err != nil {
			return nil, err
		}
		out[k] = row
	}
	return out, rows.Err()
}

func (c *Checker) sampleMismatches(t Table, rng KeyRange) ([]Sample, error) {
	src, err := c.rowsByKey(c.src, sourceRowsSQL(c.cfg, t), rng)
	if err != nil {
		return nil, err
	}
	tgt, err := c.rowsByKey(c.tgt, targetRowsSQL(c.cfg, t, c.schema), rng)
	if err != nil {
		return nil, err
	}
	keys := map[int64]bool{}
	for k := range src {
		keys[k] = true
	}
	for k := range tgt {
		keys[k] = true
	}
	sorted := make([]int64, 0, len(keys))
	for k := range keys {
		sorted = append(sorted, k)
	}
	sort.Slice(sorted, func(i, j int) bool { return sorted[i] < sorted[j] })
	names := make([]string, len(t.Columns))
	for i, col := range t.Columns {
		names[i] = col.Name
	}
	samples := []Sample{}
	for _, k := range sorted {
		s, sok := src[k]
		d, dok := tgt[k]
		if sok && dok && s == d {
			continue
		}
		samples = append(samples, Sample{Key: k, Source: asDict(names, s, sok), Target: asDict(names, d, dok)})
		if len(samples) == maxSamples {
			break
		}
	}
	return samples, nil
}

// asDict reads one row's JSON array the way Python's json.loads does: integers stay integers, other
// numbers become floats.
func asDict(names []string, rowJSON string, ok bool) map[string]any {
	if !ok {
		return nil
	}
	dec := json.NewDecoder(strings.NewReader(rowJSON))
	dec.UseNumber()
	var values []any
	if err := dec.Decode(&values); err != nil {
		return map[string]any{"_error": err.Error()}
	}
	out := map[string]any{}
	for i, v := range values {
		if n, isNum := v.(json.Number); isNum {
			if i64, err := n.Int64(); err == nil && !strings.ContainsAny(n.String(), ".eE") {
				v = i64
			} else if f, err := n.Float64(); err == nil {
				v = f
			}
		}
		if i < len(names) {
			out[names[i]] = v
		}
	}
	return out
}

// ---------------------------------------------------------------- invariants

func (c *Checker) invariant(inv Invariant) (*CheckResult, error) {
	actual, err := c.scalar(c.tgt, c.cfg.Render(inv.Target, c.schema))
	if err != nil {
		return nil, fmt.Errorf("invariant %s (target): %w", inv.Name, err)
	}
	expected := inv.Expected
	if inv.Source != nil {
		if expected, err = c.scalar(c.src, c.cfg.Render(*inv.Source, "")); err != nil {
			return nil, fmt.Errorf("invariant %s (source): %w", inv.Name, err)
		}
	}
	expected, actual = jsonable(expected), jsonable(actual)
	passed := same(expected, actual)
	failures := []*Failure{}
	if !passed {
		failures = append(failures, newFailure(nil, fmt.Sprintf("invariant %s: expected %s, found %s", inv.Name,
			pyStr(expected), pyStr(actual)), expected, actual))
	}
	return &CheckResult{Name: "invariant." + inv.Name, Kind: "invariant", Description: inv.Description,
		Passed: passed, SourceValue: expected, TargetValue: actual, Failures: failures}, nil
}

func (c *Checker) scalar(tx pgx.Tx, query string) (any, error) {
	rows, err := tx.Query(c.ctx, query)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	if !rows.Next() {
		return nil, rows.Err()
	}
	values, err := rows.Values()
	if err != nil || len(values) == 0 {
		return nil, err
	}
	return values[0], nil
}

// jsonable turns a database value into what the Python report holds: a whole decimal is an integer,
// another decimal is its text.
func jsonable(v any) any {
	switch x := v.(type) {
	case pgtype.Numeric:
		if !x.Valid {
			return nil
		}
		r := new(big.Rat).SetInt(x.Int)
		if x.Exp > 0 {
			r.Mul(r, new(big.Rat).SetInt(new(big.Int).Exp(big.NewInt(10), big.NewInt(int64(x.Exp)), nil)))
		} else if x.Exp < 0 {
			r.Quo(r, new(big.Rat).SetInt(new(big.Int).Exp(big.NewInt(10), big.NewInt(int64(-x.Exp)), nil)))
		}
		if r.IsInt() {
			if r.Num().IsInt64() {
				return r.Num().Int64()
			}
			return r.Num().String()
		}
		return numericText(x)
	case int32:
		return int64(x)
	case int16:
		return int64(x)
	case int:
		return int64(x)
	case time.Time:
		return x.UTC().Format(time.RFC3339Nano)
	}
	return v
}

// numericText prints a Postgres numeric the way Postgres (and Python's Decimal) does, keeping its scale.
func numericText(n pgtype.Numeric) string {
	digits := n.Int.String()
	neg := strings.HasPrefix(digits, "-")
	digits = strings.TrimPrefix(digits, "-")
	if n.Exp >= 0 {
		digits += strings.Repeat("0", int(n.Exp))
	} else {
		scale := int(-n.Exp)
		if len(digits) <= scale {
			digits = strings.Repeat("0", scale-len(digits)+1) + digits
		}
		digits = digits[:len(digits)-scale] + "." + digits[len(digits)-scale:]
	}
	if neg {
		return "-" + digits
	}
	return digits
}

// same: equal as text when either side is text, else as numbers (Decimal(1250) == 1250 in Python).
func same(a, b any) bool {
	_, as := a.(string)
	_, bs := b.(string)
	if as || bs {
		return pyStr(a) == pyStr(b)
	}
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	fa, aok := toFloat(a)
	fb, bok := toFloat(b)
	if aok && bok {
		return fa == fb
	}
	return fmt.Sprint(a) == fmt.Sprint(b)
}

func toFloat(v any) (float64, bool) {
	switch x := v.(type) {
	case int64:
		return float64(x), true
	case float64:
		return x, true
	case float32:
		return float64(x), true
	}
	return 0, false
}

// pyStr formats a value as Python's str() would in the report's messages.
func pyStr(v any) string {
	switch x := v.(type) {
	case nil:
		return "None"
	case bool:
		if x {
			return "True"
		}
		return "False"
	}
	return fmt.Sprint(v)
}
