// amigo-check: a second, independent implementation of Amigo's checker, in Go.
//
// It reads the same checker config (TOML) and produces the same JSON report as the Python checker's
// verify mode (`amigo verify`), on read-only connections. Both implementations must agree on every
// planted bug and on the correct transforms; tests/test_go_checker.py runs them side by side.
//
//	amigo-check --config configs/demo.toml --schema app_next \
//	    --quarantine-table amigo_meta.rejected_rows --run-id run-123 [--output report.json]
//
// Exit status: 0 every check passed, 1 a check failed, 2 the checker refused to run or couldn't.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"
	"regexp"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

var (
	qualifiedName = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_$]*\.[A-Za-z_][A-Za-z0-9_$]*$`)
	schemaName    = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_$]*$`)
)

const noQuarantine = "(SELECT NULL::text AS run_id, NULL::text AS table_name, NULL::text AS source_key WHERE false)"

const writableTables = `
    SELECT n.nspname || '.' || c.relname
    FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname !~ '^pg_(toast|temp)'
      AND has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
    ORDER BY 1 LIMIT 5`

const writableSchemas = `
    SELECT n.nspname FROM pg_namespace AS n
    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname !~ '^pg_(toast|temp)'
      AND has_schema_privilege(n.oid, 'CREATE')
    ORDER BY 1 LIMIT 5`

type refused struct{ msg string }

func (r refused) Error() string { return r.msg }

func main() {
	configPath := flag.String("config", "", "checker config: tables, column mapping, invariants")
	schema := flag.String("schema", "", "target schema that holds the loaded tables")
	sourceEnv := flag.String("source-env", "SOURCE_DSN", "environment variable that holds the source DSN")
	targetEnv := flag.String("target-env", "TARGET_READ_DSN", "environment variable that holds the target DSN")
	quarantine := flag.String("quarantine-table", "", "where rows were set aside (columns table_name, source_key)")
	runID := flag.String("run-id", "", "only quarantined rows with this run_id (the table then needs a run_id column)")
	output := flag.String("output", "", "also write the JSON report to this file")
	flag.Parse()
	if *configPath == "" || *schema == "" {
		fmt.Fprintln(os.Stderr, "amigo-check: --config and --schema are required")
		os.Exit(2)
	}
	report, err := run(*configPath, *schema, os.Getenv(*sourceEnv), os.Getenv(*targetEnv), *quarantine, *runID)
	if err != nil {
		fmt.Fprintln(os.Stderr, "amigo-check:", err)
		os.Exit(2)
	}
	out, _ := json.MarshalIndent(report, "", "  ")
	fmt.Println(string(out))
	if *output != "" {
		if err := os.WriteFile(*output, append(out, '\n'), 0o644); err != nil {
			fmt.Fprintln(os.Stderr, "amigo-check:", err)
			os.Exit(2)
		}
	}
	fmt.Fprintf(os.Stderr, "amigo-check: %d/%d checks passed\n", report.ChecksPassed, report.ChecksTotal)
	if !report.Passed {
		os.Exit(1)
	}
}

func run(configPath, schema, sourceDSN, targetDSN, quarantineTable, runID string) (*Report, error) {
	cfg, err := LoadConfig(configPath)
	if err != nil {
		return nil, err
	}
	if sourceDSN == "" || targetDSN == "" {
		return nil, refused{"the source and target DSNs must be set (--source-env, --target-env)"}
	}
	if !schemaName.MatchString(schema) {
		return nil, refused{fmt.Sprintf("invalid schema name %q", schema)}
	}
	ctx := context.Background()
	src, err := openReadOnly(ctx, sourceDSN, "source")
	if err != nil {
		return nil, err
	}
	defer src.Rollback(ctx) //nolint:errcheck
	tgt, err := openReadOnly(ctx, targetDSN, "target")
	if err != nil {
		return nil, err
	}
	defer tgt.Rollback(ctx) //nolint:errcheck

	for _, t := range cfg.Tables {
		var missing bool
		if err := tgt.QueryRow(ctx, "SELECT to_regclass($1) IS NULL", schema+"."+t.Name).Scan(&missing); err != nil {
			return nil, err
		}
		if missing {
			return nil, refused{fmt.Sprintf("target: no table %s.%s", schema, t.Name)}
		}
	}
	reportID := "verify"
	switch {
	case quarantineTable == "":
		cfg.QuarantineTable = noQuarantine
	case !qualifiedName.MatchString(quarantineTable):
		return nil, refused{fmt.Sprintf("quarantine table must be schema.table, got %q", quarantineTable)}
	case runID != "":
		cfg.QuarantineTable, reportID = quarantineTable, runID
	default:
		cfg.QuarantineTable = fmt.Sprintf("(SELECT %s::text AS run_id, q.table_name::text AS table_name, "+
			"q.source_key::text AS source_key FROM %s AS q)", quoteLiteral(reportID), quarantineTable)
	}

	c := &Checker{ctx: ctx, src: src, tgt: tgt, cfg: cfg, schema: schema, runID: reportID}
	started := time.Now().UTC()
	var checks []*CheckResult
	for _, t := range cfg.Tables {
		ranges, err := c.PlanRanges(t)
		if err != nil {
			return nil, err
		}
		results, err := c.checkTable(t, ranges)
		if err != nil {
			return nil, err
		}
		checks = append(checks, results...)
	}
	for _, inv := range cfg.Invariants {
		r, err := c.invariant(inv)
		if err != nil {
			return nil, err
		}
		checks = append(checks, r)
	}
	passed := 0
	for _, r := range checks {
		if r.Passed {
			passed++
		}
	}
	return &Report{ConfigName: cfg.Name, RunID: reportID, TargetSchema: schema, StartedAt: started,
		FinishedAt: time.Now().UTC(), Passed: passed == len(checks), ChecksPassed: passed,
		ChecksTotal: len(checks), Checks: checks, Implementation: "go"}, nil
}

// openReadOnly connects in UTC, refuses a role that could change anything, and starts one read-only,
// repeatable-read transaction, so every query sees the same snapshot.
func openReadOnly(ctx context.Context, dsn, side string) (pgx.Tx, error) {
	conf, err := pgx.ParseConfig(dsn)
	if err != nil {
		return nil, fmt.Errorf("%s: %w", side, err)
	}
	conf.RuntimeParams["TimeZone"] = "UTC"
	conn, err := pgx.ConnectConfig(ctx, conf)
	if err != nil {
		return nil, fmt.Errorf("%s: %w", side, err)
	}
	var user string
	var superuser bool
	if err := conn.QueryRow(ctx, "SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user").
		Scan(&user, &superuser); err != nil {
		return nil, err
	}
	if superuser {
		return nil, refused{fmt.Sprintf("%s: role %s is a superuser. Connect as a role with SELECT-only grants.", side, user)}
	}
	var found []string
	for _, q := range []struct{ sql, label string }{{writableTables, "write access to "}, {writableSchemas, "CREATE on schema "}} {
		rows, err := conn.Query(ctx, q.sql)
		if err != nil {
			return nil, err
		}
		names, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil {
			return nil, err
		}
		if len(names) > 0 {
			found = append(found, q.label+strings.Join(names, ", "))
		}
	}
	if len(found) > 0 {
		return nil, refused{fmt.Sprintf("%s: role %s is not read-only (%s). Connect as a role with SELECT-only grants.",
			side, user, strings.Join(found, "; "))}
	}
	tx, err := conn.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	if err != nil {
		return nil, errors.Join(fmt.Errorf("%s", side), err)
	}
	return tx, nil
}

func quoteLiteral(s string) string {
	return "'" + strings.ReplaceAll(s, "'", "''") + "'"
}
