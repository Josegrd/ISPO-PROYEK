from sahabat.alarm import AlarmManager, Event
from sahabat.config import Config
from sahabat.violence import PairScore


def violence_events(alarm, t0=0.0, ids=(1, 2), seconds=4.0, hz=10):
    """Tiap putaran pasangan bernilai tinggi sampai alarm kekerasan baru muncul; kembalikan semua kejadian baru."""
    out, n = [], int(seconds * hz)
    for i in range(n):
        out += alarm.tick(t0 + i / hz, [], [PairScore(ids, 0.99)], {1: "full", 2: "full"})
    return out


def test_held_event_is_not_pending_until_released_and_is_released_exactly_once():
    a = AlarmManager(Config())
    (e,) = [x for x in violence_events(a) if x.kind == "violence"][:1]
    assert a.active is e
    assert a.tarik(e) is True and a.active is None and a.red_ids == set() and a.ditahan == [e]
    assert a.tarik(e) is False                                   # sudah ditahan
    assert a.lepas(e) is True and a.active is e and a.ditahan == []
    assert a.lepas(e) is False                                   # tidak berbunyi dua kali


def test_held_pair_does_not_trigger_a_second_event_while_waiting():
    a = AlarmManager(Config())
    first = [x for x in violence_events(a, 0.0) if x.kind == "violence"][0]
    a.tarik(first)
    more = [x for x in violence_events(a, 4.0, seconds=6.0) if x.kind == "violence"]
    assert more == []                                            # pasangan itu terkunci selama ditahan


def test_suppressed_event_gives_a_quiet_period_then_the_pair_can_trigger_again():
    a = AlarmManager(Config())
    e = [x for x in violence_events(a, 0.0) if x.kind == "violence"][0]
    a.tarik(e)
    assert a.buang(e, t=4.0, tenang_s=20.0) is True and a.ditahan == [] and a.active is None
    assert [x for x in violence_events(a, 4.1, seconds=10.0) if x.kind == "violence"] == []     # masa tenang
    assert [x for x in violence_events(a, 25.0, seconds=6.0) if x.kind == "violence"]            # setelah itu boleh lagi
    assert a.buang(e, t=30.0, tenang_s=5.0) is False                                              # sudah tidak ditahan


def test_pulling_an_event_that_is_not_pending_does_nothing():
    a = AlarmManager(Config())
    stranger = Event("violence", 1.0, (7, 8), "full", "model")
    assert a.tarik(stranger) is False and a.lepas(stranger) is False and a.ditahan == []
