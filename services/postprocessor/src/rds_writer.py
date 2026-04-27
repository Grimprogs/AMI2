# -*- coding: utf-8 -*-
import psycopg2
import os
import json
from validator import AuditResult, PartResult


def get_db_connection():
    return psycopg2.connect(
        host     = os.environ["RDS_HOST"],
        port     = int(os.environ.get("RDS_PORT", 5432)),
        dbname   = os.environ["RDS_DBNAME"],
        user     = os.environ["RDS_USER"],
        password = os.environ["RDS_PASSWORD"]
    )


def create_tables_if_not_exist(conn):
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS audit_results (
                id               SERIAL PRIMARY KEY,
                interview_id     VARCHAR(50) UNIQUE NOT NULL,
                surveyor         TEXT,
                interview_date   VARCHAR(20),
                combined_score   NUMERIC(6,2) NOT NULL,
                needs_review     BOOLEAN DEFAULT FALSE,
                gps_flag         BOOLEAN DEFAULT FALSE,
                gps_note         TEXT,
                created_at       TIMESTAMP DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS part_results (
                id                SERIAL PRIMARY KEY,
                interview_id      VARCHAR(50) NOT NULL,
                part              VARCHAR(20) NOT NULL,
                interview_type    VARCHAR(20) NOT NULL,
                final_score       NUMERIC(6,2) NOT NULL,
                total_questions   INT,
                questions_asked   INT,
                questions_skipped INT,
                questions_matched INT,
                coverage_percent  NUMERIC(5,2),
                match_percent     NUMERIC(5,2),
                mismatched_list   JSONB,
                needs_review      BOOLEAN DEFAULT FALSE,
                overall_notes     TEXT,
                fake_indicators   JSONB,
                forced_indicators JSONB,
                UNIQUE (interview_id, part),
                FOREIGN KEY (interview_id)
                    REFERENCES audit_results(interview_id)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS parameter_scores (
                id               SERIAL PRIMARY KEY,
                interview_id     VARCHAR(50) NOT NULL,
                part             VARCHAR(20) NOT NULL,
                parameter_id     INT NOT NULL,
                parameter_name   TEXT NOT NULL,
                score            INT NOT NULL,
                points           NUMERIC(5,2) NOT NULL,
                justification    TEXT,
                UNIQUE (interview_id, part, parameter_id),
                FOREIGN KEY (interview_id)
                    REFERENCES audit_results(interview_id)
                    ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_audit_interview_id
                ON audit_results(interview_id);
            CREATE INDEX IF NOT EXISTS idx_audit_needs_review
                ON audit_results(needs_review);
            CREATE INDEX IF NOT EXISTS idx_audit_surveyor
                ON audit_results(surveyor);
            CREATE INDEX IF NOT EXISTS idx_part_interview_id
                ON part_results(interview_id);
        """)
        conn.commit()


def write_part_result(cur, interview_id: str, part: PartResult):
    """Upsert one part result + its parameter scores."""
    cur.execute("""
        INSERT INTO part_results (
            interview_id, part, interview_type, final_score,
            total_questions, questions_asked, questions_skipped,
            questions_matched, coverage_percent, match_percent,
            mismatched_list, needs_review, overall_notes,
            fake_indicators, forced_indicators
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        )
        ON CONFLICT (interview_id, part) DO UPDATE SET
            interview_type    = EXCLUDED.interview_type,
            final_score       = EXCLUDED.final_score,
            questions_asked   = EXCLUDED.questions_asked,
            questions_skipped = EXCLUDED.questions_skipped,
            questions_matched = EXCLUDED.questions_matched,
            coverage_percent  = EXCLUDED.coverage_percent,
            match_percent     = EXCLUDED.match_percent,
            mismatched_list   = EXCLUDED.mismatched_list,
            needs_review      = EXCLUDED.needs_review,
            overall_notes     = EXCLUDED.overall_notes,
            fake_indicators   = EXCLUDED.fake_indicators,
            forced_indicators = EXCLUDED.forced_indicators
    """, (
        interview_id,
        part.part,
        part.interview_type.value,
        part.final_score,
        part.total_questions,
        part.questions_asked,
        part.questions_skipped,
        part.questions_matched,
        part.coverage_percent,
        part.match_percent,
        json.dumps(part.mismatched_list),
        part.needs_review,
        part.overall_notes,
        json.dumps(part.fake_indicators),
        json.dumps(part.forced_indicators)
    ))

    # Delete old parameter scores for this part then reinsert
    cur.execute(
        "DELETE FROM parameter_scores WHERE interview_id = %s AND part = %s",
        (interview_id, part.part)
    )
    for param in part.parameters:
        cur.execute("""
            INSERT INTO parameter_scores (
                interview_id, part, parameter_id, parameter_name,
                score, points, justification
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (
            interview_id,
            part.part,
            param.parameter_id,
            param.parameter_name,
            param.score,
            param.points,
            param.justification
        ))


def write_audit_result(result: AuditResult) -> bool:
    conn = get_db_connection()
    try:
        create_tables_if_not_exist(conn)

        with conn.cursor() as cur:
            # Upsert main audit record
            cur.execute("""
                INSERT INTO audit_results (
                    interview_id, surveyor, interview_date,
                    combined_score, needs_review, gps_flag, gps_note
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (interview_id) DO UPDATE SET
                    combined_score = EXCLUDED.combined_score,
                    needs_review   = EXCLUDED.needs_review,
                    gps_flag       = EXCLUDED.gps_flag,
                    gps_note       = EXCLUDED.gps_note
            """, (
                result.interview_id,
                result.surveyor,
                result.date,
                result.combined_score,
                result.needs_review,
                result.gps_flag,
                result.gps_note
            ))

            # Write both parts
            write_part_result(cur, result.interview_id, result.part1)
            write_part_result(cur, result.interview_id, result.part2)

            conn.commit()
            print(f"[PostProc] Written to RDS: {result.interview_id} "
                  f"| Combined: {result.combined_score} "
                  f"| P1: {result.part1.final_score} "
                  f"| P2: {result.part2.final_score}")
            return True

    except Exception as e:
        conn.rollback()
        print(f"[PostProc] RDS write failed: {e}")
        raise
    finally:
        conn.close()

