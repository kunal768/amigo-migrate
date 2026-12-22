package main

import (
	"strings"
	"testing"
)

func TestKeyRangeLabel(t *testing.T) {
	if got := (KeyRange{MinKey, 10}).Label(); got != "[-inf, 10)" {
		t.Fatal(got)
	}
	if got := (KeyRange{3, MaxKey}).Label(); got != "[3, +inf)" {
		t.Fatal(got)
	}
}

func TestNormalizeMatchesThePythonChecker(t *testing.T) {
	cases := map[string]string{
		"text":      "NULLIF((s.x)::text, '')",
		"int":       "((s.x)::bigint)",
		"numeric":   "round((s.x)::numeric, 2)",
		"timestamp": `to_char((s.x)::timestamptz AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')`,
	}
	for typ, want := range cases {
		if got := normalize("s.x", typ, 2); got != want {
			t.Errorf("%s: got %s", typ, got)
		}
	}
}

func TestExpectedRowsRoundsHalfToEvenLikePython(t *testing.T) {
	half := 0.5
	tbl := Table{ExpectedRatio: &half}
	if expectedRows(tbl, 5) != 2 || expectedRows(tbl, 7) != 4 { // round(2.5) == 2, round(3.5) == 4
		t.Fatal(expectedRows(tbl, 5), expectedRows(tbl, 7))
	}
}

func TestConfigLoadsTheDemoAndRefusesMongoDB(t *testing.T) {
	cfg, err := LoadConfig("../configs/demo.toml")
	if err != nil {
		t.Fatal(err)
	}
	if len(cfg.Tables) != 2 || cfg.Tables[0].Key != "id" || cfg.Tables[0].ChunkRows != 10_000 || len(cfg.Invariants) == 0 {
		t.Fatalf("%+v", cfg)
	}
	if _, err := LoadConfig("../configs/shop_mongo.toml"); err == nil || !strings.Contains(err.Error(), "Postgres sources only") {
		t.Fatal(err)
	}
}
