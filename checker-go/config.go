package main

import (
	"fmt"
	"os"
	"strings"

	"github.com/BurntSushi/toml"
)

// Config is the checker config, the same TOML file the Python checker reads (docs/config.md).
// Only the fields the checker uses are read; the rest (target DDL, sampling) are the engine's.
type Config struct {
	Name            string      `toml:"name"`
	SourceTimezone  string      `toml:"source_timezone"`
	TargetSchema    string      `toml:"target_schema"`
	QuarantineTable string      `toml:"quarantine_table"`
	Source          Source      `toml:"source"`
	Tables          []Table     `toml:"tables"`
	Invariants      []Invariant `toml:"-"` // decoded through rawInvariant
}

type Source struct {
	Kind string `toml:"kind"`
}

type Table struct {
	Name          string      `toml:"name"`
	SourceTable   string      `toml:"source_table"`
	Key           string      `toml:"key"`
	ExpectedRatio *float64    `toml:"expected_ratio"`
	ChunkRows     int         `toml:"chunk_rows"`
	Columns       []Column    `toml:"columns"`
	Quarantine    *Quarantine `toml:"quarantine"`
}

type Column struct {
	Name   string `toml:"name"`
	Type   string `toml:"type"`
	Source string `toml:"source"`
	Target string `toml:"target"`
	Scale  *int   `toml:"scale"`
}

type Quarantine struct {
	Reason          string `toml:"reason"`
	OrphanCondition string `toml:"orphan_condition"`
}

type Invariant struct {
	Name        string `toml:"name"`
	Description string `toml:"description"`
	Target      string `toml:"target"`
	Source      *string
	Expected    any
}

// The raw invariant, decoded loosely: `source` and `expected` are each optional, and `expected` may be
// an integer, a float or a string.
type rawInvariant struct {
	Name        string  `toml:"name"`
	Description string  `toml:"description"`
	Target      string  `toml:"target"`
	Source      *string `toml:"source"`
	Expected    any     `toml:"expected"`
}

type rawConfig struct {
	Config
	RawInvariants []rawInvariant `toml:"invariants"`
}

func (t Table) ratio() float64 {
	if t.ExpectedRatio == nil {
		return 1.0
	}
	return *t.ExpectedRatio
}

func (c Column) scale() int {
	if c.Scale == nil {
		return 2
	}
	return *c.Scale
}

// LoadConfig reads and checks a config the way amigo/checker/config.py does, for the fields used here.
func LoadConfig(path string) (*Config, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var raw rawConfig
	if _, err := toml.Decode(string(data), &raw); err != nil {
		return nil, fmt.Errorf("%s: %w", path, err)
	}
	cfg := raw.Config
	cfg.Invariants = nil
	for _, r := range raw.RawInvariants {
		if (r.Source == nil) == (r.Expected == nil) {
			return nil, fmt.Errorf("invariant %s: set exactly one of `source` or `expected`", r.Name)
		}
		cfg.Invariants = append(cfg.Invariants, Invariant{r.Name, r.Description, r.Target, r.Source, r.Expected})
	}
	if cfg.TargetSchema == "" {
		cfg.TargetSchema = "app_next"
	}
	if cfg.QuarantineTable == "" {
		cfg.QuarantineTable = "amigo_meta.rejected_rows"
	}
	if cfg.Source.Kind != "" && cfg.Source.Kind != "postgres" {
		return nil, fmt.Errorf("the Go checker reads Postgres sources only; this config's source is %s", cfg.Source.Kind)
	}
	for i := range cfg.Tables {
		t := &cfg.Tables[i]
		if t.Key == "" {
			t.Key = "id"
		}
		if t.ChunkRows == 0 {
			t.ChunkRows = 10_000
		}
		if strings.SplitN(t.SourceTable, ".", 2)[0] == "amigo_landing" {
			return nil, fmt.Errorf("the checker must read the real source, never amigo_landing")
		}
		for _, c := range t.Columns {
			switch c.Type {
			case "text", "int", "numeric", "timestamp":
			default:
				return nil, fmt.Errorf("%s.%s: unknown column type %q", t.Name, c.Name, c.Type)
			}
		}
	}
	return &cfg, nil
}

// Render fills the {target} and {source_tz} placeholders in config SQL.
func (c *Config) Render(sql, targetSchema string) string {
	if targetSchema == "" {
		targetSchema = c.TargetSchema
	}
	return strings.ReplaceAll(strings.ReplaceAll(sql, "{target}", targetSchema), "{source_tz}", c.SourceTimezone)
}
