package main

import (
	"fmt"
	"math"
	"time"
)

// The report, field for field the JSON of amigo/checker/report.py.

const (
	MinKey int64 = math.MinInt64
	MaxKey int64 = math.MaxInt64
)

type KeyRange struct {
	Lo int64 `json:"lo"`
	Hi int64 `json:"hi"`
}

func (r KeyRange) Label() string {
	lo, hi := fmt.Sprint(r.Lo), fmt.Sprint(r.Hi)
	if r.Lo == MinKey {
		lo = "-inf"
	}
	if r.Hi == MaxKey {
		hi = "+inf"
	}
	return fmt.Sprintf("[%s, %s)", lo, hi)
}

type Sample struct {
	Key    int64          `json:"key"`
	Source map[string]any `json:"source"`
	Target map[string]any `json:"target"`
}

type Failure struct {
	KeyRange              *KeyRange `json:"key_range"`
	Message               string    `json:"message"`
	SourceValue           any       `json:"source_value"`
	TargetValue           any       `json:"target_value"`
	Samples               []Sample  `json:"samples"`
	MissingFromQuarantine []int64   `json:"missing_from_quarantine"`
	WronglyQuarantined    []int64   `json:"wrongly_quarantined"`
}

func newFailure(rng *KeyRange, msg string, source, target any) *Failure {
	return &Failure{KeyRange: rng, Message: msg, SourceValue: source, TargetValue: target,
		Samples: []Sample{}, MissingFromQuarantine: []int64{}, WronglyQuarantined: []int64{}}
}

type CheckResult struct {
	Name             string     `json:"name"`
	Kind             string     `json:"kind"`
	Table            *string    `json:"table"`
	Description      string     `json:"description"`
	Passed           bool       `json:"passed"`
	ChunksChecked    *int       `json:"chunks_checked"`
	ChunksFailed     *int       `json:"chunks_failed"`
	SourceValue      any        `json:"source_value"`
	TargetValue      any        `json:"target_value"`
	Failures         []*Failure `json:"failures"`
	FailuresNotShown int        `json:"failures_not_shown"`
}

type Report struct {
	ConfigName     string         `json:"config_name"`
	RunID          string         `json:"run_id"`
	TargetSchema   string         `json:"target_schema"`
	StartedAt      time.Time      `json:"started_at"`
	FinishedAt     time.Time      `json:"finished_at"`
	Passed         bool           `json:"passed"`
	ChecksPassed   int            `json:"checks_passed"`
	ChecksTotal    int            `json:"checks_total"`
	Checks         []*CheckResult `json:"checks"`
	Implementation string         `json:"implementation"` // "go"; the Python report leaves it out
}
