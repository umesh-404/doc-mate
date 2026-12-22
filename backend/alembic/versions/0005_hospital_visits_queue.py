"""hospital model, OPD visits + token queue, job queue, review provenance

Adds facilities, departments, staff_assignments, visits, token_counters and
facility_counters; facility_id + uhid on patients; OPD context on encounters;
job bookkeeping on documents; review provenance + extraction keys on
clinical_items.

Backfill: creates a default facility ("DEFAULT") with a "General OPD"
department, attaches every existing patient to it (with a legacy UHID), and
assigns every existing user to it, so an upgraded deployment keeps working
under facility scoping.

The Procrastinate job-queue schema is a separate Alembic branch shipped by
the library (procrastinate.contrib.alembic:versions). This revision merges
that branch, so ``alembic upgrade head`` applies both.

Revision ID: 0005_hospital_visits_queue
Revises: 0004_security_hardening, procrastinate_0043
Create Date: 2026-12-22 10:00:00
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_hospital_visits_queue"
# Merges our chain with Procrastinate 3.12.0's last schema revision so there
# is a single head and ``alembic upgrade head`` applies both. When upgrading
# Procrastinate, add a merge revision on top of its new head.
down_revision: Union[str, Sequence[str], None] = ("0004_security_hardening", "procrastinate_0043")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_FACILITY_CODE = "DEFAULT"


def _ts() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def upgrade() -> None:
    # --- hospital model -----------------------------------------------------
    op.create_table(
        "facilities",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("hfr_id", sa.String(64), nullable=True, unique=True),
        sa.Column("state", sa.String(64), nullable=True),
        sa.Column("district", sa.String(64), nullable=True),
        sa.Column("timezone", sa.String(64), server_default="Asia/Kolkata", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        *_ts(),
    )
    op.create_table(
        "departments",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("facility_id", sa.UUID(), sa.ForeignKey("facilities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("token_prefix", sa.String(16), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        *_ts(),
        sa.UniqueConstraint("facility_id", "code", name="uq_departments_facility_code"),
    )
    op.create_index("ix_departments_facility_id", "departments", ["facility_id"])

    op.create_table(
        "staff_assignments",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("facility_id", sa.UUID(), sa.ForeignKey("facilities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("department_id", sa.UUID(), sa.ForeignKey("departments.id", ondelete="CASCADE"), nullable=True),
        sa.Column("role_context", sa.String(32), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        *_ts(),
        sa.UniqueConstraint(
            "user_id", "facility_id", "department_id", "role_context",
            name="uq_staff_assignments_user_scope_role",
        ),
    )
    op.create_index("ix_staff_assignments_user_id", "staff_assignments", ["user_id"])
    op.create_index("ix_staff_assignments_facility_id", "staff_assignments", ["facility_id"])
    op.create_index("ix_staff_assignments_department_id", "staff_assignments", ["department_id"])

    # --- patients: tenancy + hospital UHID ----------------------------------
    op.add_column("patients", sa.Column("facility_id", sa.UUID(), nullable=True))
    op.add_column("patients", sa.Column("uhid", sa.String(64), nullable=True))
    op.create_foreign_key(
        "patients_facility_id_fkey", "patients", "facilities", ["facility_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_index("ix_patients_facility_id", "patients", ["facility_id"])
    op.create_index("uq_patients_facility_uhid", "patients", ["facility_id", "uhid"], unique=True)

    # --- encounters: OPD context --------------------------------------------
    op.add_column("encounters", sa.Column("facility_id", sa.UUID(), nullable=True))
    op.add_column("encounters", sa.Column("department_id", sa.UUID(), nullable=True))
    op.add_column("encounters", sa.Column("practitioner_user_id", sa.UUID(), nullable=True))
    op.add_column("encounters", sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key("encounters_facility_id_fkey", "encounters", "facilities", ["facility_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("encounters_department_id_fkey", "encounters", "departments", ["department_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("encounters_practitioner_user_id_fkey", "encounters", "users", ["practitioner_user_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_encounters_facility_id", "encounters", ["facility_id"])
    op.create_index("ix_encounters_department_id", "encounters", ["department_id"])

    # --- documents: job bookkeeping -----------------------------------------
    op.add_column("documents", sa.Column("processing_attempts", sa.Integer(), server_default="0", nullable=False))
    op.add_column("documents", sa.Column("last_job_id", sa.BigInteger(), nullable=True))
    op.add_column("documents", sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("documents", sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True))

    # --- clinical items: review provenance + natural key --------------------
    op.add_column("clinical_items", sa.Column("review_status", sa.String(16), server_default="pending", nullable=False))
    op.add_column("clinical_items", sa.Column("verified_by_user_id", sa.UUID(), nullable=True))
    op.add_column("clinical_items", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("clinical_items", sa.Column("review_reason", sa.Text(), nullable=True))
    op.add_column("clinical_items", sa.Column("original_values", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("clinical_items", sa.Column("extraction_key", sa.String(64), nullable=True))
    op.create_foreign_key(
        "clinical_items_verified_by_user_id_fkey", "clinical_items", "users",
        ["verified_by_user_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index(
        "uq_clinical_items_document_extraction_key", "clinical_items",
        ["source_document_id", "extraction_key"], unique=True,
    )

    # --- OPD visits + counters ----------------------------------------------
    op.create_table(
        "visits",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("patient_id", sa.UUID(), sa.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("facility_id", sa.UUID(), sa.ForeignKey("facilities.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("department_id", sa.UUID(), sa.ForeignKey("departments.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("visit_date", sa.Date(), nullable=False),
        sa.Column("token_number", sa.Integer(), nullable=False),
        sa.Column("token_label", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), server_default="waiting", nullable=False),
        sa.Column("source", sa.String(16), server_default="walk_in", nullable=False),
        sa.Column("external_ref", sa.String(128), nullable=True),
        sa.Column("complaint", sa.Text(), nullable=True),
        sa.Column("assigned_doctor_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("encounter_id", sa.UUID(), sa.ForeignKey("encounters.id", ondelete="SET NULL"), nullable=True),
        sa.Column("manual_priority", sa.Integer(), nullable=True),
        sa.Column("priority_reason", sa.String(255), nullable=True),
        sa.Column("cancel_reason", sa.String(255), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("checked_in_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("called_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consult_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("no_show_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
        sa.UniqueConstraint("department_id", "visit_date", "token_number", name="uq_visits_department_day_token"),
        sa.CheckConstraint(
            "status IN ('waiting','called','in_consult','done','no_show','cancelled')",
            name="ck_visits_status",
        ),
    )
    op.create_index("ix_visits_patient_id", "visits", ["patient_id"])
    op.create_index("ix_visits_facility_id", "visits", ["facility_id"])
    op.create_index("ix_visits_assigned_doctor_id", "visits", ["assigned_doctor_id"])
    op.create_index("ix_visits_department_day_status", "visits", ["department_id", "visit_date", "status"])
    op.create_index(
        "uq_visits_patient_department_day_active", "visits",
        ["patient_id", "department_id", "visit_date"], unique=True,
        postgresql_where=sa.text("status IN ('waiting','called','in_consult')"),
    )

    op.create_table(
        "token_counters",
        sa.Column("department_id", sa.UUID(), sa.ForeignKey("departments.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("counter_date", sa.Date(), primary_key=True),
        sa.Column("last_value", sa.Integer(), nullable=False),
    )
    op.create_table(
        "facility_counters",
        sa.Column("facility_id", sa.UUID(), sa.ForeignKey("facilities.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("last_value", sa.Integer(), nullable=False),
    )

    _backfill()


def _backfill() -> None:
    bind = op.get_bind()
    # Existing verified items were accepted by a human: mirror that state.
    bind.execute(sa.text("UPDATE clinical_items SET review_status = 'verified' WHERE verified IS TRUE"))

    has_rows = bind.execute(
        sa.text("SELECT (SELECT count(*) FROM patients) + (SELECT count(*) FROM users)")
    ).scalar()
    if not has_rows:
        return  # fresh install: the admin creates real facilities

    facility_id = uuid.uuid4()
    department_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    bind.execute(
        sa.text(
            "INSERT INTO facilities (id, name, code, timezone, is_active, created_at, updated_at) "
            "VALUES (:id, 'Default facility', :code, 'Asia/Kolkata', true, :now, :now)"
        ),
        {"id": facility_id, "code": DEFAULT_FACILITY_CODE, "now": now},
    )
    bind.execute(
        sa.text(
            "INSERT INTO departments (id, facility_id, name, code, token_prefix, is_active, created_at, updated_at) "
            "VALUES (:id, :fid, 'General OPD', 'GEN', 'GEN', true, :now, :now)"
        ),
        {"id": department_id, "fid": facility_id, "now": now},
    )
    # Attach every patient, with a legacy UHID in registration order.
    bind.execute(
        sa.text(
            "UPDATE patients SET facility_id = :fid, "
            "uhid = COALESCE(patients.uhid, :prefix || lpad(numbered.rn::text, 6, '0')) "
            "FROM (SELECT id, row_number() OVER (ORDER BY created_at, id) AS rn FROM patients) AS numbered "
            "WHERE patients.id = numbered.id"
        ),
        {"fid": facility_id, "prefix": f"{DEFAULT_FACILITY_CODE}-LEGACY-"},
    )
    # Every existing user keeps access: facility-wide assignment in their role,
    # plus doctors on the General OPD department (for their worklist).
    users = bind.execute(sa.text("SELECT id, role::text FROM users")).all()
    for user_id, role in users:
        bind.execute(
            sa.text(
                "INSERT INTO staff_assignments (id, user_id, facility_id, department_id, role_context, "
                "is_active, created_at, updated_at) VALUES (:id, :uid, :fid, NULL, :role, true, :now, :now)"
            ),
            {"id": uuid.uuid4(), "uid": user_id, "fid": facility_id, "role": role, "now": now},
        )
        if role == "doctor":
            bind.execute(
                sa.text(
                    "INSERT INTO staff_assignments (id, user_id, facility_id, department_id, role_context, "
                    "is_active, created_at, updated_at) VALUES (:id, :uid, :fid, :did, 'doctor', true, :now, :now)"
                ),
                {"id": uuid.uuid4(), "uid": user_id, "fid": facility_id, "did": department_id, "now": now},
            )


def downgrade() -> None:
    op.drop_table("facility_counters")
    op.drop_table("token_counters")
    op.drop_index("uq_visits_patient_department_day_active", table_name="visits")
    op.drop_table("visits")

    op.drop_index("uq_clinical_items_document_extraction_key", table_name="clinical_items")
    op.drop_constraint("clinical_items_verified_by_user_id_fkey", "clinical_items", type_="foreignkey")
    for col in ("extraction_key", "original_values", "review_reason", "verified_at", "verified_by_user_id", "review_status"):
        op.drop_column("clinical_items", col)

    for col in ("processed_at", "processing_started_at", "last_job_id", "processing_attempts"):
        op.drop_column("documents", col)

    op.drop_index("ix_encounters_department_id", table_name="encounters")
    op.drop_index("ix_encounters_facility_id", table_name="encounters")
    op.drop_constraint("encounters_practitioner_user_id_fkey", "encounters", type_="foreignkey")
    op.drop_constraint("encounters_department_id_fkey", "encounters", type_="foreignkey")
    op.drop_constraint("encounters_facility_id_fkey", "encounters", type_="foreignkey")
    for col in ("ended_at", "practitioner_user_id", "department_id", "facility_id"):
        op.drop_column("encounters", col)

    op.drop_index("uq_patients_facility_uhid", table_name="patients")
    op.drop_index("ix_patients_facility_id", table_name="patients")
    op.drop_constraint("patients_facility_id_fkey", "patients", type_="foreignkey")
    op.drop_column("patients", "uhid")
    op.drop_column("patients", "facility_id")

    op.drop_table("staff_assignments")
    op.drop_table("departments")
    op.drop_table("facilities")
    # The Procrastinate branch is left in place (its revisions are irreversible).
