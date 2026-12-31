"""DDL that SQLAlchemy models cannot express: row-level security and immutability triggers."""

from __future__ import annotations

from app.models import IMMUTABLE, NOT_TENANT, Base

FUNCTIONS = """
CREATE OR REPLACE FUNCTION signet_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'table % is append-only', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE OR REPLACE FUNCTION signet_version_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE'
     OR ROW(NEW.id, NEW.org_id, NEW.document_id, NEW.number,
            NEW.kind, NEW.blob_id, NEW.sha256, NEW.size)
        IS DISTINCT FROM
        ROW(OLD.id, OLD.org_id, OLD.document_id, OLD.number,
            OLD.kind, OLD.blob_id, OLD.sha256, OLD.size)
  THEN
    RAISE EXCEPTION 'document versions are immutable' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION signet_completed_document() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.completed_at IS NOT NULL AND (
       NEW.current_version_id IS DISTINCT FROM OLD.current_version_id
    OR NEW.certificate_version_id IS DISTINCT FROM OLD.certificate_version_id
    OR NEW.completed_at IS DISTINCT FROM OLD.completed_at
    OR NEW.title IS DISTINCT FROM OLD.title
    OR NEW.org_id IS DISTINCT FROM OLD.org_id
    OR NEW.status NOT IN ('completed', 'archived', 'voided', 'disposed'))
  THEN
    RAISE EXCEPTION 'completed documents are immutable' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
""".strip()


def _trigger(name: str, table: str, when: str, function: str, each: str = "ROW") -> str:
    return (
        f"DROP TRIGGER IF EXISTS {name} ON {table};\n"
        f"CREATE TRIGGER {name} {when} ON {table} FOR EACH {each} EXECUTE FUNCTION {function}();"
    )


def trigger_sql() -> str:
    out = []
    for table in IMMUTABLE:
        out.append(_trigger("append_only", table, "BEFORE UPDATE OR DELETE", "signet_append_only"))
        out.append(
            _trigger("no_truncate", table, "BEFORE TRUNCATE", "signet_append_only", "STATEMENT")
        )
    out.append(
        _trigger("immutable", "document_versions", "BEFORE UPDATE OR DELETE",
                 "signet_version_immutable")
    )  # fmt: skip
    out.append(_trigger("completed", "documents", "BEFORE UPDATE", "signet_completed_document"))
    return "\n".join(out)


def rls_sql() -> str:
    """FORCE applies the policy to the table owner too, which is the application role."""
    out = []
    for table in sorted(Base.metadata.tables):
        if table in NOT_TENANT:
            continue
        out.append(
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;\n"
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;\n"
            f"DROP POLICY IF EXISTS tenant ON {table};\n"
            f"CREATE POLICY tenant ON {table} USING (\n"
            "  current_setting('app.system', true) = 'on'\n"
            "  OR org_id = nullif(current_setting('app.org_id', true), '')::uuid);"
        )
    return "\n".join(out)
