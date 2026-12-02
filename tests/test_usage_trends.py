import pytest

from weekly_projections import usage_trends as usage
from weekly_projections.mfl.client import MFLPlayer


def record(week, targets=6, share=.5, identity='one'):
    return dict(name='Test Receiver', team='NE', position='WR', identity=identity,
                week=week, targets=targets, carries=None, snap_share=share)


def test_usage_compares_latest_game_with_prior_appearances_skipping_byes(monkeypatch):
    rows = [record(5, 4, .4), record(7, 6, .6), record(8, 8, .5), record(10, 10, .8), record(11, 90, .9)]
    monkeypatch.setattr(usage, '_feed', lambda *args: rows)
    result, failures = usage.player_usage_trends(
        [MFLPlayer('mfl', 'Receiver, Test', 'WR', 'NEP')], year=2026, before_week=11,
    )
    metrics = result['players']['mfl']['metrics']
    assert not failures
    targets, snaps = metrics
    assert targets['week'] == 10
    assert targets['baseline_weeks'] == [5, 7, 8]
    assert targets['baseline'] == 6
    assert targets['delta'] == 4
    assert snaps['value'] == 80
    assert snaps['delta'] == 30
    assert snaps['unit'] == '%'


def test_missing_duplicate_or_ambiguous_data_is_not_a_trend(monkeypatch):
    player = MFLPlayer('mfl', 'Receiver, Test', 'WR', 'NEP')
    for rows in ([record(1)], [record(1), record(1)],
                 [record(1), record(2, identity='another-person')]):
        monkeypatch.setattr(usage, '_feed', lambda *args: rows)
        result, _ = usage.player_usage_trends([player], year=2026, before_week=4)
        assert result['players']['mfl']['metrics'] == []
    assert usage._metric([record(1, targets=None), record(2)], 'targets', 'Targets', 3) is None


def test_one_failed_source_keeps_the_other_source(monkeypatch):
    def feed(kind, year):
        if kind == 'snaps': raise RuntimeError('unavailable')
        return [record(1, 3), record(2, 8)]
    monkeypatch.setattr(usage, '_feed', feed)
    result, failures = usage.player_usage_trends(
        [MFLPlayer('mfl', 'Test Receiver', 'WR', 'NE')], year=2026, before_week=3,
    )
    assert result['partial'] is True
    assert result['players']['mfl']['metrics'][0]['delta'] == 5
    assert failures[0][0] == 'snaps'


def test_feed_success_and_failure_are_both_cached(monkeypatch):
    usage._cache.clear()
    calls = []
    def download(kind, year):
        calls.append(kind)
        if kind == 'snaps': raise RuntimeError('unavailable')
        return [record(1)]
    monkeypatch.setattr(usage, '_download', download)
    assert usage._feed('stats', 2026) == usage._feed('stats', 2026)
    for _ in range(2):
        with pytest.raises(RuntimeError): usage._feed('snaps', 2026)
    assert calls == ['stats', 'snaps']
    usage._cache.clear()


def test_download_is_public_bounded_and_ignores_postseason(monkeypatch):
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def raise_for_status(self): pass
        def iter_lines(self):
            yield b'season,week,season_type,player_display_name,team,position,player_id,targets,carries'
            yield b'2026,2,REG,Test Receiver,NE,WR,one,8,0'
            yield b'2026,3,POST,Test Receiver,NE,WR,one,99,0'
    def get(url, **kwargs):
        assert url.endswith('/stats_player/stats_player_week_2026.csv')
        assert kwargs == dict(timeout=(3.05, 10), stream=True)
        return Response()
    monkeypatch.setattr(usage.requests, 'get', get)
    rows = usage._download('stats', 2026)
    assert len(rows) == 1 and rows[0]['targets'] == 8


def test_recent_scoring_uses_verified_appearances_not_bye_zeroes(monkeypatch):
    monkeypatch.setattr(usage, '_feed', lambda *args: [record(5),record(7),record(8),record(9)])
    result, _ = usage.player_usage_trends([MFLPlayer('mfl','Test Receiver','WR','NE')],year=2026,before_week=9)
    usage.add_verified_recent_scores(result, {5:{'mfl':10},6:{'mfl':0},7:{'mfl':0},8:{'mfl':-1}})
    assert result['players']['mfl']['recent_scoring'] == {'average':3.0,'games':3,'weeks':[5,7,8]}


def test_missing_points_or_ambiguous_appearances_do_not_invent_an_average():
    result={'players':{'one':{'appearance_weeks':[1,2,3],'metrics':[]}}}
    usage.add_verified_recent_scores(result,{1:{'one':10},3:{'one':20}})
    assert 'recent_scoring' not in result['players']['one']
