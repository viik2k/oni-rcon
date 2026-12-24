"""Ctrl+F: find a player on any connected server."""
import asyncio

from oni_rcon.player_search import Found, everyone, ranked_players


def found(name, index=0, **kw):
    base = dict(index=index, key=kw.get("id", name), name=name, tag="", clan="", team="", id="", server=f"S{index}",
                node="127.0.0.1", port=str(2302 + index))
    return Found(**{**base, **kw})


def names(rows):
    return [(p.name, p.index) for p, _ in rows]


def test_every_term_matches_the_same_player():
    a = found("Player", 0, tag="Z74", clan="WL", team="blue", id="a" * 32)
    b = found("Player", 1, tag="A12", team="red", id="b" * 32)
    c = found("Someone Else", 2, tag="Z74", id="c" * 32)
    all_ = [a, b, c]
    assert names(ranked_players(all_, "Player Z74")) == [("Player", 0)]
    assert names(ranked_players(all_, "z74 player")) == [("Player", 0)]
    assert names(ranked_players(all_, "Ｐｌａｙｅｒ ｚ７４")) == [("Player", 0)]  # full-width typing
    assert names(ranked_players(all_, "name:player tag:z74 team:blue clan:wl port:2302")) == [("Player", 0)]
    assert names(ranked_players(all_, "Player @Z74")) == [("Player", 0)]
    assert not ranked_players(all_, "Player @Z7")  # an @tag is exact
    assert not ranked_players(all_, "tag:")
    assert names(ranked_players(all_, '"Someone Else" tag:Z74')) == [("Someone Else", 2)]
    assert names(ranked_players(all_, '"Someone Else')) == [("Someone Else", 2)]  # a quote still being typed
    assert len(ranked_players(all_, "")) == 3
    assert names(ranked_players(all_, "b" * 10)) == [("Player", 1)]


def test_a_small_typo_in_a_name_still_finds_them_after_exact_matches():
    all_ = [found("Kestrel", 0), found("Kestrels", 1), found("Lark", 2)]
    ranked = ranked_players(all_, "Kestrle")  # a swap is one edit
    assert [p.name for p, _ in ranked] == ["Kestrel"] and ranked[0][1] > 0
    assert [p.name for p, s in ranked_players(all_, "kestrel")] == ["Kestrel", "Kestrels"]
    assert not ranked_players(all_, "Lrk")  # under four letters: exact only
    assert not ranked_players(all_, "tag:Lrak")  # tags and IDs are never fuzzy


def test_only_connected_servers_are_searched():
    from oni_rcon.app import Station
    from oni_rcon.config import Server

    class On(Station):
        online = True

    up = On(Server(port=2302), "Alpha", index=0)
    up.data["players"] = {"players": [{"name": "Kestrel", "player_id": "f" * 32, "team": 1, "service_tag": "K1"}]}
    down = Station(Server(port=2303), "Bravo", index=1)
    down.data["players"] = {"players": [{"name": "Lark", "player_id": "e" * 32}]}
    rows = everyone([up, down])
    assert [(p.name, p.server, p.tag, p.id, p.port) for p in rows] == [("Kestrel", "Alpha", "K1", "f" * 32, "2302")]


def test_ctrl_f_opens_the_player_on_their_server():
    from oni_rcon.app import OniApp
    from oni_rcon.config import Server
    from oni_rcon.demo import serve_fakes
    from oni_rcon.player_search import PlayerSearch

    async def until(pilot, cond, tries=120):
        for _ in range(tries):
            await pilot.pause(0.05)
            if cond():
                return True
        return False

    async def go():
        ports, keep = await serve_fakes(tick=False)
        app = OniApp([Server(port=p, password="demo") for p in ports], by="pytest", intro=False)
        async with app.run_test(size=(140, 40)) as pilot:
            assert await until(pilot, lambda: all(st.online and st.players for st in app.stations))
            st = app.stations[-1]
            p = st.players[1]
            await pilot.press("ctrl+f")
            assert await until(pilot, lambda: isinstance(app.screen, PlayerSearch))
            app.screen.query_one("#find-q").value = f'"{p["name"]}" server:"{st.label}"'
            assert await until(pilot, lambda: app.screen.query_one("#find-results").row_count == 1)
            await pilot.press("enter")
            assert await until(pilot, lambda: not isinstance(app.screen, PlayerSearch))
            assert await until(pilot, lambda: app.query_one("#players").selected == p["player_id"])
            assert app.cur is st and app.query_one("#tabs").active == "assets"
    asyncio.run(go())


def test_two_players_with_the_same_key_keep_their_own_rows():
    from oni_rcon.app import OniApp, Station
    from oni_rcon.config import Server
    from oni_rcon.player_search import PlayerSearch

    class On(Station):
        online = True

    st = On(Server(port=2302), "Alpha", index=0)  # no IDs: the key falls back to the name
    st.data["players"] = {"players": [{"name": "Guest", "service_tag": "A1"}, {"name": "Guest", "service_tag": "B2"},
                                      {"name": "Zed", "player_id": "f" * 32}]}

    async def go():
        app = OniApp([Server(port=1)], by="pytest", intro=False)  # nothing to connect to
        async with app.run_test(size=(140, 40)) as pilot:
            app.push_screen(view := PlayerSearch([st]))
            for _ in range(30):  # filled at once, not at the 2 s refresh
                await pilot.pause(0.05)
                if view.results:
                    break
            table = view.query_one("#find-results")
            for key, p in view.results.items():
                assert [str(c) for c in table.get_row(key)[:2]] == [p.name, p.tag or "—"]
            assert table.row_count == 3
    asyncio.run(go())
