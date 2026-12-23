package main

import "fmt"

// The SQL the checker runs, built exactly as amigo/checker/normalize.py and queries.py build it, so both
// implementations ask Postgres the same questions. Parameters are positional here ($1...); Python names
// them. Every count and hash is computed inside Postgres.

const utcFormat = `YYYY-MM-DD"T"HH24:MI:SS.US"Z"`

func normalize(expr, typ string, scale int) string {
	switch typ {
	case "text":
		return fmt.Sprintf("NULLIF((%s)::text, '')", expr)
	case "int":
		return fmt.Sprintf("((%s)::bigint)", expr)
	case "numeric":
		return fmt.Sprintf("round((%s)::numeric, %d)", expr, scale)
	case "timestamp":
		return fmt.Sprintf("to_char((%s)::timestamptz AT TIME ZONE 'UTC', '%s')", expr, utcFormat)
	}
	panic("unknown column type " + typ)
}

func rowJSON(cols []Column, side string) string {
	values := ""
	for i, c := range cols {
		expr := c.Source
		if side == "target" {
			expr = c.Target
		}
		if i > 0 {
			values += ", "
		}
		values += normalize(expr, c.Type, c.scale())
	}
	return fmt.Sprintf("json_build_array(%s)::text", values)
}

func orderedHash(value, orderBy, where string) string {
	if where == "" {
		where = "true"
	}
	return fmt.Sprintf("encode(sha256(convert_to(string_agg(%s, E'\\n' ORDER BY %s) FILTER (WHERE %s), 'UTF8')), 'hex')",
		value, orderBy, where)
}

// orphanCondition is the table's quarantine rule. A rule that comes out NULL means "load the row", as
// in the Python checker (amigo/checker/queries.py).
func orphanCondition(t Table) string {
	if t.Quarantine != nil {
		return "coalesce((" + t.Quarantine.OrphanCondition + "), false)"
	}
	return "false"
}

// sourceDigestSQL: total, loadable, rows_hash, orphans, orphan_keys_hash over [$1, $2).
func sourceDigestSQL(cfg *Config, t Table, withRows bool) string {
	key := "s." + t.Key
	orphan := cfg.Render(orphanCondition(t), "")
	rowsHash := "NULL"
	if withRows {
		rowsHash = orderedHash(cfg.Render(rowJSON(t.Columns, "source"), ""), key, fmt.Sprintf("NOT (%s)", orphan))
	}
	return fmt.Sprintf(`
        SELECT count(*), count(*) FILTER (WHERE NOT (%s)), %s, count(*) FILTER (WHERE %s), %s
        FROM %s AS s
        WHERE %s >= $1 AND %s < $2`,
		orphan, rowsHash, orphan, orderedHash(key+"::text", key, orphan), t.SourceTable, key, key)
}

// targetDigestSQL: loaded, rows_hash over [$1, $2).
func targetDigestSQL(cfg *Config, t Table, schema string, withRows bool) string {
	key := "t." + t.Key
	rowsHash := "NULL"
	if withRows {
		rowsHash = orderedHash(cfg.Render(rowJSON(t.Columns, "target"), schema), key, "")
	}
	return fmt.Sprintf(`
        SELECT count(*), %s
        FROM %s.%s AS t
        WHERE %s >= $1 AND %s < $2`, rowsHash, schema, t.Name, key, key)
}

// quarantineDigestSQL: rejected, rejected_keys_hash for run $3 and table $4 over [$1, $2).
func quarantineDigestSQL(cfg *Config) string {
	key := "r.source_key::bigint"
	return fmt.Sprintf(`
        SELECT count(*), %s
        FROM %s AS r
        WHERE r.run_id = $3 AND r.table_name = $4 AND %s >= $1 AND %s < $2`,
		orderedHash("r.source_key", key, ""), cfg.QuarantineTable, key, key)
}

func sourceRowsSQL(cfg *Config, t Table) string {
	key := "s." + t.Key
	return fmt.Sprintf(`
        SELECT %s, %s FROM %s AS s
        WHERE %s >= $1 AND %s < $2 AND NOT (%s)
        ORDER BY %s`, key, cfg.Render(rowJSON(t.Columns, "source"), ""), t.SourceTable, key, key,
		cfg.Render(orphanCondition(t), ""), key)
}

func targetRowsSQL(cfg *Config, t Table, schema string) string {
	key := "t." + t.Key
	return fmt.Sprintf(`
        SELECT %s, %s FROM %s.%s AS t
        WHERE %s >= $1 AND %s < $2
        ORDER BY %s`, key, cfg.Render(rowJSON(t.Columns, "target"), schema), schema, t.Name, key, key, key)
}

func orphanKeysSQL(cfg *Config, t Table) string {
	key := "s." + t.Key
	return fmt.Sprintf(`
        SELECT %s FROM %s AS s
        WHERE %s >= $1 AND %s < $2 AND (%s)
        ORDER BY %s`, key, t.SourceTable, key, key, cfg.Render(orphanCondition(t), ""), key)
}

func quarantinedKeysSQL(cfg *Config) string {
	key := "r.source_key::bigint"
	return fmt.Sprintf(`
        SELECT %s FROM %s AS r
        WHERE r.run_id = $3 AND r.table_name = $4 AND %s >= $1 AND %s < $2
        ORDER BY %s`, key, cfg.QuarantineTable, key, key, key)
}

// chunkStartsSQL: every $1-th key of the source, in order.
func chunkStartsSQL(t Table) string {
	key := "s." + t.Key
	return fmt.Sprintf(`
        SELECT key FROM (
            SELECT %s AS key, row_number() OVER (ORDER BY %s) AS rn FROM %s AS s
        ) AS numbered
        WHERE (rn - 1) %% $1 = 0
        ORDER BY key`, key, key, t.SourceTable)
}
