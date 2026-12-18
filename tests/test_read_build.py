"""Asking Jenkins how a test build ended."""

import base64

import pytest

from triage.jenkins import JenkinsError, read_build

from .support.fake_jenkins import FakeJenkins, checkout


@pytest.fixture
def ask(jenkins_env):
    """Give a test a way to ask a fake Jenkins.

    Args:
        jenkins_env: the base environment, with the reader's login

    Returns:
        The function go(page, status), which returns (answer, requests).
    """

    def go(page, status=200):
        """Read one build.

        Args:
            page: what Jenkins answers
            status: with which status

        Returns:
            (what read_build made of it, the requests).
        """
        jenkins = FakeJenkins(page, status)
        try:
            return read_build(f"{jenkins.url}/job/shop/job/check/5/"), jenkins.asked
        finally:
            jenkins.close()

    return go


def test_the_result_and_every_commit(ask):
    """The shared library is a checkout too, so a build can have several commits."""
    page = {"building": False, "result": "SUCCESS", "actions": [{}, None, checkout("a"), checkout("b")]}
    answer, asked = ask(page)
    assert answer == {"building": False, "result": "SUCCESS", "commits": {"a", "b"}}
    path, login = asked[0]
    assert path.startswith("/job/shop/job/check/5/api/json?tree=")
    assert base64.b64decode(login.split()[1]).decode().endswith(":jenkins-token-value")


def test_a_running_build_has_no_result(ask):
    """Missing fields are no reason to fail, and never look like a pass."""
    assert ask({"building": True, "result": None})[0] == {"building": True, "result": None, "commits": set()}
    assert ask({})[0]["result"] is None


@pytest.mark.parametrize("page, status", [({}, 404), ({}, 403), ("<html>", 200)])
def test_no_useful_answer(ask, page, status):
    """Errors and login pages are problems, and the message has no login in it."""
    with pytest.raises(JenkinsError) as caught:
        ask(page, status)
    assert "token" not in str(caught.value)


def test_the_login_never_follows_a_redirect(jenkins_env):
    """Another address could be anyone's, and would get the reader's login."""
    other = FakeJenkins({"result": "SUCCESS"})
    jenkins = FakeJenkins({}, 302, f"{other.url}/")
    try:
        with pytest.raises(JenkinsError):
            read_build(f"{jenkins.url}/job/x/5/")
        assert len(jenkins.asked) == 1 and other.asked == []
    finally:
        jenkins.close()
        other.close()
