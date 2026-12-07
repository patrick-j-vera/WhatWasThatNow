"""Dedicated constraint tests for the P2-T3 migrations.

Every test builds its own throwaway SQLite database from the real migrations
in ``db/migrations/`` and proves each invariant behaviourally - by inserting,
updating, deleting and querying - never by reading DDL text. The suite uses
only the standard library (``sqlite3``, ``unittest``, ``tempfile``), makes no
network calls and writes nothing inside the repository tree; fixtures and the
migration runner live in the shared helper module ``schema_support``.

The cases are grouped by the plan rules they protect:

- RULE-1 (unique fingerprints): ``UniqueFingerprintTest``
- RULE-3 / RULE-4 (unknowns, separate dates): ``UnknownValueTest``
- RULE-2's participants-point-to-identifiers premise: ``IdentityTest``
- structure and referential integrity: ``StructureTest``
"""

import sqlite3
import unittest

from schema_support import FixtureDatabase, VALID_SHA256


class ConstraintTestCase(unittest.TestCase):
    """Base case: one migrated, throwaway database per test."""

    def setUp(self):
        self.db = FixtureDatabase()
        self.addCleanup(self.db.close)


class UniqueFingerprintTest(ConstraintTestCase):
    """RULE-1: each original file carries one lower-case SHA-256 fingerprint."""

    def test_a_second_file_with_the_same_sha256_is_rejected_and_the_first_survives(self):
        first_id = self.db.insert_source_file(sha256="b" * 64)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.insert_source_file(sha256="b" * 64)

        # The rejected insert did not remove or replace the first row.
        self.assertEqual(self.db.count("source_file"), 1)
        self.assertEqual(
            self.db.connection.execute(
                "SELECT id, sha256 FROM source_file"
            ).fetchall(),
            [(first_id, "b" * 64)],
        )

    def test_malformed_fingerprints_are_rejected(self):
        # 63 and 65 characters fail the exact length check; an upper-case
        # fingerprint and a non-hex character fail the character check.
        for value in ("a" * 63, "a" * 65, "A" * 64, "g" * 64):
            with self.subTest(sha256=value):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.db.insert_source_file(sha256=value)

    def test_two_genuinely_different_fingerprints_both_insert(self):
        first_id = self.db.insert_source_file(sha256="a" * 64)
        second_id = self.db.insert_source_file(sha256="b" * 64)
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(self.db.count("source_file"), 2)


class UnknownValueTest(ConstraintTestCase):
    """RULE-3 and RULE-4: unknown values are NULL, and dates stay separate."""

    def test_null_sent_at_with_unknown_precision_inserts(self):
        unknown_id = self.db.insert_communication(
            sent_at=None, sent_at_precision="unknown"
        )
        self.assertEqual(
            self.db.connection.execute(
                "SELECT sent_at, sent_at_precision FROM communication WHERE id = ?",
                (unknown_id,),
            ).fetchone(),
            (None, "unknown"),
        )

    def test_null_sent_at_with_a_real_precision_is_rejected(self):
        # A NULL (unknown) date must pair with the 'unknown' precision.
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.insert_communication(sent_at=None, sent_at_precision="second")

    def test_a_real_sent_at_with_unknown_precision_is_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.insert_communication(
                sent_at="2026-03-10T09:00:00-05:00", sent_at_precision="unknown"
            )

    def test_literal_unknown_sent_at_variants_are_rejected(self):
        # The literal string 'unknown' (any case or padding) is not a date.
        for value in ("unknown", "UNKNOWN", "Unknown", " unknown ", "\tunknown\n"):
            with self.subTest(sent_at=value):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.db.insert_communication(
                        sent_at=value, sent_at_precision="second"
                    )

    def test_document_sent_and_event_dates_stay_independent(self):
        source_file_id = self.db.insert_source_file()
        page_id = self.db.insert_page(source_file_id)
        communication_id = self.db.insert_communication(
            sent_at="2026-03-10T09:00:00-05:00",
            sent_at_precision="second",
            document_date="2026-03-03",
        )
        # Until P14 adds a statement table, an event date lives in the passage
        # text; storing it must not overwrite the communication's own dates.
        self.db.insert_passage(
            communication_id, page_id, "the February 1 call covered the launch"
        )

        sent_at, document_date = self.db.connection.execute(
            "SELECT sent_at, document_date FROM communication WHERE id = ?",
            (communication_id,),
        ).fetchone()
        passage_text = self.db.connection.execute(
            "SELECT text FROM passage WHERE communication_id = ?",
            (communication_id,),
        ).fetchone()[0]

        self.assertEqual(sent_at, "2026-03-10T09:00:00-05:00")
        self.assertEqual(document_date, "2026-03-03")
        self.assertIn("February 1", passage_text)
        # Each of the three dates is distinct and none replaced another.
        self.assertNotEqual(sent_at, document_date)
        self.assertNotIn("March 10", passage_text)
        self.assertNotIn("March 3", passage_text)

    def test_an_unknown_time_zone_is_distinguishable_from_a_real_one(self):
        unknown_id = self.db.insert_communication(time_zone=None)
        real_id = self.db.insert_communication(time_zone="America/New_York")

        rows = self.db.connection.execute(
            "SELECT id, time_zone FROM communication ORDER BY id"
        ).fetchall()
        self.assertEqual(
            rows,
            [(unknown_id, None), (real_id, "America/New_York")],
        )


class IdentityTest(ConstraintTestCase):
    """RULE-2's premise: participants point at durable identifiers."""

    def test_email_case_and_padding_collide_on_one_identifier(self):
        first_id = self.db.insert_identifier("email", "Someone@Example.com")
        for value in (" someone@example.com ", "SOMEONE@example.com",
                      "\tsomeone@example.com\n"):
            with self.subTest(value=value):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.db.insert_identifier("email", value)

        self.assertEqual(self.db.count("identifier"), 1)
        self.assertEqual(
            self.db.connection.execute(
                "SELECT id FROM identifier WHERE type = 'email'"
            ).fetchone(),
            (first_id,),
        )

    def test_phone_punctuation_variants_collide_on_one_identifier(self):
        first_id = self.db.insert_identifier("phone", "+1 555 010 0182")
        for value in ("+15550100182", "+1 (555) 010-0182", "1-555-010-0182"):
            with self.subTest(value=value):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.db.insert_identifier("phone", value)

        self.assertEqual(self.db.count("identifier"), 1)
        self.assertEqual(
            self.db.connection.execute(
                "SELECT id FROM identifier WHERE type = 'phone'"
            ).fetchone(),
            (first_id,),
        )

    def test_two_genuinely_different_addresses_coexist(self):
        first_id = self.db.insert_identifier("email", "alice@example.com")
        second_id = self.db.insert_identifier("email", "bob@example.com")
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(self.db.count("identifier"), 2)

    def test_a_repeated_speaker_label_is_still_allowed(self):
        first_id = self.db.insert_identifier("speaker label", "Speaker 1")
        second_id = self.db.insert_identifier("speaker label", "Speaker 1")
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(self.db.count("identifier"), 2)

    def test_blank_or_placeholder_identifier_values_are_rejected(self):
        for type_, value in (("email", ""), ("email", "   "),
                             ("phone", "\t"), ("speaker label", "\n"),
                             ("alias", "unknown"), ("email", "UNKNOWN"),
                             ("phone", " unknown ")):
            with self.subTest(type_=type_, value=value):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.db.insert_identifier(type_, value)


class StructureTest(ConstraintTestCase):
    """Cascades, RESTRICT references, uniqueness and the FTS5 triggers."""

    def test_deleting_a_source_file_removes_derived_rows_and_keeps_the_run_log(self):
        source_file_id = self.db.insert_source_file()
        page_id = self.db.insert_page(source_file_id)
        communication_id = self.db.insert_communication()
        identifier_id = self.db.insert_identifier()
        self.db.insert_appearance(communication_id, source_file_id)
        self.db.insert_participant(communication_id, identifier_id)
        self.db.insert_passage(
            communication_id, page_id, "the battery pack inspection"
        )
        self.db.insert_pipeline_run(source_file_id)

        self.db.connection.execute(
            "DELETE FROM source_file WHERE id = ?", (source_file_id,)
        )

        self.assertEqual(self.db.count("page"), 0)
        self.assertEqual(self.db.count("appearance"), 0)
        self.assertEqual(self.db.count("passage"), 0)
        # The run log outlives the file with a NULL reference.
        self.assertEqual(
            self.db.connection.execute(
                "SELECT source_file_id, status FROM pipeline_run"
            ).fetchall(),
            [(None, "succeeded")],
        )
        # The communication and its participant belong to the message, not the
        # file, so deleting the file must not orphan them.
        self.assertEqual(self.db.count("communication"), 1)
        self.assertEqual(self.db.count("participant"), 1)

    def test_deleting_a_replied_to_communication_is_refused(self):
        parent_id = self.db.insert_communication()
        reply_id = self.db.insert_communication()
        self.db.connection.execute(
            "UPDATE communication SET reply_to_id = ? WHERE id = ?",
            (parent_id, reply_id),
        )

        with self.assertRaises(sqlite3.IntegrityError):
            self.db.connection.execute(
                "DELETE FROM communication WHERE id = ?", (parent_id,)
            )
        self.assertEqual(
            self.db.connection.execute(
                "SELECT id FROM communication WHERE id = ?", (parent_id,)
            ).fetchone(),
            (parent_id,),
        )

    def test_deleting_an_identifier_a_participant_references_is_refused(self):
        communication_id = self.db.insert_communication()
        identifier_id = self.db.insert_identifier()
        self.db.insert_participant(communication_id, identifier_id)

        with self.assertRaises(sqlite3.IntegrityError):
            self.db.connection.execute(
                "DELETE FROM identifier WHERE id = ?", (identifier_id,)
            )
        self.assertEqual(
            self.db.connection.execute(
                "SELECT id FROM identifier WHERE id = ?", (identifier_id,)
            ).fetchone(),
            (identifier_id,),
        )

    def test_a_page_number_is_unique_within_a_file_but_repeatable_across_files(self):
        first_file_id = self.db.insert_source_file()
        second_file_id = self.db.insert_source_file(sha256="b" * 64)
        self.db.insert_page(first_file_id, page_number=1)

        with self.assertRaises(sqlite3.IntegrityError):
            self.db.insert_page(first_file_id, page_number=1)
        self.db.insert_page(second_file_id, page_number=1)
        self.assertEqual(self.db.count("page"), 2)

    def test_a_communication_can_be_placed_twice_and_the_placements_are_distinguishable(self):
        source_file_id = self.db.insert_source_file()
        communication_id = self.db.insert_communication()

        own_id = self.db.insert_appearance(
            communication_id, source_file_id, position=0, is_quoted=0,
            start_page=1, end_page=1,
        )
        quoted_id = self.db.insert_appearance(
            communication_id, source_file_id, position=1, is_quoted=1,
            start_page=2, start_offset=0, end_page=2, end_offset=20,
        )
        self.assertNotEqual(own_id, quoted_id)

        placements = self.db.connection.execute(
            "SELECT position, is_quoted, start_page, end_page FROM appearance"
            " WHERE communication_id = ? AND source_file_id = ? ORDER BY position",
            (communication_id, source_file_id),
        ).fetchall()
        self.assertEqual(placements, [(0, 0, 1, 1), (1, 1, 2, 2)])

        # A third placement at an already-used position is rejected.
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.insert_appearance(
                communication_id, source_file_id, position=1, is_quoted=1,
            )

    def test_the_fts_index_tracks_passages_on_insert_update_and_delete(self):
        source_file_id = self.db.insert_source_file()
        page_id = self.db.insert_page(source_file_id)
        communication_id = self.db.insert_communication()

        def matched(query):
            return {
                row[0]
                for row in self.db.connection.execute(
                    "SELECT rowid FROM passage_fts WHERE passage_fts MATCH ?",
                    (query,),
                )
            }

        passage_id = self.db.insert_passage(
            communication_id, page_id, "the battery pack inspection"
        )
        self.assertIn(passage_id, matched("battery"))

        self.db.connection.execute(
            "UPDATE passage SET text = 'the launch readiness note' WHERE id = ?",
            (passage_id,),
        )
        self.assertIn(passage_id, matched("launch"))
        self.assertNotIn(passage_id, matched("battery"))

        self.db.connection.execute("DELETE FROM passage WHERE id = ?", (passage_id,))
        self.assertNotIn(passage_id, matched("launch"))

    def test_an_appearance_span_below_page_1_or_ending_before_it_starts_is_rejected(self):
        source_file_id = self.db.insert_source_file()
        communication_id = self.db.insert_communication()

        # Starts below page 1.
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.insert_appearance(
                communication_id, source_file_id, start_page=0, end_page=1,
            )
        # Ends before it starts across pages.
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.insert_appearance(
                communication_id, source_file_id, start_page=2, end_page=1,
            )
        # Ends before it starts within a single page.
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.insert_appearance(
                communication_id, source_file_id, start_page=1, start_offset=9,
                end_page=1, end_offset=8,
            )


if __name__ == "__main__":
    unittest.main()
