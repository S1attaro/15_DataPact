"""
Presentation readiness (11 December 2026): the four changes approved for the
final demo, each pinned by behaviour rather than by markup.

1. Public registration is closed (DATAPACT_SIGNUP_OPEN, default off). Existing
   password and Google accounts still sign in; a first-time Google sign-in
   cannot mint an account; direct POSTs are refused, not just hidden.
2. Registering a dataset is staff-only, enforced on the POST itself.
3. The Explain endpoint is rate limited per user, counted from the
   AIRequestLog rows every explain request already writes, so the limit is
   shared by every web worker (the default cache is per process).
4. The dataset page lists the rules of the contract version in force, read
   from ValidationRule, without any way to change them.
"""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from allauth.account.adapter import get_adapter as get_account_adapter
from allauth.socialaccount.models import SocialAccount

from .ai import groq_client
from .ai.explain import Explanation
from .ai.local_model import AIUnavailable
from .models import AIRequestLog, Contract, Dataset, ValidationRule, ValidationRun, Violation
from .tests_oauth_security import TEST_PROVIDERS, complete_google_login

SIGNUP = reverse("data_quality:signup")
LOGIN = reverse("data_quality:login")
LOGOUT = reverse("data_quality:logout")
MANAGE = reverse("data_quality:dataset-manage")
HOME = reverse("data_quality:home")

GOOD_ANSWER = Explanation(
    explanation="47 rows hold credit hours above 24.",
    likely_cause="DATA_ISSUE",
    suggested_action="Ask the Registrar to correct the export.",
)


# --- 1. Registration closed ----------------------------------------------------------------------

class RegistrationIsClosedByDefaultTests(TestCase):

    def test_the_setting_defaults_to_closed(self):
        from django.conf import settings

        self.assertFalse(settings.DATAPACT_SIGNUP_OPEN)

    def test_the_signup_page_says_registration_is_closed_and_offers_no_form(self):
        response = self.client.get(SIGNUP)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registration is closed")
        self.assertNotContains(response, 'name="password1"')
        self.assertContains(response, f'href="{LOGIN}"')

    def test_a_direct_signup_post_is_refused_and_creates_no_account(self):
        response = self.client.post(SIGNUP, {
            "username": "walk_in", "password1": "Tidal-Lantern-907", "password2": "Tidal-Lantern-907",
        })

        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(username="walk_in").exists())
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_allauth_is_closed_too_so_no_other_route_can_register(self):
        # The social signup flow asks this adapter; allauth's own account
        # signup view (shadowed by ours at /accounts/signup/) asks it as well.
        self.assertFalse(get_account_adapter().is_open_for_signup(None))

    def test_the_site_offers_no_signup_links_while_closed(self):
        for url in (HOME, LOGIN):
            with self.subTest(url=url):
                html = self.client.get(url).content.decode()
                self.assertNotIn(f'href="{SIGNUP}"', html)

    def test_the_login_page_says_new_accounts_are_paused(self):
        self.assertContains(self.client.get(LOGIN), "New accounts are not being created right now")

    def test_existing_password_login_and_logout_still_work(self):
        User.objects.create_user("existing_analyst", password="Quiet-Meadow-512")

        response = self.client.post(LOGIN, {"username": "existing_analyst", "password": "Quiet-Meadow-512"})
        self.assertEqual(response.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)

        self.client.post(LOGOUT)
        self.assertNotIn("_auth_user_id", self.client.session)


@override_settings(DATAPACT_SIGNUP_OPEN=True)
class RegistrationCanBeReopenedTests(TestCase):

    def test_reopening_restores_the_form_and_a_working_signup(self):
        self.assertContains(self.client.get(SIGNUP), 'name="password1"')
        response = self.client.post(SIGNUP, {
            "username": "new_reader", "password1": "Tidal-Lantern-907", "password2": "Tidal-Lantern-907",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(username="new_reader").exists())


@override_settings(SOCIALACCOUNT_PROVIDERS=TEST_PROVIDERS)
class GoogleWhileRegistrationIsClosedTests(TestCase):

    def test_a_first_time_google_user_gets_no_account(self):
        request, response = complete_google_login("stranger@gmail.com", uid="555000111")

        self.assertFalse(request.user.is_authenticated)
        self.assertEqual(User.objects.count(), 0)
        self.assertEqual(SocialAccount.objects.count(), 0)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Registration is closed", response.content)

    def test_a_returning_google_user_still_signs_in(self):
        person = User.objects.create_user("returning", email="returning@gmail.com")
        SocialAccount.objects.create(user=person, provider="google", uid="777000222")

        request, response = complete_google_login("returning@gmail.com", uid="777000222")

        self.assertTrue(request.user.is_authenticated)
        self.assertEqual(request.user.pk, person.pk)
        self.assertEqual(User.objects.count(), 1)

    def test_a_google_email_matching_a_local_account_is_still_not_handed_that_account(self):
        privileged = User.objects.create_superuser("tejasj2", "tejasj2@illinois.edu", "Spindrift-Harbour-41")

        request, _ = complete_google_login("tejasj2@illinois.edu", uid="888000333")

        self.assertFalse(request.user.is_authenticated)
        self.assertEqual(User.objects.count(), 1)
        self.assertFalse(SocialAccount.objects.filter(user=privileged).exists())

    def test_an_unverified_first_time_google_email_gets_the_closed_page_not_the_signup_form(self):
        # Open, this case goes to allauth's social signup form to confirm the
        # email (see tests.GoogleAccountLinkingTests); closed, it must stop here.
        request, response = complete_google_login("unsure@gmail.com", verified=False, uid="999000444")

        self.assertFalse(request.user.is_authenticated)
        self.assertEqual(User.objects.count(), 0)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Registration is closed", response.content)

    def test_the_social_signup_page_cannot_be_used_directly(self):
        get = self.client.get("/accounts/3rdparty/signup/")
        post = self.client.post("/accounts/3rdparty/signup/", {"email": "walkin@gmail.com", "username": "walkin"})

        self.assertNotEqual(get.status_code, 500)
        self.assertNotEqual(post.status_code, 500)
        self.assertNotContains(get, 'name="email"', status_code=get.status_code)
        self.assertEqual(User.objects.count(), 0)


# --- 2. Staff-only dataset registration ----------------------------------------------------------

class DatasetRegistrationIsStaffOnlyTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.reader = User.objects.create_user("judge_like", password="pw")
        cls.staff = User.objects.create_user("analyst", password="pw", is_staff=True)

    def post_valid(self):
        return self.client.post(MANAGE, {
            "name": "Parking Permits", "owner": self.staff.pk,
            "source_team": "Facilities", "description": "Permits issued each term.",
        })

    def test_a_non_staff_post_is_refused_with_403_and_saves_nothing(self):
        self.client.force_login(self.reader)

        response = self.post_valid()

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Dataset.objects.filter(name="Parking Permits").exists())
        # The refusal is a site page with a reason and a way back, not a bare 403.
        self.assertContains(response, "Only staff can register datasets.", status_code=403)
        self.assertContains(response, 'href="/datasets/"', status_code=403)

    def test_staff_can_still_register_a_dataset(self):
        self.client.force_login(self.staff)

        response = self.post_valid()

        dataset = Dataset.objects.get(name="Parking Permits")
        self.assertRedirects(response, dataset.get_absolute_url(), fetch_redirect_response=False)

    def test_non_staff_still_see_the_list_but_not_the_form(self):
        self.client.force_login(self.reader)

        response = self.client.get(MANAGE)

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="source_team"')
        self.assertContains(response, "Only staff can register datasets")

    def test_staff_see_the_form(self):
        self.client.force_login(self.staff)

        self.assertContains(self.client.get(MANAGE), 'name="source_team"')

    def test_signed_out_post_still_goes_to_login(self):
        response = self.client.post(MANAGE, {"name": "x"})

        self.assertEqual(response.status_code, 302)
        self.assertIn(LOGIN, response.url)


# --- Shared fixture for 3 and 4 ------------------------------------------------------------------

def build_enrollment(owner):
    dataset = Dataset.objects.create(name="Monthly Enrollment Export", owner=owner, source_team="Registrar")
    old = Contract.objects.create(dataset=dataset, version_number=1, status=Contract.Status.RETIRED,
                                  change_note="Initial contract.")
    ValidationRule.objects.create(contract=old, column_name="legacy_code", rule_type="NOT_NULL")
    current = Contract.objects.create(dataset=dataset, version_number=2, status=Contract.Status.ACTIVE,
                                      change_note="Raised the credit-hour range.")
    rules = {
        "credit_hours": ValidationRule.objects.create(
            contract=current, column_name="credit_hours", rule_type="RANGE", parameters={"min": 0, "max": 24}),
        "status": ValidationRule.objects.create(
            contract=current, column_name="status", rule_type="ALLOWED_VALUES",
            parameters={"values": ["ENROLLED", "WITHDRAWN"]}),
        "student_id": ValidationRule.objects.create(
            contract=current, column_name="student_id", rule_type="UNIQUE"),
        "term_code": ValidationRule.objects.create(
            contract=current, column_name="term_code", rule_type="REGEX", parameters={"pattern": "^[0-9]{6}$"}),
        "start_date": ValidationRule.objects.create(
            contract=current, column_name="start_date", rule_type="TYPE_MATCH", parameters={"type": "date"}),
        "email": ValidationRule.objects.create(contract=current, column_name="email", rule_type="NOT_NULL"),
    }
    run = ValidationRun.objects.create(contract=current, submitted_by=owner, file_name="enrollment_2026_09.csv",
                                       row_count=4812, status=ValidationRun.Status.FAILED)
    violation = Violation.objects.create(run=run, rule=rules["credit_hours"], failed_row_count=47,
                                         sample_values=["25", "30"], message="Out of range.")
    return dataset, current, violation


# --- 3. Rate limit on Explain --------------------------------------------------------------------

@override_settings(AI_EXPLAIN_LIMIT_PER_HOUR=2, GROQ_API_KEY="test-key-not-real")
class ExplainRateLimitTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user("alice", password="pw")
        cls.bob = User.objects.create_user("bob", password="pw")
        _, _, cls.violation = build_enrollment(cls.alice)

    def setUp(self):
        patcher = patch.object(groq_client, "explain_violation", return_value=GOOD_ANSWER)
        self.groq = patcher.start()
        self.addCleanup(patcher.stop)
        self.url = reverse("data_quality:violation-explain", args=[self.violation.pk])

    def ask(self, user):
        self.client.force_login(user)
        return self.client.post(self.url, {"engine": "groq"})

    def test_requests_under_the_limit_are_answered(self):
        for _ in range(2):
            response = self.ask(self.alice)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, GOOD_ANSWER.explanation)
        self.assertEqual(self.groq.call_count, 2)

    def test_the_request_over_the_limit_gets_429_and_never_reaches_the_model(self):
        self.ask(self.alice)
        self.ask(self.alice)

        response = self.ask(self.alice)

        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "explanation limit", status_code=429)
        self.assertEqual(self.groq.call_count, 2)

    def test_the_limit_is_per_user(self):
        self.ask(self.alice)
        self.ask(self.alice)

        response = self.ask(self.bob)

        self.assertEqual(response.status_code, 200)

    def test_requests_older_than_an_hour_do_not_count(self):
        self.ask(self.alice)
        self.ask(self.alice)
        AIRequestLog.objects.update(created_at=timezone.now() - timedelta(minutes=61))

        self.assertEqual(self.ask(self.alice).status_code, 200)

    def test_benchmark_rows_do_not_count_against_anyone(self):
        for _ in range(5):
            AIRequestLog.objects.create(feature=AIRequestLog.Feature.EXPLAIN, engine="groq", model_name="m",
                                        user_label=f"user-{self.alice.pk}", status=AIRequestLog.Status.OK,
                                        source=AIRequestLog.Source.BENCHMARK)

        self.assertEqual(self.ask(self.alice).status_code, 200)

    def test_provider_failures_count_and_still_fail_gracefully(self):
        self.groq.side_effect = AIUnavailable("busy", "rate limited upstream")

        first = self.ask(self.alice)
        self.ask(self.alice)
        third = self.ask(self.alice)

        self.assertEqual(first.status_code, 503)
        self.assertEqual(third.status_code, 429)

    def test_reading_the_page_is_never_limited(self):
        self.ask(self.alice)
        self.ask(self.alice)

        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_the_default_limit_leaves_room_for_a_demo(self):
        # Read from the settings module, not django.conf.settings, which this
        # class overrides. A booth shares one judge account, so the default
        # must allow a steady stream of demonstrations in an hour.
        from datapact_project.settings import base

        self.assertGreaterEqual(base.AI_EXPLAIN_LIMIT_PER_HOUR, 30)

    @override_settings(AI_EXPLAIN_LIMIT_PER_HOUR=0)
    def test_a_limit_of_zero_turns_explain_off_with_the_limit_page(self):
        # Code review: 0 made every explain POST a 500 (IndexError), so an
        # operator could not switch the AI off for the day with this setting.
        response = self.ask(self.alice)

        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "explanation limit", status_code=429)
        self.assertEqual(self.groq.call_count, 0)

    @override_settings(AI_EXPLAIN_LIMIT_PER_HOUR=-5)
    def test_a_negative_limit_is_treated_as_zero(self):
        response = self.ask(self.alice)

        self.assertEqual(response.status_code, 429)
        self.assertEqual(self.groq.call_count, 0)


@override_settings(AI_EXPLAIN_LIMIT_PER_HOUR=1, GROQ_API_KEY="test-key-not-real")
class ExplainThrottleIsBestEffortTests(TestCase):
    """
    Final review. The limit counts *finished* live explain rows; a row is
    written when the engine answers or fails. A reservation written before the
    model call was tried and withdrawn: without a separate "pending" status
    (a model change, so a migration) it showed running requests as failures in
    AI Analytics. So this is a best-effort per-user throttle, and these tests
    pin exactly what it does - including its known gap.
    """

    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user("alice", password="pw")
        cls.bob = User.objects.create_user("bob", password="pw")
        _, _, cls.violation = build_enrollment(cls.alice)

    def setUp(self):
        patcher = patch.object(groq_client, "explain_violation", return_value=GOOD_ANSWER)
        self.groq = patcher.start()
        self.addCleanup(patcher.stop)
        self.url = reverse("data_quality:violation-explain", args=[self.violation.pk])

    def post_as(self, user, **client_kwargs):
        from django.test import Client

        client = Client(**client_kwargs)
        client.force_login(user)
        return client.post(self.url, {"engine": "groq"})

    def while_in_flight(self, user):
        """Make the first model call send a second request, as `user`, before it answers."""
        seen = {}

        def first_call(violation):
            self.groq.side_effect = None
            seen["second"] = self.post_as(user)
            return GOOD_ANSWER

        self.groq.side_effect = first_call
        return seen

    def explain_rows(self):
        return AIRequestLog.objects.filter(feature=AIRequestLog.Feature.EXPLAIN)

    def test_known_gap_a_request_still_waiting_for_the_model_is_not_yet_counted(self):
        # The documented limitation: two requests from one account at the same
        # moment can both pass (here the limit is 1 and both are answered).
        # If this ever fails, the throttle became strict - update the docs.
        seen = self.while_in_flight(self.alice)

        self.post_as(self.alice)

        self.assertEqual(seen["second"].status_code, 200)
        self.assertEqual(self.groq.call_count, 2)

    def test_once_a_request_has_finished_the_next_one_is_refused(self):
        self.post_as(self.alice)

        self.assertEqual(self.post_as(self.alice).status_code, 429)
        self.assertEqual(self.groq.call_count, 1)

    def test_another_users_requests_do_not_count(self):
        self.post_as(self.alice)

        self.assertEqual(self.post_as(self.bob).status_code, 200)

    def test_an_answer_leaves_exactly_one_finished_live_row(self):
        self.post_as(self.alice)

        row = self.explain_rows().get()
        self.assertEqual(row.status, AIRequestLog.Status.OK)
        self.assertEqual(row.source, AIRequestLog.Source.LIVE)
        self.assertEqual(row.user_label, f"user-{self.alice.pk}")
        self.assertGreater(row.latency_ms, 0)
        self.assertGreater(row.prompt_tokens, 0)

    def test_a_provider_failure_leaves_one_error_row_that_counts(self):
        self.groq.side_effect = AIUnavailable("busy", "rate limited upstream")

        self.assertEqual(self.post_as(self.alice).status_code, 503)
        self.assertEqual(self.explain_rows().get().status, AIRequestLog.Status.ERROR)
        self.assertEqual(self.post_as(self.alice).status_code, 429)

    def test_a_timeout_leaves_one_error_row_that_counts(self):
        self.groq.side_effect = AIUnavailable("timeout", "no answer in time")

        self.assertEqual(self.post_as(self.alice).status_code, 503)
        self.assertEqual(self.post_as(self.alice).status_code, 429)

    def test_a_refused_request_leaves_no_row_and_no_model_call(self):
        self.post_as(self.alice)

        self.post_as(self.alice)

        self.assertEqual(self.explain_rows().count(), 1)
        self.assertEqual(self.groq.call_count, 1)

    def test_analytics_only_ever_sees_finished_requests(self):
        seen = {}

        def look_while_running(violation):
            seen["rows_during_call"] = self.explain_rows().count()
            return GOOD_ANSWER

        self.groq.side_effect = look_while_running
        self.post_as(self.alice)
        self.client.force_login(self.alice)
        response = self.client.get(reverse("data_quality:analytics") + "?source=live&days=all")

        self.assertEqual(seen["rows_during_call"], 0)
        self.assertEqual(response.context["row_count"], 1)
        self.assertFalse(self.explain_rows().filter(status=AIRequestLog.Status.ERROR).exists())

    def test_if_the_count_fails_the_request_is_let_through(self):
        # Fail open: a database error in the throttle must not turn Explain into a 500.
        with patch("data_quality.ai_views.AIRequestLog.objects.filter", side_effect=RuntimeError("locked")), \
                self.assertLogs("data_quality.ai_views", "WARNING"):
            response = self.post_as(self.alice)

        self.assertEqual(response.status_code, 200)


class LimitSettingParsingTests(TestCase):
    """A bad AI_EXPLAIN_LIMIT_PER_HOUR in .env must not stop the site from starting."""

    def read(self, raw):
        from datapact_project.settings import base

        env = {} if raw is None else {"AI_EXPLAIN_LIMIT_PER_HOUR": raw}
        with patch.dict("os.environ", env, clear=False):
            if raw is None:
                import os
                os.environ.pop("AI_EXPLAIN_LIMIT_PER_HOUR", None)
            return base.env_int("AI_EXPLAIN_LIMIT_PER_HOUR", 40)

    def test_unset_gives_the_default(self):
        self.assertEqual(self.read(None), 40)

    def test_a_number_is_used(self):
        self.assertEqual(self.read(" 12 "), 12)

    def test_empty_or_text_falls_back_to_the_default(self):
        self.assertEqual(self.read(""), 40)
        self.assertEqual(self.read("forty"), 40)

    def test_a_negative_number_becomes_zero(self):
        self.assertEqual(self.read("-3"), 0)


# --- 4. Read-only rules display ------------------------------------------------------------------

class RulesInForceTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("reader", password="pw")
        cls.dataset, cls.active, _ = build_enrollment(cls.user)

    def setUp(self):
        self.client.force_login(self.user)

    def section(self):
        html = self.client.get(self.dataset.get_absolute_url()).content.decode()
        start = html.index('id="rules"')
        return html[start:html.index("</section>", start)]

    def test_the_rules_of_the_active_version_are_listed_with_its_number(self):
        rules = self.section()

        self.assertIn("v2", rules)
        for column in ("credit_hours", "status", "student_id", "term_code", "start_date", "email"):
            self.assertIn(column, rules)

    def test_rules_of_retired_versions_are_not_listed(self):
        self.assertNotIn("legacy_code", self.section())

    def test_each_rule_is_described_from_its_stored_settings(self):
        rules = self.section()

        self.assertIn("Minimum 0, maximum 24", rules)
        self.assertIn("Allowed values: ENROLLED, WITHDRAWN", rules)
        self.assertIn("Values must be unique", rules)
        self.assertIn("^[0-9]{6}$", rules)
        self.assertIn("Expected type: date", rules)
        self.assertIn("Value must not be null", rules)

    def test_the_section_does_not_claim_files_are_checked_here(self):
        # Final review: this app stores rules and recorded runs; no code in it
        # checks a file against the rules, so the page must not say it does.
        rules = self.section()

        self.assertNotIn("Every file checked", rules)
        self.assertNotIn("check files against", rules)
        self.assertIn("rules stored in contract v2", rules)

    def test_the_table_has_a_caption_and_column_headers(self):
        rules = self.section()

        self.assertIn("<caption", rules)
        self.assertIn('scope="col"', rules)

    def test_the_section_says_rules_cannot_be_edited_here(self):
        self.assertIn("Editing contract rules is not available yet.", self.section())

    def test_no_active_version_says_so_instead_of_inventing_rules(self):
        self.active.status = Contract.Status.RETIRED
        self.active.save()

        rules = self.section()

        self.assertIn("No contract version is in force", rules)
        self.assertNotIn("credit_hours", rules)

    def test_an_active_version_with_no_rules_says_so(self):
        self.active.status = Contract.Status.RETIRED
        self.active.save()
        Contract.objects.create(dataset=self.dataset, version_number=3, status=Contract.Status.ACTIVE)

        self.assertIn("This version has no rules yet", self.section())

    def test_a_dataset_with_no_contracts_still_renders(self):
        bare = Dataset.objects.create(name="Course Catalog Snapshot", owner=self.user, source_team="Provost")

        response = self.client.get(bare.get_absolute_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No contract version is in force")

    def test_malformed_parameters_do_not_break_the_page(self):
        ValidationRule.objects.create(contract=self.active, column_name="weird", rule_type="RANGE",
                                      parameters=["not", "an", "object"])

        rules = self.section()
        self.assertIn("weird", rules)
        self.assertIn("Rule details are unavailable", rules)

    def test_signed_out_visitors_still_go_to_login(self):
        self.client.logout()

        response = self.client.get(self.dataset.get_absolute_url())

        self.assertEqual(response.status_code, 302)

    def test_rules_add_one_query_at_most(self):
        # The active version is already known; its rules are one more query.
        with self.assertNumQueries(QUERY_BASELINE + 1):
            self.client.get(self.dataset.get_absolute_url())


class DescribeRuleTests(TestCase):
    """
    rules_display.describe_rule against every ValidationRule.RuleType.

    DataPact has no validation engine in this repository (runs are recorded
    data), so nothing defines whether a range includes its ends, whether
    allowed values ignore case, how blanks are treated or whether a pattern
    must match the whole value. The descriptions therefore state only what
    the rule stores, and must never add such a claim.
    """

    UNDEFINED_CLAIMS = ("between", "inclusive", "exclusive", "at least", "at most", "case",
                        "blank", "empty", "whole value", "one of")

    def describe(self, rule_type, parameters=None, column="c"):
        from .rules_display import describe_rule

        return describe_rule(ValidationRule(column_name=column, rule_type=rule_type,
                                            parameters={} if parameters is None else parameters))

    def assert_no_invented_semantics(self, summary):
        for claim in self.UNDEFINED_CLAIMS:
            self.assertNotIn(claim, summary.lower())

    def test_every_rule_type_has_a_description(self):
        samples = {
            "NOT_NULL": {}, "UNIQUE": {}, "RANGE": {"min": 0, "max": 24},
            "ALLOWED_VALUES": {"values": ["A"]}, "REGEX": {"pattern": "^x$"}, "TYPE_MATCH": {"type": "date"},
        }
        self.assertEqual(set(samples), set(ValidationRule.RuleType.values))
        for rule_type, parameters in samples.items():
            with self.subTest(rule_type=rule_type):
                described = self.describe(rule_type, parameters)
                self.assertTrue(described["summary"])
                self.assertNotEqual(described["summary"], "Rule details are unavailable")
                self.assert_no_invented_semantics(described["summary"])

    def test_not_null_and_unique(self):
        self.assertEqual(self.describe("NOT_NULL")["summary"], "Value must not be null")
        self.assertEqual(self.describe("UNIQUE")["summary"], "Values must be unique")

    def test_range_states_the_stored_limits_only(self):
        self.assertEqual(self.describe("RANGE", {"min": 0, "max": 24})["summary"], "Minimum 0, maximum 24")
        self.assertEqual(self.describe("RANGE", {"min": -20})["summary"], "Minimum -20")
        self.assertEqual(self.describe("RANGE", {"max": 1.5})["summary"], "Maximum 1.5")

    def test_range_without_numeric_limits_is_unavailable(self):
        for parameters in ({}, {"min": None, "max": None}, {"min": "zero"}, {"max": True}, {"lo": 1}):
            with self.subTest(parameters=parameters):
                self.assertEqual(self.describe("RANGE", parameters)["summary"], "Rule details are unavailable")

    def test_allowed_values_are_listed_as_stored(self):
        described = self.describe("ALLOWED_VALUES", {"values": ["ACTIVE", "inactive", 3]})

        self.assertEqual(described["summary"], "Allowed values: ACTIVE, inactive, 3")

    def test_allowed_values_that_are_missing_or_not_a_list_are_unavailable(self):
        for parameters in ({}, {"values": []}, {"values": "ACTIVE"}, {"values": [{"x": 1}]}, {"allowed": ["A"]}):
            with self.subTest(parameters=parameters):
                self.assertEqual(self.describe("ALLOWED_VALUES", parameters)["summary"],
                                 "Rule details are unavailable")

    def test_regex_shows_the_stored_pattern(self):
        described = self.describe("REGEX", {"pattern": "^[0-9]{4}[A-Z]$"})

        self.assertEqual(described["summary"], "Must match the pattern")
        self.assertEqual(described["pattern"], "^[0-9]{4}[A-Z]$")

    def test_regex_without_a_text_pattern_is_unavailable(self):
        for parameters in ({}, {"pattern": ""}, {"pattern": 5}, {"regex": "^x$"}):
            with self.subTest(parameters=parameters):
                described = self.describe("REGEX", parameters)
                self.assertEqual(described["summary"], "Rule details are unavailable")
                self.assertEqual(described["pattern"], "")

    def test_type_match_names_the_stored_type(self):
        for stored in ("integer", "date", "number", "json_object"):
            with self.subTest(stored=stored):
                self.assertEqual(self.describe("TYPE_MATCH", {"type": stored})["summary"], f"Expected type: {stored}")

    def test_type_match_without_a_type_is_unavailable(self):
        for parameters in ({}, {"type": ""}, {"type": 3}, {"expected_type": "date"}):
            with self.subTest(parameters=parameters):
                self.assertEqual(self.describe("TYPE_MATCH", parameters)["summary"], "Rule details are unavailable")

    def test_a_range_with_one_malformed_limit_is_unavailable_not_half_shown(self):
        # Code review: {"min": 0, "max": "24"} read as "Minimum 0" - looser than stored.
        for parameters in ({"min": 0, "max": "24"}, {"min": "0", "max": 24}, {"min": 0, "max": None}):
            with self.subTest(parameters=parameters):
                self.assertEqual(self.describe("RANGE", parameters)["summary"], "Rule details are unavailable")

    def test_settings_beyond_the_known_ones_make_the_rule_unavailable(self):
        # Code review: an extra key (exclusive bounds, regex flags, case rules)
        # would change the meaning, so it must not be silently dropped.
        cases = (
            ("RANGE", {"min": 0, "max": 24, "exclusive": True}),
            ("ALLOWED_VALUES", {"values": ["A"], "case_sensitive": False}),
            ("REGEX", {"pattern": "^x$", "flags": "i"}),
            ("TYPE_MATCH", {"type": "date", "format": "%d/%m/%Y"}),
            ("NOT_NULL", {"allow_blank": True}),
            ("UNIQUE", {"ignore_case": True}),
        )
        for rule_type, parameters in cases:
            with self.subTest(rule_type=rule_type):
                described = self.describe(rule_type, parameters)
                self.assertEqual(described["summary"], "Rule details are unavailable")
                self.assertEqual(described["pattern"], "")

    def test_not_null_and_unique_with_no_settings_are_described(self):
        for empty in ({}, None, []):
            with self.subTest(empty=empty):
                self.assertEqual(self.describe("NOT_NULL", empty)["summary"], "Value must not be null")
                self.assertEqual(self.describe("UNIQUE", empty)["summary"], "Values must be unique")

    def test_parameters_that_are_not_an_object_are_unavailable(self):
        for rule_type in ("RANGE", "ALLOWED_VALUES", "REGEX", "TYPE_MATCH"):
            with self.subTest(rule_type=rule_type):
                self.assertEqual(self.describe(rule_type, ["x"])["summary"], "Rule details are unavailable")

    def test_an_unknown_rule_type_is_unavailable_not_blank(self):
        described = self.describe("CHECKSUM", {"algo": "crc"})

        self.assertEqual(described["summary"], "Rule details are unavailable")
        self.assertEqual(described["type_label"], "CHECKSUM")


# Queries the dataset page made before this change, for the same fixture
# (measured on 33eef01: session, user, dataset, versions, runs, violations).
QUERY_BASELINE = 6


# --- 5. Presentation polish ----------------------------------------------------------------------

class HomeTableHeaderSizeTests(TestCase):
    """The home page's answer-sheet headers were 0.68rem (10.9px), under the
    11px floor the design audit flags for uppercase UI labels."""

    def test_answer_sheet_headers_are_at_least_twelve_pixels(self):
        import re
        from pathlib import Path

        from django.conf import settings

        css = (Path(settings.BASE_DIR) / "data_quality/static/data_quality/css/datapact.css").read_text(encoding="utf-8")
        block = re.search(r"\.answers thead th \{(.*?)\}", css, re.S).group(1)
        size = float(re.search(r"font-size:\s*([\d.]+)rem", block).group(1))
        self.assertGreaterEqual(size * 16, 12)
