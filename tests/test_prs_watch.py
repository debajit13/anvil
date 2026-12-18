from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import pytest

from anvil.core import clock, switches
from anvil.core.config import Config, MergeConfig, ReviewConfig
from anvil.events import store as events
from anvil.fleet import jobs, seats
from anvil.github.facts import PullFacts
from anvil.github.gh import GhRunner
from anvil.prs import store as pulls
from anvil.prs import watch
from anvil.review import store as reviews
from anvil.runtime.deliver import Delivery, Mode
from tests.fleetworld import TICKET, World
from tests.pullfacts import HEAD, OLD, STATUS_ID, ci, pull, review, review_status, thread

URL = "https://github.com/owner/sandbox/pull/7"


@dataclass
class Teller:
    sent: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])

    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery:
        self.sent.append((uuid, text))
        return Delivery("delivered", len(self.sent), "")


@dataclass
class Remote:
    current: PullFacts
    after_merge: PullFacts | None = None
    reads: int = 0

    def read(self, _gh: GhRunner, _url: str) -> PullFacts:
        self.reads += 1
        return self.current


class Fixture:
    def __init__(self, world: World, facts: PullFacts) -> None:
        self.world = world
        self.teller = Teller()
        self.remote = Remote(facts)
        self.seat = world.spawn(TICKET).seat
        seats.set_fields(world.conn, self.seat.uuid,
                         {"state": "pr-open", "pr_url": URL}, actor="worker")
        world.config = dataclasses.replace(
            world.config, merge=MergeConfig(), review=ReviewConfig(max_rounds=2))

    def deps(self) -> watch.Deps:
        return watch.Deps(self.world.conn, self.world.gh, self.world.config, teller=self.teller,
                          read=self.remote.read)

    def run(self) -> watch.Report:
        return watch.pass_one(self.deps(), URL)


def on_sandbox(**changes: object) -> PullFacts:
    return pull(url=URL, repo="owner/sandbox", head_ref="SBX-1-add-a-multiply-function-to-calc",
                **changes)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return World(tmp_path, monkeypatch)


def test_the_watch_set_links_a_worker_pr_to_its_leg(world: World) -> None:
    fixture = Fixture(world, on_sandbox())
    assert watch.watch_set(world.conn, world.config) == [URL]
    legs = jobs.legs_of(world.conn, fixture.seat.job_id or "")
    assert legs[0].pr_url == URL


def test_unresolved_threads_send_the_worker_one_note_per_head(world: World) -> None:
    fixture = Fixture(world, on_sandbox(threads=(thread(),), checks=(ci(),)))
    assert fixture.run().notes == ["threads"]
    assert fixture.run().notes == []
    assert len(fixture.teller.sent) == 1
    uuid, text = fixture.teller.sent[0]
    assert uuid == fixture.seat.uuid
    assert "calc.py:3" in text
    assert "resolveReviewThread" in text
    fixture.remote.current = on_sandbox(head_sha=OLD, threads=(thread(),), checks=(ci(),))
    assert fixture.run().notes == ["threads"]


def test_failing_ci_and_a_behind_branch_are_both_driven(world: World) -> None:
    fixture = Fixture(world, on_sandbox(checks=(ci("FAILURE"),), merge_state="BEHIND"))
    assert fixture.run().notes == ["ci", "rebase"]
    assert "gh run view 99 --log-failed -R owner/sandbox" in fixture.teller.sent[0][1]
    assert "git rebase origin/main" in fixture.teller.sent[1][1]


def test_a_flaky_failure_is_rerun_once_per_head_and_not_driven(world: World) -> None:
    fixture = Fixture(world, on_sandbox(checks=(ci("FAILURE"),)))
    world.gh.on("run", "view", reply="... The runner has received a shutdown signal ...")
    report = fixture.run()
    assert report.rebuilt == ["tests"]
    assert report.notes == []
    assert ["run", "rerun", "99", "--failed", "-R", "owner/sandbox"] in world.gh.calls
    second = fixture.run()
    assert second.rebuilt == []
    assert second.notes == ["ci"]


def test_a_review_is_queued_only_once_ci_is_green(world: World) -> None:
    fixture = Fixture(world, on_sandbox(checks=(ci("PENDING"),)))
    assert not fixture.run().queued_review
    fixture.remote.current = on_sandbox(checks=(ci(),))
    assert fixture.run().queued_review
    row = reviews.for_head(world.conn, URL, HEAD)
    assert row is not None
    assert (row.round, row.verdict) == (1, "queued")
    assert not fixture.run().queued_review


def test_a_draft_or_held_pr_is_not_reviewed(world: World) -> None:
    fixture = Fixture(world, on_sandbox(checks=(ci(),), draft=True))
    assert not fixture.run().queued_review
    fixture.remote.current = on_sandbox(checks=(ci(),))
    pulls.hold(world.conn, URL, "owner", "wait")
    assert not fixture.run().queued_review


def test_the_round_cap_posts_failure_and_wakes_the_owner(world: World) -> None:
    fixture = Fixture(world, on_sandbox(checks=(ci(),)))
    for number, head in enumerate(("1" * 40, "2" * 40), start=1):
        row = reviews.queue(world.conn, URL, head)
        reviews.mark(world.conn, row.id, verdict="changes")
        assert reviews.rounds(world.conn, URL) == number
    assert not fixture.run().queued_review
    statuses = [c for c in world.gh.calls if c[:3] == ["api", "-X", "POST"]]
    assert any("state=failure" in c for c in statuses[-1])
    capped = [e for e in events.listed(world.conn) if e.kind == "review.round_cap"]
    assert capped
    assert capped[0].verdict == "wake"


def test_a_passed_pr_is_merged_and_the_coordinator_gets_one_landed_line(world: World) -> None:
    fixture = Fixture(world, on_sandbox())
    row = reviews.queue(world.conn, URL, HEAD)
    reviews.mark(world.conn, row.id, verdict="pass", status_id=STATUS_ID)
    merged = on_sandbox(state="MERGED")
    calls: list[str] = []

    def read(_gh: GhRunner, _url: str) -> PullFacts:
        calls.append("read")
        return fixture.remote.current if len(calls) == 1 else merged

    deps = dataclasses.replace(fixture.deps(), read=read)
    report = watch.pass_one(deps, URL)
    assert report.merged
    merge_call = next(c for c in world.gh.calls if c[:2] == ["pr", "merge"])
    assert merge_call == ["pr", "merge", URL, "--squash", "--match-head-commit", HEAD]
    assert jobs.legs_of(world.conn, fixture.seat.job_id or "")[0].status == "merged"
    assert seats.get(world.conn, fixture.seat.uuid).state == "merged"
    landed = [e for e in events.listed(world.conn) if e.kind == "pr.merged"]
    assert len(landed) == 1
    assert landed[0].text.startswith("LANDED ")
    assert landed[0].verdict == "wake"
    fixture.remote.current = merged
    watch.pass_one(fixture.deps(), URL)
    assert len([e for e in events.listed(world.conn) if e.kind == "pr.merged"]) == 1


def test_a_status_posted_by_anyone_but_anvild_is_never_merged(world: World) -> None:
    fixture = Fixture(world, on_sandbox(checks=(ci(), review_status(status_id="SC_worker"))))
    row = reviews.queue(world.conn, URL, HEAD)
    reviews.mark(world.conn, row.id, verdict="pass", status_id=STATUS_ID)
    report = fixture.run()
    assert not report.merged
    assert "claude review status on head was not posted by anvild" in report.unmet
    assert not any(c[:2] == ["pr", "merge"] for c in world.gh.calls)


def test_merging_switched_off_stops_the_loop_but_says_why(world: World) -> None:
    fixture = Fixture(world, on_sandbox())
    row = reviews.queue(world.conn, URL, HEAD)
    reviews.mark(world.conn, row.id, verdict="pass", status_id=STATUS_ID)
    switches.put(world.conn, switches.MERGE, switches.OFF)
    report = fixture.run()
    assert not report.merged
    assert report.unmet == ("merging is switched off",)


def test_the_inbox_mutes_anvils_own_review_and_findings(world: World) -> None:
    ours = review("COMMENTED", author="owner",
                  body=f"<!-- anvil-review head={HEAD} round=1 -->\nChanges needed")
    finding = thread(body="**should:** x\n\n<!-- anvil-finding -->")
    human = review("COMMENTED", author="alice", body="Looks odd to me")
    fixture = Fixture(world, on_sandbox(reviews=(ours, human), threads=(finding,)))
    lines = fixture.run().new
    assert any("alice" in line for line in lines)
    assert not any("Changes needed" in line or "anvil-finding" in line for line in lines)
    assert [e.kind for e in events.listed(world.conn) if e.kind == "pr.review"] == ["pr.review"]


def test_a_pr_merged_by_hand_is_settled_once(world: World) -> None:
    fixture = Fixture(world, on_sandbox(state="MERGED"))
    fixture.run()
    fixture.run()
    assert len([e for e in events.listed(world.conn) if e.kind == "pr.merged"]) == 1
    assert jobs.legs_of(world.conn, fixture.seat.job_id or "")[0].status == "merged"


def test_a_pr_with_needs_and_no_live_worker_wakes_the_coordinator(world: World) -> None:
    fixture = Fixture(world, on_sandbox(threads=(thread(),), checks=(ci(),)))
    world.conn.execute("UPDATE seats SET live_status = 'gone' WHERE uuid = ?",
                       (fixture.seat.uuid,))
    world.conn.commit()
    assert fixture.run().notes == []
    stuck = [e for e in events.listed(world.conn) if e.kind == "pr.stuck"]
    assert stuck
    assert stuck[0].verdict == "wake"


def test_tick_probes_between_passes_and_reads_when_the_etag_changes(world: World) -> None:
    fixture = Fixture(world, on_sandbox(checks=(ci(),)))
    deps = fixture.deps()
    world.gh.on("api", "-i", reply='HTTP/2.0 200 OK\nEtag: "one"\n\n{}')
    assert len(watch.tick(deps)) == 1
    assert fixture.remote.reads == 1
    assert watch.tick(deps) == []
    world.gh.on("api", "-i", reply='HTTP/2.0 304 Not Modified\nEtag: "one"\n\n')
    assert watch.tick(deps) == []
    world.gh.on("api", "-i", reply='HTTP/2.0 200 OK\nEtag: "two"\n\n{}')
    assert len(watch.tick(deps)) == 1


def test_a_review_that_just_ended_brings_the_next_pass_forward(world: World) -> None:
    fixture = Fixture(world, on_sandbox(checks=(ci(),)))
    deps = fixture.deps()
    world.gh.on("api", "-i", reply='HTTP/2.0 304 Not Modified\nEtag: "one"\n\n')
    assert len(watch.tick(deps)) == 1
    assert watch.tick(deps) == []
    now = clock.utc_now()
    world.conn.execute("UPDATE pulls SET read_at = ?",
                       (clock.stamp(now - timedelta(minutes=1)),))
    row = reviews.of_url(world.conn, URL)[0]
    ended = clock.stamp(now)
    reviews.mark(world.conn, row.id, verdict="pass", ended_at=ended)
    assert len(watch.tick(deps)) == 1
    assert watch.tick(deps) == []


def test_looking_at_a_pr_by_hand_does_not_postpone_its_next_pass(world: World) -> None:
    facts = on_sandbox(checks=(ci(),))
    deps = Fixture(world, facts).deps()
    watch.tick(deps)
    before = pulls.get(world.conn, URL)
    pulls.save_facts(world.conn, facts, by_pass=False, now=clock.utc_now() + timedelta(minutes=4))
    after = pulls.get(world.conn, URL)
    assert before is not None
    assert after is not None
    assert after.read_at == before.read_at
    assert after.checked_at != before.checked_at


def test_config_has_watch_defaults() -> None:
    config = Config()
    assert config.prs.pass_every == 300
    assert config.prs.probe_every == 60


def test_an_empty_review_from_a_thread_reply_is_kept_for_the_record(world: World) -> None:
    reply = review("COMMENTED", author="owner", body="")
    fixture = Fixture(world, on_sandbox(reviews=(reply,)))
    fixture.run()
    kinds = {e.kind: e.verdict for e in events.listed(world.conn) if e.kind.startswith("pr.")}
    assert "pr.review" not in kinds


def test_a_long_thread_comment_says_where_to_read_the_rest(world: World) -> None:
    long = thread(body="word " * 200)
    fixture = Fixture(world, on_sandbox(threads=(long,), checks=(ci(),)))
    fixture.run()
    text = fixture.teller.sent[0][1]
    assert "(cut: read the whole thread with" in text


def test_resolving_every_finding_thread_gets_the_same_head_reviewed_again(world: World) -> None:
    finding = thread(body="**should:** record it\n\n<!-- anvil-finding -->")
    fixture = Fixture(world, on_sandbox(checks=(ci(), review_status("FAILURE")),
                                        threads=(finding,)))
    first = reviews.queue(world.conn, URL, HEAD)
    reviews.mark(world.conn, first.id, verdict="changes")
    assert not fixture.run().queued_review
    resolved = dataclasses.replace(finding, resolved=True)
    fixture.remote.current = on_sandbox(checks=(ci(), review_status("FAILURE")),
                                        threads=(resolved,))
    assert fixture.run().queued_review
    again = reviews.for_head(world.conn, URL, HEAD)
    assert again is not None
    assert (again.round, again.verdict) == (2, "queued")
    assert not fixture.run().queued_review


def test_a_changes_review_without_finding_threads_waits_for_a_push(world: World) -> None:
    fixture = Fixture(world, on_sandbox(checks=(ci(), review_status("FAILURE"))))
    first = reviews.queue(world.conn, URL, HEAD)
    reviews.mark(world.conn, first.id, verdict="changes")
    assert not fixture.run().queued_review
