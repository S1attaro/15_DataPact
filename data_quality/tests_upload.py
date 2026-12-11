"""Uploading a file and editing contract rules - Hriday Agarwal."""

import time

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .models import Contract, Dataset, ValidationRule, ValidationRun, Violation
from .rule_text import apply_text
from .upload_views import safe_file_name
from .validation import MAX_FILE_BYTES, check_file, check_pattern

UPLOAD = "/upload/"


def rule(column, kind, **params):
    return ValidationRule(column_name=column, rule_type=kind, parameters=params)


def check(text, *rules):
    return check_file(list(rules), text.encode() if isinstance(text, str) else text)


class RuleTests(SimpleTestCase):
    def failed_rows(self, cells, kind, params):
        text = "id,c\n" + "".join(f"{i},{v}\n" for i, v in enumerate(cells))
        outcome = check(text, rule("c", kind, **params))
        self.assertNotEqual(outcome.status, "ERROR", outcome.problem)
        return [s["row"] for b in outcome.breaches for s in b.samples]

    def test_each_rule_type(self):
        # Rows start at 2: the header is row 1, as a spreadsheet shows it.
        cases = [
            ("NOT_NULL", {}, ["x", "", "  "], [3, 4]),
            ("TYPE_MATCH", {"type": "integer"}, ["1", "-2", "15.0", "n/a", ""], [4, 5]),
            ("TYPE_MATCH", {"type": "decimal"}, ["1.5", "-2", "NaN", "inf", "1e5"], [4, 5, 6]),
            ("TYPE_MATCH", {"type": "date"}, ["2026-09-01", "2026-02-30", "09/01/2026"], [3, 4]),
            ("RANGE", {"min": 0, "max": 24}, ["0", "24", "-1", "24.5", "x", ""], [4, 5, 6]),
            ("RANGE", {"min": 0}, ["1", "-1"], [3]),
            ("ALLOWED_VALUES", {"values": ["A", "B"]}, ["A", "a", "B ", ""], [3, 4]),
            ("ALLOWED_VALUES", {"values": [1, 2]}, ["1", "3"], [3]),
            ("REGEX", {"pattern": "[0-9]{4}[A-Z]"}, ["2026F", "2026FA", "x2026F", ""], [3, 4]),
            ("UNIQUE", {}, ["a", "b", "a", "", ""], [2, 4]),
        ]
        for kind, params, values, expected in cases:
            with self.subTest(kind=kind, params=params):
                self.assertEqual(self.failed_rows(values, kind, params), expected)

    def test_every_rule_is_checked_and_counted(self):
        outcome = check("a,b\n,x\n" + ",1\n" * 9, rule("a", "NOT_NULL"), rule("b", "TYPE_MATCH", type="integer"))
        self.assertEqual((outcome.status, outcome.row_count), ("FAILED", 10))
        self.assertEqual([b.count for b in outcome.breaches], [10, 1])
        self.assertEqual(len(outcome.breaches[0].samples), 5)
        self.assertIsNone(outcome.breaches[0].samples[0]["value"])

    def test_messages_fit_the_database_and_hold_no_file_values(self):
        outcome = check("c\nsecret\n", rule("c", "ALLOWED_VALUES", values=["x" * 60] * 20))
        self.assertLessEqual(len(outcome.breaches[0].message), 255)
        self.assertNotIn("secret", outcome.breaches[0].message)


class FileTests(SimpleTestCase):
    def test_files_that_cannot_be_checked_are_errors_not_failures(self):
        need = rule("c", "NOT_NULL")
        cases = {
            "empty": "", "no rows": "c\n", "missing column": "d\n1\n", "repeated column": "c,c\n1,2\n",
            "spreadsheet": b"PK\x03\x04\x00\x00", "long row": "c,d\n1,2,3\n", "open quote": 'c\n"abc\n',
            "not a table": "\n\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                outcome = check(text, need)
                self.assertEqual(outcome.status, "ERROR")
                self.assertTrue(outcome.problem)

    def test_unusable_rules_are_errors(self):
        for bad in (rule("c", "REGEX", pattern="(a+)+$"), rule("c", "RANGE"), rule("c", "TYPE_MATCH", type="?")):
            with self.subTest(bad.rule_type):
                self.assertEqual(check("c\n1\n", bad).status, "ERROR")
        self.assertEqual(check("c\n1\n").status, "ERROR")

    def test_common_csv_variations_are_read(self):
        for text in (b"\xef\xbb\xbfc,d\n1,2\n", b"c;d\r\n1;2\r\n", b"c\td\n1\t2\n", b" c ,d\n\n1,2\n", "c,d\n1,é\n".encode("cp1252")):
            with self.subTest(text):
                self.assertEqual(check(text, rule("c", "TYPE_MATCH", type="integer")).status, "PASSED")


class PatternTests(SimpleTestCase):
    def test_slow_patterns_are_refused(self):
        for pattern in ("(a+)+$", "(a|a)*$", "(a?){30}", r"(a)\1", "(?=a)b", ".*.*.*.*x", "(", "", "a" * 201):
            with self.subTest(pattern), self.assertRaises(ValueError):
                check_pattern(pattern)

    def test_ordinary_patterns_are_accepted(self):
        for pattern in ("^[0-9]{4}[A-Z]$", "^[A-Z]{2,4}$", r"[^@\s]+@[^@\s]+\.[a-z]{2,}", "(FA|SP|SU)[0-9]{2}", r"(\d{3}-){2}\d{4}"):
            with self.subTest(pattern):
                check_pattern(pattern)

    def test_the_slowest_accepted_pattern_still_finishes(self):
        started = time.monotonic()
        check("c\n" + "a" * 500 + "\n", rule("c", "REGEX", pattern="a*a*a*b"))
        self.assertLess(time.monotonic() - started, 5)


class Pages(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("sam", password="pw", is_staff=True)
        cls.dataset = Dataset.objects.create(name="Feed", owner=cls.user, source_team="Ops")
        cls.v1 = Contract.objects.create(dataset=cls.dataset, version_number=1, status="ACTIVE")
        cls.old_rule = ValidationRule.objects.create(contract=cls.v1, column_name="qty", rule_type="RANGE",
                                                     parameters={"min": 0, "max": 10})

    def setUp(self):
        self.client.force_login(self.user)
        self.rules_url = reverse("data_quality:rules-edit", args=[self.dataset.pk])

    def send(self, text, name="feed.csv", dataset=None):
        file = SimpleUploadedFile(name, text if isinstance(text, bytes) else text.encode())
        return self.client.post(UPLOAD, {"dataset": (dataset or self.dataset).pk, "file": file}, follow=True)


class WordingTests(Pages):
    def test_one_row_is_not_called_rows(self):
        self.assertContains(self.send("qty\n5\n"), "passed: 1 row, every rule met")
        self.assertContains(self.send("qty\n5\n6\n"), "passed: 2 rows, every rule met")


class StaffOnlyTests(Pages):
    """Both write to the shared workspace, so other accounts are refused on the request itself."""

    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.create_user("visitor", password="pw"))

    def test_nobody_else_can_upload(self):
        self.assertContains(self.client.get(UPLOAD), "Only staff can upload files.")
        self.assertNotContains(self.client.get(UPLOAD), 'type="file"')
        self.assertContains(self.send("qty\n5\n"), "Only staff can upload files.", status_code=403)
        self.assertEqual(ValidationRun.objects.count(), 0)

    def test_nobody_else_can_edit_rules(self):
        for response in (self.client.get(self.rules_url),
                         self.client.post(self.rules_url, {"action": "activate"}),
                         self.client.post(self.rules_url, {"action": "type", "typed": "qty max 5"})):
            self.assertContains(response, "Only staff can edit contract rules.", status_code=403)
        self.assertEqual(self.dataset.contracts.count(), 1)


class UploadTests(Pages):
    def test_a_passing_file(self):
        self.assertContains(self.send("qty\n1\n2\n"), "passed: 2 rows")
        run = ValidationRun.objects.get()
        self.assertEqual((run.status, run.row_count, run.contract, run.submitted_by, run.file_name),
                         ("PASSED", 2, self.v1, self.user, "feed.csv"))
        self.assertIsNotNone(run.finished_at)

    def test_a_failing_file_records_its_violations_as_open(self):
        self.assertContains(self.send("qty\n1\n99\n"), "1 rule broken")
        violation = Violation.objects.get()
        self.assertEqual((violation.run.status, violation.failed_row_count, violation.resolution), ("FAILED", 1, "OPEN"))
        self.assertEqual(violation.sample_values, [{"row": 3, "value": "99"}])
        page = reverse("data_quality:violation-explain", args=[violation.pk])
        self.assertEqual(self.client.get(page).status_code, 200)

    def test_an_unreadable_file_is_recorded_as_an_error(self):
        self.assertContains(self.send("other\n1\n"), "missing column(s) the contract checks: qty")
        self.assertEqual(ValidationRun.objects.get().status, "ERROR")
        self.assertFalse(Violation.objects.exists())

    def test_files_that_are_not_accepted_record_nothing(self):
        for text, name in (("qty\n1\n", "feed.xlsx"), (b"x" * (MAX_FILE_BYTES + 1), "big.csv"), ("", "empty.csv")):
            with self.subTest(name):
                self.assertTrue(self.send(text, name).context["form"].errors)
        self.assertFalse(ValidationRun.objects.exists())

    def test_a_dataset_without_a_contract_in_force_is_not_offered(self):
        new = Dataset.objects.create(name="New", owner=self.user, source_team="Ops")
        Contract.objects.create(dataset=new, version_number=1, status="DRAFT")
        self.assertTrue(self.send("qty\n1\n", dataset=new).context["form"].errors)
        self.assertContains(self.client.get(f"{UPLOAD}?dataset={new.pk}"), "no contract in force")

    def test_the_page_names_the_columns_and_ignores_a_bad_dataset(self):
        self.assertContains(self.client.get(f"{UPLOAD}?dataset={self.dataset.pk}"), "<code>qty</code>")
        for bad in ("x", "999", "-1", "9" * 40):
            self.assertEqual(self.client.get(UPLOAD, {"dataset": bad}).status_code, 200)

    def test_file_names_cannot_carry_formulas_or_paths(self):
        self.assertEqual(safe_file_name('=cmd("x").csv'), 'cmd(_x_).csv')
        for name in ("=1.csv", "+1.csv", "-1.csv", "@x.csv", "\t=1.csv"):
            self.assertNotIn(safe_file_name(name)[0], "=+-@\t")
        self.send("qty\n1\n", name="<b>.csv")
        self.assertNotIn("<", ValidationRun.objects.get().file_name)

    def test_signed_out_visitors_are_sent_to_log_in(self):
        self.client.logout()
        for url in (UPLOAD, self.rules_url):
            self.assertIn("/accounts/login/", self.client.get(url)["Location"])
        self.client.post(UPLOAD, {"dataset": self.dataset.pk, "file": SimpleUploadedFile("f.csv", b"qty\n1\n")})
        self.assertFalse(ValidationRun.objects.exists())


class RulesTests(Pages):
    def save(self, rows, action="activate", note="why", token=None):
        page = self.client.get(self.rules_url)
        data = {"token": token or page.context["token"], "action": action, "change_note": note,
                "rules-TOTAL_FORMS": len(rows), "rules-INITIAL_FORMS": page.context["formset"].initial_form_count()}
        for i, row in enumerate(rows):
            data.update({f"rules-{i}-{key}": value for key, value in row.items()})
        return self.client.post(self.rules_url, data, follow=True)

    QTY = {"column_name": "qty", "rule_type": "RANGE", "minimum": "0", "maximum": "50"}

    def test_the_page_shows_the_rules_in_force(self):
        self.assertContains(self.client.get(self.rules_url), 'value="qty"')

    def test_putting_rules_in_force_makes_a_new_version_and_keeps_the_old_one(self):
        self.save([self.QTY])
        self.v1.refresh_from_db()
        v2 = Contract.objects.get(dataset=self.dataset, version_number=2)
        self.assertEqual((self.v1.status, v2.status, v2.change_note), ("RETIRED", "ACTIVE", "why"))
        self.assertEqual(v2.rules.get().parameters, {"min": 0, "max": 50})
        self.assertEqual(self.v1.rules.get().parameters, {"min": 0, "max": 10})
        self.assertContains(self.send("qty\n40\n"), "contract v2 and passed")

    def test_a_draft_changes_nothing_until_it_is_put_in_force_and_is_edited_in_place(self):
        self.save([self.QTY], action="draft")
        self.assertContains(self.send("qty\n40\n"), "contract v1 and failed")
        self.save([{**self.QTY, "maximum": "60"}])
        v2 = Contract.objects.get(dataset=self.dataset, version_number=2)
        self.assertEqual((v2.status, v2.rules.get().parameters), ("ACTIVE", {"min": 0, "max": 60}))
        self.assertEqual(self.dataset.contracts.count(), 2)

    def test_every_rule_type_is_stored_the_way_the_checker_reads_it(self):
        self.save([self.QTY,
                   {"column_name": "a", "rule_type": "NOT_NULL"}, {"column_name": "a", "rule_type": "UNIQUE"},
                   {"column_name": "b", "rule_type": "TYPE_MATCH", "data_type": "date"},
                   {"column_name": "c", "rule_type": "ALLOWED_VALUES", "values": "X\r\nY, Z\r\n\r\nX"},
                   {"column_name": "d", "rule_type": "REGEX", "pattern": "[A-Z]+"}])
        contract = Contract.objects.get(dataset=self.dataset, status="ACTIVE")
        self.assertEqual({(r.column_name, r.rule_type): r.parameters for r in contract.rules.all()}, {
            ("qty", "RANGE"): {"min": 0, "max": 50}, ("a", "NOT_NULL"): {}, ("a", "UNIQUE"): {},
            ("b", "TYPE_MATCH"): {"type": "date"}, ("c", "ALLOWED_VALUES"): {"values": ["X", "Y, Z"]},
            ("d", "REGEX"): {"pattern": "[A-Z]+"}})

    def test_rules_that_make_no_sense_are_refused(self):
        bad = {
            "no type": {"column_name": "a", "rule_type": "TYPE_MATCH"},
            "no range": {"column_name": "a", "rule_type": "RANGE"},
            "range backwards": {"column_name": "a", "rule_type": "RANGE", "minimum": "5", "maximum": "1"},
            "no values": {"column_name": "a", "rule_type": "ALLOWED_VALUES", "values": " \n "},
            "slow pattern": {"column_name": "a", "rule_type": "REGEX", "pattern": "(a+)+"},
            "no column": {"rule_type": "NOT_NULL"},
            "same rule twice": self.QTY,
        }
        for name, row in bad.items():
            with self.subTest(name):
                self.assertContains(self.save([self.QTY, row]), "The rules were not saved")
        self.assertEqual(self.dataset.contracts.count(), 1)

    def test_at_least_one_rule_must_remain(self):
        for row in ({**self.QTY, "DELETE": "on"}, {"column_name": "", "rule_type": "", "DELETE": "on"}):
            self.assertContains(self.save([row]), "needs at least one rule")
        self.save([{**self.QTY, "DELETE": "on"}, {"column_name": "id", "rule_type": "UNIQUE"}])
        self.assertEqual(Contract.objects.get(status="ACTIVE").rules.get().column_name, "id")

    def test_a_stale_page_cannot_overwrite_a_newer_save(self):
        stale = self.client.get(self.rules_url).context["token"]
        self.save([self.QTY])
        self.assertContains(self.save([self.QTY], token=stale), "your edits were not saved")
        self.assertEqual(self.dataset.contracts.count(), 2)

    def test_a_dataset_with_no_contract_gets_version_one(self):
        new = Dataset.objects.create(name="New", owner=self.user, source_team="Ops")
        self.rules_url = reverse("data_quality:rules-edit", args=[new.pk])
        self.save([self.QTY])
        self.assertEqual(new.contracts.get().version_number, 1)
        self.assertContains(self.send("qty\n5\n", dataset=new), "contract v1 and passed")

    def type_changes(self, text, rows=None, **extra):
        page = self.client.get(self.rules_url)
        rows = [{"column_name": "qty", "rule_type": "RANGE", "minimum": "0", "maximum": "10"}] if rows is None else rows
        data = {"token": page.context["token"], "action": "type", "typed": text, "change_note": "",
                "rules-TOTAL_FORMS": len(rows), "rules-INITIAL_FORMS": len(rows), **extra}
        for i, row in enumerate(rows):
            data.update({f"rules-{i}-{key}": value for key, value in row.items()})
        return self.client.post(self.rules_url, data)

    def test_typed_changes_fill_in_the_form_and_save_nothing(self):
        page = self.type_changes("qty must be at most 99\nid is required\nmake it nicer")
        self.assertEqual(self.dataset.contracts.count(), 1)
        self.assertEqual(page.context["formset"].forms[0]["maximum"].value(), "99")
        self.assertEqual(page.context["formset"].forms[1]["column_name"].value(), "id")
        self.assertContains(page, "nothing is saved yet")
        self.assertContains(page, "Not understood, so not changed")
        self.assertEqual(page.context["typed"]["text"], "make it nicer")
        self.assertIn("maximum set to 99", page.context["note"].initial["change_note"])

    def test_typed_changes_keep_edits_already_made_in_the_form(self):
        page = self.type_changes("id is required", [{**self.QTY, "maximum": "77"}])
        self.assertEqual(page.context["formset"].forms[0]["maximum"].value(), "77")

    def test_the_page_after_typing_can_be_saved_as_it_stands(self):
        # As a browser would: every field the page shows, the blank extra row included.
        self.save([self.QTY, {"column_name": "id", "rule_type": "UNIQUE"}, {"column_name": "x", "rule_type": "NOT_NULL"}])
        page = self.client.get(self.rules_url)
        rows = [{name: form[name].value() or "" for name in ("column_name", "rule_type", "minimum", "maximum")}
                for form in page.context["formset"].initial_forms]
        page = self.type_changes("stop checking id", rows)
        formset = page.context["formset"]
        data = {"token": page.context["token"], "action": "activate", "change_note": "why",
                "rules-TOTAL_FORMS": formset.total_form_count(), "rules-INITIAL_FORMS": formset.initial_form_count()}
        for form in formset:
            for field in form:
                if field.name != "DELETE":
                    data[field.html_name] = field.value() or ""
        self.assertContains(self.client.post(self.rules_url, data, follow=True), "now in force")
        rules = Contract.objects.get(dataset=self.dataset, status="ACTIVE").rules
        self.assertEqual(sorted(rules.values_list("column_name", flat=True)), ["qty", "x"])

    def test_typed_text_is_escaped_and_empty_text_is_explained(self):
        self.assertNotContains(self.type_changes("<script>bad</script>"), "<script>bad")
        self.assertContains(self.type_changes("  "), "Type a change first")


class TypedChangeTests(SimpleTestCase):
    def start(self):
        blank = dict.fromkeys(("data_type", "minimum", "maximum", "values", "pattern"), "")
        return [
            {**blank, "column_name": "credit_hours", "rule_type": "RANGE", "minimum": 0, "maximum": 24},
            {**blank, "column_name": "status", "rule_type": "ALLOWED_VALUES", "values": "ACTIVE\nINACTIVE"},
            {**blank, "column_name": "status", "rule_type": "NOT_NULL"},
            {**blank, "column_name": "student_id", "rule_type": "UNIQUE"},
        ]

    def test_what_people_type(self):
        cases = [
            (("credit_hours", "RANGE", "maximum", "30"), [
                "credit_hours must be at most 30", "set the maximum of credit_hours to 30",
                "raise the credit_hours maximum to 30", "Raise the credit hours max from 24 to 30.",
                "credit_hours max 30", "CREDIT_HOURS should be no more than 30", "- please set credit_hours maximum to 30",
                "credit_hours must be between 0 and 30", "change credit_hours to 0-30", "change the range of credit_hours to 0 to 30"]),
            (("credit_hours", "RANGE", "minimum", "-1.5"), ["credit_hours must be at least -1.5", "credit_hours minimum is -1.5"]),
            (("credit_hours", "RANGE", "maximum", "10000"), ["credit_hours must be up to 10,000"]),
            (("status", "ALLOWED_VALUES", "values", "ACTIVE\nINACTIVE\nAUDIT"), [
                "add AUDIT to status", "allow AUDIT in status", "status can also be AUDIT", "Add AUDIT to the allowed values for status"]),
            (("status", "ALLOWED_VALUES", "values", "ACTIVE\nINACTIVE\nA and B\nC"), ['add "A and B", "C" to status']),
            (("status", "ALLOWED_VALUES", "values", "ACTIVE"), ["remove INACTIVE from status", "status can only be ACTIVE"]),
            (("status", "ALLOWED_VALUES", "values", "X\nY\nZ"), [
                "status must be one of X, Y, and Z", "set the allowed values for status to X, Y or Z", "only allow X, Y, Z in status"]),
            (("email", "NOT_NULL", "column_name", "email"), [
                "email is required", "email must not be blank", "email cannot be empty", "make email required",
                "require email", "email must have a value"]),
            (("email", "UNIQUE", "column_name", "email"), ["email must be unique", "no duplicates in email"]),
            (("day", "TYPE_MATCH", "data_type", "date"), ["day must be a date", "make day a date"]),
            (("n", "TYPE_MATCH", "data_type", "integer"), ["n must be a whole number", "n should be an integer"]),
            (("n", "TYPE_MATCH", "data_type", "decimal"), ["n must be numeric"]),
            (("term", "REGEX", "pattern", "[0-9]{4}; x."), ["term must match the pattern [0-9]{4}; x."]),
        ]
        for (column, kind, field, expected), sentences in cases:
            for sentence in sentences:
                with self.subTest(sentence):
                    rows, done, missed = apply_text(sentence, self.start())
                    self.assertEqual(missed, [])
                    self.assertEqual(len(done), 1)
                    found = [r for r in rows if (r["column_name"], r["rule_type"]) == (column, kind)]
                    self.assertEqual([r[field] for r in found], [expected])

    def test_removing(self):
        cases = {
            "remove the range rule from credit_hours": "credit_hours RANGE", "delete credit_hours range": "credit_hours RANGE",
            "status can be blank": "status NOT_NULL", "make status optional": "status NOT_NULL",
            "student_id can have duplicates": "student_id UNIQUE", "stop checking student_id": "student_id UNIQUE",
            "remove all rules from student_id": "student_id UNIQUE", "remove the allowed values rule from status": "status ALLOWED_VALUES",
        }
        for sentence, gone in cases.items():
            with self.subTest(sentence):
                rows, _, missed = apply_text(sentence, self.start())
                self.assertEqual(missed, [])
                left = [f"{r['column_name']} {r['rule_type']}" for r in rows]
                self.assertEqual(sorted(left + [gone]), sorted(f"{r['column_name']} {r['rule_type']}" for r in self.start()))
        rows, _, _ = apply_text("remove the maximum from credit_hours", self.start())
        self.assertEqual((rows[0]["minimum"], rows[0]["maximum"]), (0, ""))

    def test_anything_unclear_changes_nothing(self):
        for sentence in (
            "credit_hours must be at most 30 unless the student is part time", "status must not be AUDIT",
            "credit_hours must be less than 30", "raise credit_hours maximum by 5", "make it better",
            "remove PENDING from status", "add AUDIT to student_id", "add a unique rule to status",
            "credit_hour must be at most 30", "everything is required", "remove the range rule from status",
            "if status is ACTIVE then email is required", "credit_hours must be between 0 and 30 and required",
            "status must not be one of X, Y", "credit_hours must not be between 0 and 5", "status is never required",
            "do not add AUDIT to status", "email is not unique", "never allow X in status",
            "status must be one of X, Y unless the term is over", "add X to status if needed",
        ):
            with self.subTest(sentence):
                rows, done, missed = apply_text(sentence, self.start())
                self.assertEqual((rows, done, len(missed)), (self.start(), [], 1))

    def test_a_near_miss_asks_instead_of_adding_a_column(self):
        self.assertIn("Did you mean credit_hours?", apply_text("credit_hour max 30", self.start())[2][0][1])

    def test_several_changes_at_once(self):
        _, done, missed = apply_text("credit_hours max is 30. add AUDIT to status; email is required\n\n* day must be a date", self.start())
        self.assertEqual((len(done), missed), (4, []))

    def test_a_long_sentence_is_read_quickly(self):
        started = time.monotonic()
        for text in ("a " * 1000, "set the " * 250, "add " + "a, " * 600 + "to", "x must be " * 200, "remove a from " * 140):
            apply_text(text, self.start())
        self.assertLess(time.monotonic() - started, 3)
