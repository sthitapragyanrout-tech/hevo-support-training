"""Signing in stays smooth: an active person isn't signed out by the fixed session length, a
"you're not signed in" error says so, a lockout is explained in plain words, and the visitor's
real address (not nginx's) is what lockouts, the Sign-ins page and the audit log see."""

import json
from unittest import mock

import pytest
from axes.models import AccessFailureLog
from django.contrib.sessions.models import Session
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts import signin
from apps.accounts.models import Role
from apps.audit import services as audit
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db

NGINX = "172.18.0.5"  # a private, Docker-network address
VISITOR = "203.0.113.7"


def req(remote=NGINX, real=None):
    meta = {"REMOTE_ADDR": remote}
    if real is not None:
        meta["HTTP_X_REAL_IP"] = real
    return RequestFactory().get("/", **meta)


class TestTheVisitorsAddress:
    def test_behind_nginx_the_real_address_is_used(self):
        assert signin.client_ip(req(real=VISITOR)) == VISITOR

    def test_without_the_header_it_is_the_direct_address(self):
        assert signin.client_ip(req(remote=VISITOR)) == VISITOR

    def test_a_header_from_the_open_internet_is_not_believed(self):
        # A request straight from a public address can't vouch for anyone else.
        assert signin.client_ip(req(remote="8.8.8.8", real="1.2.3.4")) == "8.8.8.8"

    def test_a_garbled_header_falls_back_to_the_direct_address(self):
        assert signin.client_ip(req(real="not-an-ip")) == NGINX

    def test_the_audit_log_records_the_real_address(self, make_role_user):
        admin = make_role_user(Role.Name.ADMIN)
        request = req(real=VISITOR)
        request.user = admin
        audit.record(request, "test.action")
        assert AuditLog.objects.get().ip_address == VISITOR


def _expiry(client):
    return Session.objects.get(session_key=client.session.session_key).expire_date


class TestStayingSignedIn:
    def test_using_the_site_starts_the_two_weeks_again_at_most_hourly(self, client, make_role_user):
        start = 1_000_000
        with mock.patch("apps.accounts.signin.time.time", return_value=start):
            # Signing in notes the time, so the next requests don't save the session again.
            client.force_login(make_role_user(Role.Name.LEARNER))
        assert client.session[signin._REFRESHED_KEY] == start
        first = _expiry(client)
        session_url = reverse("accounts_api:session")
        # Within the hour: nothing is written.
        with mock.patch("apps.accounts.signin.time.time", return_value=start + 600):
            client.get(session_url)
        assert _expiry(client) == first
        # An hour later the session is saved again, with a later expiry.
        with mock.patch("apps.accounts.signin.time.time", return_value=start + 3600):
            client.get(session_url)
        assert _expiry(client) > first
        assert client.session[signin._REFRESHED_KEY] == start + 3600

    def test_a_session_from_before_this_change_is_refreshed_on_its_first_request(
        self, client, make_role_user
    ):
        client.force_login(make_role_user(Role.Name.LEARNER))
        session = client.session
        del session[signin._REFRESHED_KEY]
        session.save()
        first = _expiry(client)
        client.get(reverse("accounts_api:session"))
        assert _expiry(client) > first
        assert isinstance(client.session[signin._REFRESHED_KEY], int)

    def test_people_who_are_not_signed_in_get_no_session(self, client):
        client.get(reverse("accounts_api:session"))
        assert not Session.objects.exists()


class TestSignedOutErrors:
    def test_a_request_without_a_sign_in_says_signed_out(self, client):
        response = client.get(reverse("console_api:signins"))
        assert response.status_code == 403
        assert response.json()["signed_out"] is True

    def test_being_refused_while_signed_in_is_not_called_signed_out(self, client, make_role_user):
        client.force_login(make_role_user(Role.Name.LEARNER))
        response = client.get(reverse("console_api:signins"))
        assert response.status_code == 403
        assert "signed_out" not in response.json()


class TestLockout:
    @pytest.fixture(autouse=True)
    def axes_on(self, settings):
        settings.AXES_ENABLED = True

    def login(self, client, password):
        return client.post(
            reverse("accounts_api:login"),
            json.dumps({"login": "ann", "password": password}),
            content_type="application/json",
            HTTP_X_REAL_IP=VISITOR,
            REMOTE_ADDR=NGINX,
        )

    def test_a_lockout_is_explained_in_plain_words_and_logged_with_the_real_address(
        self, client, make_role_user
    ):
        make_role_user(Role.Name.LEARNER, username="ann", email="ann@example.com")
        for _ in range(5):
            self.login(client, "wrong")
        response = self.login(client, "testpass123")
        assert response.status_code == 429
        body = response.json()
        assert body["detail"] == (
            "Too many failed sign-in attempts. Try again in 15 minutes, "
            "or ask an admin to unlock your account."
        )
        assert body["locked_out"] is True
        assert set(AccessFailureLog.objects.values_list("ip_address", flat=True)) == {VISITOR}

    def test_another_address_is_not_locked_out_by_someone_elses_failures(
        self, client, make_role_user
    ):
        make_role_user(Role.Name.LEARNER, username="ann", email="ann@example.com")
        for _ in range(5):
            self.login(client, "wrong")
        other = client.post(
            reverse("accounts_api:login"),
            json.dumps({"login": "ann", "password": "testpass123"}),
            content_type="application/json",
            HTTP_X_REAL_IP="198.51.100.9",
            REMOTE_ADDR=NGINX,
        )
        assert other.status_code == 200
