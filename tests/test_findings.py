"""Superintendent findings (F8): what it notices, the evidence kept with each, and the dialog that shows them."""
import asyncio
import json
from dataclasses import replace

import pytest

from oni_rcon.findings import CHAT_LIMIT, Finding, Findings, chat_request, public_roster


def test_repeated_votes_and_reciprocal_fights_ignore_results_and_chat():
    clock = [1000.]
    f = Findings(lambda: clock[0])
    def vote(a, b, server='s'):
        clock[0] += 10
        return f.ingest(server, {'event': 'vote', 'name': a, 'text': 'called a vote to kick '+b})
    assert not vote('A', 'B')
    assert not vote('B', 'A')
    assert not vote('A', 'B')
    assert vote('B', 'A')[0].kind == 'vote_fight'
    assert vote('C', 'B')[0].kind == 'repeated_votes'
    assert not vote('C', 'B')  # cooldown
    assert not vote('A', 'B', 'other')
    assert not f.ingest('s', {'event': 'chat', 'name': 'A', 'text': 'called a vote to kick B'})
    assert not f.ingest('s', {'event': 'vote', 'name': 'A', 'text': 'vote to kick passed (4 to 0)'})
    clock[0] += 301
    assert not vote('A', 'B')


def test_timing_dedup_gaps_and_highlights_do_not_prove_cheating():
    clock = [1000.]
    f = Findings(lambda: clock[0])
    last = None
    for i in range(5):
        clock[0] += 1
        event = {'event': 'kill', 'time': clock[0], 'killer': 'A', 'victim': str(i)}
        last = f.ingest('s', event)
        assert not f.ingest('s', event)
    assert last[0].kind == 'kill_burst' and last[0].level == 'highlight'
    assert 'not evidence' in last[0].evidence
    f.reset('s')
    assert not f.ingest('s', {'event': 'kill', 'killer': 'A', 'victim': 'B'})
    assert not f.ingest('s', {'event': 'kill', 'time': clock[0]-31, 'killer': 'A', 'victim': 'C'})
    for i in range(20):
        assert not f.ingest('s', {'event': 'kill', 'killer': 'A', 'victim': 'A'})
        assert not f.ingest('s', {'event': 'kill', 'killer': 'A', 'victim': 'B', 'betrayal': True})


def test_extreme_native_rate_is_review_only_and_explicit_medal_required():
    clock = [1000.]
    f = Findings(lambda: clock[0])
    for i in range(12):
        clock[0] += .1
        f.ingest('s', {'event': 'kill', 'time': clock[0], 'killer': 'A', 'victim': str(i)})
    assert f.recent()[0].kind == 'unusual_rate'
    assert f.recent()[0].level == 'review'
    assert not any(r.kind == 'perfection' for r in f.recent())
    report = f.ingest('s', {'event': 'medal', 'name': 'A', 'medal': 'Perfection'})[0]
    assert report.kind == 'perfection' and 'Server reported' in report.title
    before = f.recent()
    f.acknowledge()
    assert f.recent() == before
    assert all(r.at <= f.acknowledged_at for r in before)
    clock[0] += 3601
    assert not f.recent()


@pytest.mark.parametrize('text,kind', [
    ('need an admin', 'admin_help'), ('any mods online?', 'admin_help'),
    ('looking for help', 'admin_help'), ('can someone help me?', 'admin_help'),
    ('help please', 'admin_help'), ('please kick Red', 'moderation_request'),
    ('Can someone ban Red for team killing', 'moderation_request'),
    ('Red needs to be kicked', 'moderation_request'),
    ('Red is cheating', 'player_report'), ('Red is using an aimbot', 'player_report'),
    ('admin? Red is hacking', 'player_report'),
    ('did halo 3 had these tf2 fan mod modes on release', None),
    ("that should be a no brainer, that's the whole point of this mod", None),
    ('How do I kick someone?', None), ('called a vote to kick Red', None),
    ("don't kick Red", None), ('Red is not cheating', None),
    ('I installed a mod', None), ('this map has cheat codes', None),
    ('help me capture the flag', None), ('kick button is broken', None),
])
def test_chat_intent_keeps_real_requests_and_rejects_observed_noise(text, kind):
    request = chat_request(text)
    assert (request.kind if request else None) == kind


@pytest.mark.parametrize('context', [
    {'mode': 'Infection'}, {'mode': 'Slayer', 'name': 'Big Team SWAT'},
    {'mode': 'Slayer', 'tags': ['swat']}, {'name': 'Mega Fat Kid'},
])
def test_fast_modes_suppress_kill_heuristics_but_preserve_review_and_medals(context):
    clock = [1000.]
    f = Findings(lambda: clock[0])
    for i in range(15):
        clock[0] += .1
        assert not f.ingest('s', dict(event='kill', time=clock[0], killer='A', victim=str(i)), context=context)
    assert f.ingest('s', dict(event='chat', name='B', text='need an admin'), context=context)[0].kind == 'admin_help'
    assert f.ingest('s', dict(event='cheat', name='A', text='native reason'), context=context)[0].kind == 'native_flag'
    assert f.ingest('s', dict(event='medal', name='A', medal='Perfection'), context=context)[0].kind == 'perfection'
    for i in range(3):
        clock[0] += 5
        result = f.ingest('s', dict(event='vote', name='B', text='called a vote to kick A'), context=context)
    assert result[0].kind == 'repeated_votes'


def test_repeat_suppression_survives_phase_and_reconnect_and_new_targets_still_alert():
    clock = [1000.]
    f = Findings(lambda: clock[0])
    chat = dict(event='chat', id='reporter-id', name='Reporter', text='please kick Red')
    first = f.ingest('s', chat)[0]
    assert 'Reporter' in first.title and 'reporter-id' not in first.title
    assert first.subjects[0]['name'] == 'red'
    f.ingest('s', dict(event='phase'))
    f.reset('s')
    clock[0] += 65
    assert not f.ingest('s', {**chat, 'id': 'another', 'name': 'Another'})
    assert f.ingest('s', {**chat, 'text': 'please kick Blue'})
    assert f.ingest('other-server', chat)
    clock[0] += 121
    assert f.ingest('s', chat)
    assert not f.ingest('s', {**chat, 'channel': 'server'})


def test_subject_is_the_reported_person_and_never_a_guessed_slot_or_duplicate_name():
    roster = public_roster([
        {'id': 'a'*64, 'engine_id': 1, 'name': 'Reporter', 'ip': 'private'},
        {'id': 'b'*64, 'engine_id': 2, 'name': 'Red', 'device': 'private'},
    ])
    f = Findings()
    row = f.ingest('s', dict(event='chat', id='a'*64, name='Reporter', text='admin? Red is hacking'), roster=roster)[0]
    assert row.subjects == ({'id': 'b'*64, 'name': 'Red'},)
    assert row.reporter == {'id': 'a'*64, 'name': 'Reporter'}
    assert 'private' not in str(row.row())
    native = f.ingest('s', dict(event='cheat', id=2), roster=roster)[0]
    assert native.subjects[0]['id'] == 'b'*64
    roster.append({'id': 'c'*64, 'engine_id': '3', 'name': 'Red'})
    row = f.ingest('other', dict(event='chat', name='Reporter', text='please ban Red'), roster=roster)[0]
    assert row.subjects[0]['id'] == ''


def test_mode_change_drops_partial_kill_window_and_highlights_have_server_and_player_cooldowns():
    clock = [1000.]
    f = Findings(lambda: clock[0])
    def burst(actor, mode, count=5):
        result = []
        for i in range(count):
            clock[0] += 1
            result += f.ingest('s', dict(event='kill', killer=actor, victim=str(i)), context={'mode': mode})
        return result
    assert not burst('A', 'Slayer', 4)
    assert not burst('A', 'CTF', 1)
    assert burst('A', 'CTF', 4)[0].kind == 'kill_burst'
    assert not burst('B', 'CTF')
    clock[0] += 61
    assert not burst('A', 'CTF')
    assert burst('B', 'CTF')


def harness():
    clock = [1000.]
    f = Findings(lambda: clock[0])
    def chat(text, server='s', name='Reporter', **kw):
        clock[0] += 1
        return f.ingest(server, dict(event='chat', time=clock[0], name=name, text=text, **kw))
    return clock, f, chat


def test_before_trigger_and_followups_include_suppressed_requests_without_realerting():
    clock, f, chat = harness()
    chat('Red has been blocking the door')
    chat('Which player?', name='Blue')
    row = chat('Kick him!')[0]
    assert not row.subjects  # A pronoun never guesses a player to moderate.
    assert [m['position'] for m in row.chat_context['messages']] == ['before', 'before', 'trigger']
    assert not chat('Kick him!', name='Blue')  # Suppressed as an alert, retained as evidence.
    assert not chat('I meant Red, sorry', name='Reporter')
    current = f.recent()[0]
    assert current.id == row.id and len(f.recent()) == 1
    assert [m['text'] for m in current.chat_context['messages']] == [
        'Red has been blocking the door', 'Which player?', 'Kick him!', 'Kick him!', 'I meant Red, sorry']
    assert [m['position'] for m in current.chat_context['messages']][-2:] == ['after', 'after']
    assert current.chat_context['revision'] > row.chat_context['revision']


def test_context_is_server_scoped_timed_bounded_and_ignores_server_broadcasts():
    clock, f, chat = harness()
    chat('too old')
    clock[0] += 121
    chat('other lobby', server='other')
    chat('automated announcement', channel='server')
    for i in range(CHAT_LIMIT+5):
        chat('before '+str(i))
    row = chat('Kick him!')[0]
    assert row.chat_context['before_limited']
    assert len(row.chat_context['messages']) == CHAT_LIMIT+1
    assert row.chat_context['messages'][0]['text'] == 'before 5'
    for i in range(CHAT_LIMIT+5):
        assert not chat('after '+str(i))
    ctx = f.recent()[0].chat_context
    assert len(ctx['messages']) == 2*CHAT_LIMIT+1 and ctx['status'] == 'limited'
    assert ctx['messages'][-1]['text'] == 'after 19'
    clock, f, chat = harness()
    row = chat('Kick him!')[0]
    clock[0] += 121
    chat('outside follow-up window')
    assert f.recent()[0].chat_context['status'] == 'complete'
    assert len(f.recent()[0].chat_context['messages']) == 1
    clock[0] += 3601
    assert not f.recent()


def test_round_changes_preserve_conversation_but_gaps_close_capture():
    clock, f, chat = harness()
    chat('Red has been blocking the door')
    f.ingest('s', {'event': 'phase'})
    row = chat('Kick him!')[0]
    assert row.chat_context['messages'][0]['text'] == 'Red has been blocking the door'
    f.ingest('s', {'event': 'phase'})
    chat('now the round ended')
    f.ingest('s', {'event': 'lagged'})
    chat('after missing events')
    current = f.recent()[0]
    assert current.chat_context['status'] == 'interrupted'
    assert len(current.chat_context['messages']) == 3
    clock[0] += 61
    newer = chat('please ban Blue')[0]
    assert newer.chat_context['messages'][0]['text'] == 'after missing events'
    f.reset('s')
    assert f.recent()[0].chat_context['status'] == 'interrupted'


def test_timestamps_deduplicate_and_do_not_accept_out_of_order_or_stale_chat():
    clock, f, chat = harness()
    chat('recent')
    event = dict(event='chat', time=clock[0]+1, name='Reporter', text='Kick him!')
    clock[0] += 1
    row = f.ingest('s', event)[0]
    assert not f.ingest('s', event)
    assert not f.ingest('s', {**event, 'time': clock[0]-1, 'text': 'late'})
    assert not f.ingest('s', {**event, 'time': clock[0]-31, 'text': 'stale'})
    assert len(f.recent()[0].chat_context['messages']) == 2
    assert f.recent()[0].id == row.id


def test_public_speaker_identity_and_literal_sanitized_text_only():
    clock, f, _ = harness()
    roster = public_roster([{'id': 'a'*64, 'engine_id': 1, 'name': '[b]Reporter[/b]',
                            'ip': 'secret-address', 'device': 'secret-device'}])
    row = f.ingest('s', dict(event='chat', name='[b]Reporter[/b]', id=1,
                  text='Kick him! rfk_example_secret\x1b\n', channel='team'), roster=roster)[0]
    message = row.chat_context['messages'][0]
    assert message['speaker'] == {'id': 'a'*64, 'name': '[b]Reporter[/b]'}
    assert message['channel'] == 'team' and '[API KEY]' in message['text']
    encoded = json.dumps(row.row())
    assert all(secret not in encoded for secret in ('secret-address', 'secret-device', 'rfk_example_secret', '\\u001b'))


def test_non_chat_review_findings_also_get_surrounding_conversation():
    clock, f, chat = harness()
    chat('Red is floating above the map')
    row = f.ingest('s', dict(event='cheat', name='Red', text='native report'))[0]
    chat('he is back on the ground')
    current = f.recent()[0]
    assert row.kind == 'native_flag'
    assert [m['position'] for m in current.chat_context['messages']] == ['before', 'after']


def test_polled_evidence_replaces_same_finding_without_realerting_or_regressing():
    clock, observer, chat = harness()
    row = chat('Kick him!')[0]
    client = Findings(lambda: clock[0])
    assert client.add(Finding(**row.row()))
    client.acknowledge()
    chat('I meant Red')
    updated = observer.recent()[0]
    assert not client.add(Finding(**updated.row()))
    assert len(client.recent()[0].chat_context['messages']) == 2
    assert not client.add(row)  # Older poll cannot erase a captured follow-up.
    assert not client.add(replace(updated, server='other', chat_context={'revision': 100}))
    assert client.recent()[0].chat_context == updated.chat_context
    assert client.acknowledged_at == row.at
    client.reset('s')  # one observer's reconnect is not a gap in another's
    assert client.recent()[0].chat_context == updated.chat_context


# --- in the console ----------------------------------------------------------------------------------------------
async def until(pilot, cond, tries: int = 120) -> bool:
    for _ in range(tries):
        await pilot.pause(0.05)
        if cond():
            return True
    return False


def console_app(ports):
    from oni_rcon.app import OniApp
    from oni_rcon.config import Server
    return OniApp([Server(port=p, password="demo") for p in ports], by="pytest", intro=False)


def test_a_call_for_review_raises_a_finding_and_clear_all_acknowledges_it():
    from oni_rcon.demo import serve_fakes
    from oni_rcon.finding_view import FindingsView

    async def go():
        ports, keep = await serve_fakes(tick=False)
        app = console_app(ports)
        async with app.run_test(size=(140, 40)) as pilot:
            assert await until(pilot, lambda: all(st.online for st in app.stations))
            st = app.stations[1]
            app.on_rcon_event(st.rcon, {"event": "chat", "channel": "all", "name": "Drift", "text": "gg"})
            assert not app.findings.recent()  # ordinary chat is no finding
            app.on_rcon_event(st.rcon, {"event": "chat", "channel": "all", "name": "Drift",
                                        "text": "can an admin kick Lark"})
            rows = app.findings.recent()
            assert len(rows) == 1 and rows[0].level == "review" and rows[0].server == str(st.index)
            assert app.sup.look()[1] == "REVIEW NEEDED" and rows[0].title in app.sup.last
            assert st.alerts == 1 and app.condition()[0] == "RED"
            assert await until(pilot, lambda: any("REVIEW NEEDED" in str(n.title) for n in app._notifications))
            await pilot.press("f8")
            assert await until(pilot, lambda: isinstance(app.screen, FindingsView))
            await pilot.click("#findings-ack")
            assert await until(pilot, lambda: app.findings.acknowledged_at >= rows[0].at)
            assert st.alerts == 0 and app.findings.recent() == rows  # acknowledged, the evidence kept
            await pilot.press("escape")
            assert await until(pilot, lambda: not isinstance(app.screen, FindingsView))
    asyncio.run(go())


def test_opening_a_finding_selects_only_the_player_it_names_by_id():
    from oni_rcon.demo import serve_fakes

    async def go():
        ports, keep = await serve_fakes(tick=False)
        app = console_app(ports)
        async with app.run_test(size=(140, 40)) as pilot:
            assert await until(pilot, lambda: all(st.online and st.players for st in app.stations))
            st = app.stations[1]
            p = st.players[2]
            app.on_rcon_event(st.rcon, {"event": "cheat", "name": p["name"], "player_id": p["player_id"],
                                        "text": "speed out of range"})
            row = app.findings.recent()[0]
            assert row.subjects[0]["id"] == p["player_id"]
            await app.action_open_finding(row.id).wait()
            assert app.cur is st and app.query_one("#tabs").active == "assets"
            roster = app.query_one("#players")
            assert roster.selected == p["player_id"]
            # someone who has left: the server opens and nobody is selected in their place
            app.action_station(0)
            app.on_rcon_event(st.rcon, {"event": "cheat", "name": "Gone", "player_id": "ab" * 16, "text": "x"})
            gone = app.findings.recent()[0]
            await app.action_open_finding(gone.id).wait()
            assert app.cur is st
            assert await until(pilot, lambda: any("nobody selected" in str(n.message) for n in app._notifications))
    asyncio.run(go())


def test_a_server_clock_a_little_ahead_still_raises_a_cheat_flag():
    for skew in (-20, 0, 1, 20):
        f = Findings(now=lambda: 1000.5)
        assert f.ingest("0", {"event": "cheat", "name": "Lark", "text": "speed", "time": 1000 + skew}), skew
        assert f.recent()[0].at <= 1000.5  # so it's listed at once
    assert not Findings(now=lambda: 1000.5).ingest("0", {"event": "cheat", "name": "Lark", "time": 1100})
