-- =====================================================================
-- v7.4.2  VARCHAR2 columns of the app schema switch from BYTE to CHAR length semantics
--
-- Why: the app truncates text in characters (a skill name to 120, a note to 400 ...) while the columns were
-- created with the database default of BYTE semantics. In AL32UTF8 a curly quote or an em dash is three bytes,
-- so a 120-character name can be 130 bytes and Oracle refuses it with ORA-12899. With CHAR semantics the column
-- holds what the app measured. (Columns declared 4000 keep Oracle's 4000-byte ceiling; the app binds anything
-- larger as a CLOB already, and db.py clips a value Oracle still refuses and retries, so nothing is lost either way.)
--
-- Run as the app schema owner in DBeaver: select the whole block and execute it as a script (Alt+X).
-- Safe to re-run: columns already in CHAR semantics are skipped. No data is changed, only the declared width.
-- =====================================================================
DECLARE
  v_sql VARCHAR2(400);
  v_n   PLS_INTEGER := 0;
BEGIN
  FOR c IN (SELECT c.table_name, c.column_name, c.char_length
              FROM user_tab_columns c
              JOIN user_tables t ON t.table_name = c.table_name   -- tables only: user_tab_columns lists the DAA_V_* views too
             WHERE c.table_name LIKE 'DAA\_%' ESCAPE '\'
               AND c.data_type = 'VARCHAR2'
               AND c.char_used = 'B'
             ORDER BY c.table_name, c.column_id) LOOP
    v_sql := 'ALTER TABLE ' || c.table_name || ' MODIFY (' || c.column_name || ' VARCHAR2(' || c.char_length || ' CHAR))';
    EXECUTE IMMEDIATE v_sql;
    v_n := v_n + 1;
  END LOOP;
  DBMS_OUTPUT.PUT_LINE(v_n || ' column(s) switched to CHAR semantics');
END;
/

-- Verify: should return 0 rows (views inherit their column semantics from the base tables)
SELECT c.table_name, c.column_name, c.char_length, c.char_used
  FROM user_tab_columns c
  JOIN user_tables t ON t.table_name = c.table_name
 WHERE c.table_name LIKE 'DAA\_%' ESCAPE '\' AND c.data_type = 'VARCHAR2' AND c.char_used = 'B';
